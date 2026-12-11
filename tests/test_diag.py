import json
import unittest

from test_security import GOOD, SecurityTest


class DiagTest(SecurityTest):
    H = {"Authorization": GOOD, "Content-Type": "application/json"}

    def send_diag(self, path, d):
        return self.req("POST", path, self.H, json.dumps(d))[0]

    def get(self, path):
        return json.loads(self.req("GET", path, {"Authorization": GOOD})[2])

    def test_log_and_commands(self):
        self.assertEqual(self.send_diag("/api/diag/log", {"lines": ["one\ntwo"]}), 200)
        self.assertTrue(self.get("/api/diag/log")[-1].endswith("one two"))
        self.assertEqual(self.send_diag("/api/diag/cmd", {"cmd": "start"}), 400)
        self.assertEqual(self.send_diag("/api/diag/cmd", {"cmd": "status"}), 200)
        self.assertEqual(self.get("/api/diag/cmd"), {"cmd": "status"})
        self.assertEqual(self.get("/api/diag/cmd"), {})
        self.assertEqual(self.req("GET", "/api/diag/log")[0], 401)


if __name__ == "__main__":
    unittest.main()
