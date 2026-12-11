"""Treadmill web app: static files, basic auth, per-profile activity log (SQLite)."""
import base64
import collections
import hashlib
import hmac
import ipaddress
import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

WEB_DIR = os.environ.get("WEB_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
DB_PATH = os.environ.get("DB_PATH", "/data/activity.db")
PORT = int(os.environ.get("PORT", "80"))
AUTH_USER = os.environ.get("AUTH_USER", "")
AUTH_PASS = os.environ.get("AUTH_PASS", "")

def parse_profiles(spec):
    """"id:Name,id2:Name2" -> {id: name}; ids are [a-z0-9_-], names are stripped of HTML characters."""
    out = {}
    for part in spec.split(","):
        pid, _, name = part.strip().partition(":")
        name = "".join(c for c in (name or pid) if c not in "<>&\"'").strip()[:40]
        if re.fullmatch(r"[a-z0-9_-]{1,32}", pid) and name:
            out[pid] = name
    if not out:
        raise SystemExit("PROFILES is empty or invalid, expected id:Name,id2:Name2")
    return out


PROFILES = parse_profiles(os.environ.get("PROFILES", "user1:User 1,user2:User 2"))

NOTIFY_URL = os.environ.get("NOTIFY_URL", "")
NOTIFY_TOKEN = os.environ.get("NOTIFY_TOKEN", "")
NOTIFY_TOPIC = os.environ.get("NOTIFY_TOPIC", "")
INACTIVITY_HOURS = float(os.environ.get("INACTIVITY_HOURS", "24"))
CHECK_SECONDS = int(os.environ.get("CHECK_SECONDS", "600"))
STATE_PATH = os.path.join(os.path.dirname(DB_PATH), "notify_state.json")

WEEK_START = "date(datetime(ts,'unixepoch','localtime'),'-6 days','weekday 1')"
GROUPS = {
    "day": "strftime('%Y-%m-%d', ts, 'unixepoch', 'localtime')",
    "week": WEEK_START,
    "month": "strftime('%Y-%m', ts, 'unixepoch', 'localtime')",
    "year": "strftime('%Y', ts, 'unixepoch', 'localtime')",
}
NOW_EXPR = {
    "day": "strftime('%Y-%m-%d','now','localtime')",
    "week": "date('now','localtime','-6 days','weekday 1')",
    "month": "strftime('%Y-%m','now','localtime')",
    "year": "strftime('%Y','now','localtime')",
}


def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with db() as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS activity ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, profile TEXT NOT NULL,"
            "dist_m REAL NOT NULL, time_s INTEGER NOT NULL, kcal INTEGER NOT NULL, max_speed REAL NOT NULL,"
            "uid TEXT)"
        )
        cols = [r[1] for r in con.execute("PRAGMA table_info(activity)")]
        if "uid" not in cols:
            con.execute("ALTER TABLE activity ADD COLUMN uid TEXT")
        for r in con.execute("SELECT id, ts, profile, dist_m, time_s, kcal, max_speed FROM activity WHERE uid IS NULL").fetchall():
            raw = f"legacy|{r['ts']}|{r['profile']}|{r['dist_m']}|{r['time_s']}|{r['kcal']}|{r['max_speed']}|{r['id']}"
            con.execute("UPDATE activity SET uid=? WHERE id=?", (hashlib.sha1(raw.encode()).hexdigest(), r["id"]))
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_activity_uid ON activity(uid)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_activity_profile_ts ON activity(profile, ts)")


def valid_row(d):
    """Validate one log row; return the values to insert, or None."""
    try:
        profile = d["profile"]
        dist = float(d["dist_m"])
        tsec = int(d["time_s"])
        kcal = int(d["kcal"])
        vmax = float(d["max_speed"])
        ts = int(d["ts"])
        uid = str(d["uid"])
    except Exception:
        return None
    if profile not in PROFILES:
        return None
    if not (0 <= dist <= 2000 and 0 <= tsec <= 3600 and 0 <= kcal <= 500 and 0 <= vmax <= 30):
        return None
    if not (1_600_000_000 <= ts <= int(time.time()) + 86400):
        return None
    if not (8 <= len(uid) <= 64 and all(c in "0123456789abcdef" for c in uid)):
        return None
    return (ts, profile, dist, tsec, kcal, vmax, uid)


