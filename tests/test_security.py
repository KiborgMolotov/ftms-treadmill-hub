import base64
import http.client
import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

GOOD = "Basic " + base64.b64encode(b"u:p").decode()
BAD = "Basic " + base64.b64encode(b"u:wrong").decode()
BODY = json.dumps({"profile": "alice", "dist_m": 1, "time_s": 1, "kcal": 0, "max_speed": 1})


class SecurityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ.update(DB_PATH=os.path.join(self.tmp.name, "a.db"), AUTH_USER="u", AUTH_PASS="p", PROFILES="alice:Alice,bob:Bob",
                          WEB_DIR=os.path.join(os.path.dirname(HERE), "web"))
        import server
        self.s = importlib.reload(server)
        self.s.init_db()
        self.srv = self.s.ThreadingHTTPServer(("127.0.0.1", 0), self.s.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.sleep = mock.patch.object(self.s.time, "sleep")
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def req(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, body, headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def post(self, extra=None, auth=GOOD, body=BODY):
        h = {"Authorization": auth, "Content-Type": "application/json"}
        h.update(extra or {})
        return self.req("POST", "/api/log", h, body)

    def test_auth_required(self):
        self.assertEqual(self.req("GET", "/")[0], 401)
        self.assertEqual(self.req("GET", "/api/export")[0], 401)
        self.assertEqual(self.req("GET", "/", {"Authorization": GOOD})[0], 200)

    def test_csrf_content_type_and_origin(self):
        self.assertEqual(self.post()[0], 200)
        self.assertEqual(self.post({"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.post({"Origin": "https://evil.example", "Host": "pad.example"})[0], 400)
        self.assertEqual(self.post({"Sec-Fetch-Site": "cross-site"})[0], 400)
        self.assertEqual(self.post({"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"})[0], 200)

    def test_failed_logins_are_throttled(self):
        for _ in range(self.s.FAIL_LIMIT):
            self.assertEqual(self.req("GET", "/", {"Authorization": BAD})[0], 401)
        st, h, _ = self.req("GET", "/", {"Authorization": GOOD})
        self.assertEqual(st, 429)
        self.assertIn("Retry-After", h)

    def test_missing_credentials_do_not_count_as_failure(self):
        for _ in range(self.s.FAIL_LIMIT + 3):
            self.assertEqual(self.req("GET", "/")[0], 401)
        self.assertEqual(self.req("GET", "/", {"Authorization": GOOD})[0], 200)

    def test_forwarded_for_is_per_client(self):
        for _ in range(self.s.FAIL_LIMIT):
            self.req("GET", "/", {"Authorization": BAD, "X-Forwarded-For": "203.0.113.5"})
        self.assertEqual(self.req("GET", "/", {"Authorization": GOOD, "X-Forwarded-For": "203.0.113.5"})[0], 429)
        self.assertEqual(self.req("GET", "/", {"Authorization": GOOD, "X-Forwarded-For": "203.0.113.6"})[0], 200)

    def test_methods_and_headers(self):
        self.assertEqual(self.req("PUT", "/")[0], 401)
        self.assertEqual(self.req("PUT", "/", {"Authorization": GOOD})[0], 405)
        self.assertEqual(self.req("DELETE", "/", {"Authorization": GOOD})[0], 405)
        self.assertEqual(self.req("HEAD", "/api/summary", {"Authorization": GOOD})[0], 405)
        st, h, _ = self.req("GET", "/", {"Authorization": GOOD})
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertNotIn("Python", h.get("Server", ""))

    def test_path_traversal(self):
        for p in ("/../server.py", "/%2e%2e/server.py", "/..%2fserver.py", "//etc/passwd"):
            st, _, data = self.req("GET", p, {"Authorization": GOOD})
            self.assertEqual(st, 404, p)
            self.assertNotIn(b"ThreadingHTTPServer", data)


if __name__ == "__main__":
    unittest.main()
