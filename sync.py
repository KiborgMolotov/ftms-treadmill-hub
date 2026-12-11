"""Two-way merge of the activity logs of two treadmill servers, matched by uid.

Usage:
  python sync.py [--local URL] --remote URL [--dry-run]

Credentials come from .env (AUTH_USER, AUTH_PASS); separate remote credentials:
REMOTE_AUTH_USER, REMOTE_AUTH_PASS.
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CHUNK = 2000


def load_env():
    env = {}
    try:
        for line in open(os.path.join(HERE, ".env"), encoding="utf-8"):
            if "=" in line and not line.startswith("#"):
                k, _, v = line.strip().partition("=")
                env[k] = v
    except FileNotFoundError:
        pass
    env.update({k: v for k, v in os.environ.items() if k.startswith(("AUTH_", "REMOTE_AUTH_"))})
    return env


def request(base, auth, path, data=None):
    req = urllib.request.Request(base.rstrip("/") + path, data=None if data is None else json.dumps(data).encode())
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode())
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def push(base, auth, rows):
    n = 0
    for i in range(0, len(rows), CHUNK):
        n += request(base, auth, "/api/import", rows[i:i + CHUNK])["inserted"]
    return n


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--local", default="http://localhost:8140")
    p.add_argument("--remote", required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--log", nargs="?", const=os.path.join(HERE, "sync.log"), default=None,
                   help="scheduled mode: write only changes and errors to the given file")
    a = p.parse_args()

    def out(msg, always=True):
        if a.log:
            if always:
                with open(a.log, "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
        else:
            print(msg)

    env = load_env()
    local_auth = (env.get("AUTH_USER", ""), env.get("AUTH_PASS", ""))
    remote_auth = (env.get("REMOTE_AUTH_USER", local_auth[0]), env.get("REMOTE_AUTH_PASS", local_auth[1]))
    try:
        local = {r["uid"]: r for r in request(a.local, local_auth, "/api/export")}
        remote = {r["uid"]: r for r in request(a.remote, remote_auth, "/api/export")}
        to_local = [remote[u] for u in remote if u not in local]
        to_remote = [local[u] for u in local if u not in remote]
        changed = bool(to_local or to_remote)
        out(f"local: {len(local)} rows, remote: {len(remote)} rows", always=not a.log)
        out(f"missing locally: {len(to_local)}, missing remotely: {len(to_remote)}", always=changed or not a.log)
        if a.dry_run:
            return
        if to_local:
            out(f"inserted locally: {push(a.local, local_auth, to_local)}")
        if to_remote:
            out(f"inserted remotely: {push(a.remote, remote_auth, to_remote)}")
        out("done", always=not a.log)
    except Exception as e:
        out(f"error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