def group_expr(group):
    return GROUPS[group]


def push(title, body="", key=None):
    """Send a notification as a JSON POST (ntfy or any webhook); raises on failure."""
    payload = {"title": title[:80], "message": body[:500]}
    if NOTIFY_TOPIC:
        payload["topic"] = NOTIFY_TOPIC
    if key:
        payload["key"] = key
    req = urllib.request.Request(NOTIFY_URL, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    if NOTIFY_TOKEN:
        req.add_header("Authorization", f"Bearer {NOTIFY_TOKEN}")
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()


def _load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, STATE_PATH)


def check_inactivity(now=None, send=push):
    """Notify per profile when nothing was recorded for INACTIVITY_HOURS (once per idle period).

    The clock starts at the last log row, but not before the first check for that profile.
    """
    now = int(now if now is not None else time.time())
    state = _load_state()
    sent = []
    with db() as con:
        for pid, name in PROFILES.items():
            st = state.setdefault(pid, {})
            st.setdefault("first_seen", now)
            last = con.execute("SELECT MAX(ts) FROM activity WHERE profile=?", (pid,)).fetchone()[0]
            base = max(last or 0, st["first_seen"])
            idle = now - base
            if idle >= INACTIVITY_HOURS * 3600 and st.get("notified_base") != base:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else "-"
                try:
                    send(f"Treadmill: {name} has not moved for {int(idle // 3600)} hours",
                         f"Last recorded activity: {when}", key=f"treadmill-{pid}")
                    st["notified_base"] = base
                    sent.append(pid)
                except Exception as e:
                    print(f"notification failed ({pid}): {e}", flush=True)
    _save_state(state)
    return sent


def monitor_loop():
    while True:
        try:
            check_inactivity()
        except Exception as e:
            print(f"inactivity monitor error: {e}", flush=True)
        time.sleep(CHECK_SECONDS)


FAIL_LIMIT = int(os.environ.get("FAIL_LIMIT", "8"))
FAIL_WINDOW = int(os.environ.get("FAIL_WINDOW", "600"))
_FAILS = {}
_FAILS_LOCK = threading.Lock()
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
       "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def fail_retry_after(key, now=None):
    """Seconds left of the block (0 if the key is not blocked)."""
    now = now if now is not None else time.time()
    with _FAILS_LOCK:
        hits = [t for t in _FAILS.get(key, []) if now - t < FAIL_WINDOW]
        _FAILS[key] = hits
        if len(hits) >= FAIL_LIMIT:
            return int(FAIL_WINDOW - (now - hits[0])) + 1
    return 0


def fail_record(key, now=None):
    now = now if now is not None else time.time()
    with _FAILS_LOCK:
        _FAILS.setdefault(key, []).append(now)
        if len(_FAILS) > 5000:
            for k in [k for k, v in _FAILS.items() if not v or now - v[-1] > FAIL_WINDOW]:
                _FAILS.pop(k, None)


DIAG_LINES = collections.deque(maxlen=500)
DIAG_CMDS = collections.deque(maxlen=20)
DIAG_COMMANDS = ("status", "connect", "disconnect", "info", "stop", "pause", "reload")


def diag_write(source, msg):
    """Write a diagnostic line to the container log and keep it in memory."""
    clean = "".join(c if c.isprintable() else " " for c in str(msg))[:400]
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} DIAG {source} {clean}"
    DIAG_LINES.append(line)
    print(line, flush=True)


class Handler(SimpleHTTPRequestHandler):
    server_version = "treadmill-hub"
    sys_version = ""
    timeout = 15
    _retry_after = 0

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WEB_DIR, **kw)

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        if not getattr(self, "path", "").startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def client_key(self):
        peer = self.client_address[0]
        xff = self.headers.get("X-Forwarded-For", "")
        try:
            if xff and ipaddress.ip_address(peer).is_private:
                return xff.split(",")[0].strip()
        except ValueError:
            pass
        return peer

    def authorized(self):
        if not AUTH_USER:
            return True
        key = self.client_key()
        wait = fail_retry_after(key)
        if wait:
            self._retry_after = wait
            return False
        h = self.headers.get("Authorization", "")
        if not h.startswith("Basic "):
            return False
        try:
            user, _, pw = base64.b64decode(h[6:]).decode("utf-8").partition(":")
        except Exception:
            fail_record(key)
            return False
        ok_u = hmac.compare_digest(user.encode(), AUTH_USER.encode())
        ok_p = hmac.compare_digest(pw.encode(), AUTH_PASS.encode())
        if ok_u and ok_p:
            return True
        fail_record(key)
        time.sleep(0.5)
        return False

    def deny(self):
        if self._retry_after:
            self.send_response(429)
            self.send_header("Retry-After", str(self._retry_after))
        else:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Treadmill", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def same_origin_json(self):
        """POST requires a JSON content type and the same origin (CSRF guard)."""
        if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
            return False
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            return False
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host", ""):
            return False
        return True

    def method_not_allowed(self):
        if not self.authorized():
            return self.deny()
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = method_not_allowed

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.authorized():
            return self.deny()
        u = urlparse(self.path)
        if u.path == "/api/profiles":
            return self.send_json([{"id": k, "name": v} for k, v in PROFILES.items()])
        if u.path == "/api/stats":
            return self.api_stats(parse_qs(u.query))
        if u.path == "/api/summary":
            return self.api_summary()
        if u.path == "/api/export":
            with db() as con:
                rows = [dict(r) for r in con.execute(
                    "SELECT uid, ts, profile, dist_m, time_s, kcal, max_speed FROM activity ORDER BY ts, id")]
            return self.send_json(rows)
        if u.path == "/api/diag/log":
            return self.send_json(list(DIAG_LINES))
        if u.path == "/api/diag/cmd":
            try:
                return self.send_json(DIAG_CMDS.popleft())
            except IndexError:
                return self.send_json({})
        if u.path.startswith("/api/"):
            return self.send_json({"error": "not found"}, 404)
        return super().do_GET()

    def do_HEAD(self):
        if not self.authorized():
            return self.deny()
        if urlparse(self.path).path.startswith("/api/"):
            self.send_response(405)
            self.send_header("Allow", "GET, POST")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return super().do_HEAD()

    def do_POST(self):
        if not self.authorized():
            return self.deny()
        if not self.same_origin_json():
            try:
                n = min(int(self.headers.get("Content-Length", "0") or 0), 65536)
                if n > 0:
                    self.rfile.read(n)
            except Exception:
                pass
            return self.send_json({"error": "bad request"}, 400)
        path = urlparse(self.path).path
        if path == "/api/import":
            return self.api_import()
        if path in ("/api/diag/log", "/api/diag/cmd"):
            return self.api_diag(path.endswith("cmd"))
        if path != "/api/log":
            return self.send_json({"error": "not found"}, 404)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 4096:
                raise ValueError
            d = json.loads(self.rfile.read(n))
            profile = d["profile"]
            dist = float(d.get("dist_m", 0))
            tsec = int(d.get("time_s", 0))
            kcal = int(d.get("kcal", 0))
            vmax = float(d.get("max_speed", 0))
            if profile not in PROFILES:
                raise ValueError
            if not (0 <= dist <= 2000 and 0 <= tsec <= 3600 and 0 <= kcal <= 500 and 0 <= vmax <= 30):
                raise ValueError
        except Exception:
            return self.send_json({"error": "bad request"}, 400)
        if dist == 0 and tsec == 0 and kcal == 0:
            return self.send_json({"ok": True, "stored": False})
        with db() as con:
            con.execute(
                "INSERT INTO activity(ts, profile, dist_m, time_s, kcal, max_speed, uid) VALUES (?,?,?,?,?,?,?)",
                (int(time.time()), profile, dist, tsec, kcal, vmax, uuid.uuid4().hex),
            )
        return self.send_json({"ok": True, "stored": True})

    def api_diag(self, command):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 16384:
                raise ValueError
            d = json.loads(self.rfile.read(n))
            if command:
                if d["cmd"] not in DIAG_COMMANDS:
                    raise ValueError
            else:
                lines = d["lines"]
                if not isinstance(lines, list) or len(lines) > 50:
                    raise ValueError
        except Exception:
            return self.send_json({"error": "bad request"}, 400)
        if command:
            DIAG_CMDS.append({"cmd": d["cmd"]})
            diag_write("command", d["cmd"])
        else:
            for line in lines:
                diag_write(self.client_key(), line)
        return self.send_json({"ok": True})

    def api_import(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > 2_000_000:
                raise ValueError
            rows = json.loads(self.rfile.read(n))
            if not isinstance(rows, list) or len(rows) > 5000:
                raise ValueError
        except Exception:
            return self.send_json({"error": "bad request"}, 400)
        vals = [valid_row(r) for r in rows if isinstance(r, dict)]
        bad = len(rows) - len([v for v in vals if v])
        if bad:
            return self.send_json({"error": "bad row", "bad": bad}, 400)
        with db() as con:
            before = con.total_changes
            con.executemany(
                "INSERT OR IGNORE INTO activity(ts, profile, dist_m, time_s, kcal, max_speed, uid) VALUES (?,?,?,?,?,?,?)",
                vals,
            )
            inserted = con.total_changes - before
        return self.send_json({"ok": True, "inserted": inserted})

    def api_stats(self, q):
        group = q.get("group", ["day"])[0]
        if group not in GROUPS:
            return self.send_json({"error": "bad group"}, 400)
        profile = q.get("profile", [None])[0]
        if profile is not None and profile not in PROFILES:
            return self.send_json({"error": "bad profile"}, 400)
        expr = group_expr(group)
        sql = (
            f"SELECT profile, {expr} AS bucket, ROUND(SUM(dist_m),1) AS dist_m, SUM(time_s) AS time_s,"
            " SUM(kcal) AS kcal, MAX(max_speed) AS max_speed FROM activity"
        )
        args = []
        if profile:
            sql += " WHERE profile=?"
            args.append(profile)
        sql += " GROUP BY profile, bucket ORDER BY bucket DESC, profile"
        with db() as con:
            rows = [dict(r) for r in con.execute(sql, args)]
        return self.send_json(rows)

    def api_summary(self):
        out = {}
        with db() as con:
            for pid in PROFILES:
                out[pid] = {}
                for group in GROUPS:
                    r = con.execute(
                        "SELECT COALESCE(SUM(dist_m),0) AS dist_m, COALESCE(SUM(time_s),0) AS time_s,"
                        " COALESCE(SUM(kcal),0) AS kcal FROM activity "
                        f"WHERE profile=? AND {group_expr(group)} = {NOW_EXPR[group]}",
                        (pid,),
                    ).fetchone()
                    out[pid][group] = {"dist_m": round(r["dist_m"], 1), "time_s": r["time_s"], "kcal": r["kcal"]}
                r = con.execute(
                    "SELECT COALESCE(SUM(dist_m),0) AS dist_m, COALESCE(SUM(time_s),0) AS time_s,"
                    " COALESCE(SUM(kcal),0) AS kcal FROM activity WHERE profile=?",
                    (pid,),
                ).fetchone()
                out[pid]["all"] = {"dist_m": round(r["dist_m"], 1), "time_s": r["time_s"], "kcal": r["kcal"]}
        return self.send_json(out)


def main():
    init_db()
    if NOTIFY_URL:
        threading.Thread(target=monitor_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.serve_forever()


if __name__ == "__main__":
    main()
