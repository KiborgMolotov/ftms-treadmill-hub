import importlib
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

H = 3600
T0 = 1_800_000_000


class InactivityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DB_PATH"] = os.path.join(self.tmp.name, "activity.db")
        os.environ["INACTIVITY_HOURS"] = "24"
        os.environ["PROFILES"] = "alice:Alice,bob:Bob"
        import server
        self.server = importlib.reload(server)
        self.server.init_db()
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, title, body="", **kw):
        self.sent.append((title, body, kw))

    def log(self, profile, ts):
        with self.server.db() as con:
            con.execute(
                "INSERT INTO activity(ts, profile, dist_m, time_s, kcal, max_speed, uid) VALUES (?,?,?,?,?,?,?)",
                (ts, profile, 10, 5, 1, 3.0, f"{ts:08x}{profile[:3].encode().hex()}"),
            )

    def check(self, now, send=None):
        return self.server.check_inactivity(now=now, send=send or self.send)

    def test_no_notification_before_24h(self):
        self.assertEqual(self.check(T0), [])
        self.assertEqual(self.check(T0 + 23 * H), [])

    def test_notifies_once_per_episode(self):
        self.check(T0)
        self.assertEqual(sorted(self.check(T0 + 25 * H)), ["alice", "bob"])
        self.assertEqual(self.check(T0 + 30 * H), [])
        self.assertEqual(len(self.sent), 2)

    def test_activity_resets_and_renotifies(self):
        self.check(T0)
        self.log("alice", T0 + 20 * H)
        self.assertEqual(self.check(T0 + 25 * H), ["bob"])
        self.assertEqual(self.check(T0 + 43 * H), [])
        self.assertEqual(self.check(T0 + 45 * H), ["alice"])

    def test_failed_send_is_retried(self):
        def boom(*a, **k):
            raise RuntimeError("x")
        self.check(T0)
        self.assertEqual(self.check(T0 + 25 * H, send=boom), [])
        self.assertEqual(sorted(self.check(T0 + 26 * H)), ["alice", "bob"])

    def test_message_content(self):
        self.check(T0)
        self.log("alice", T0)
        self.check(T0 + 24 * H)
        title, body, kw = self.sent[0]
        self.assertIn("Alice", title)
        self.assertIn("24 hours", title)
        self.assertEqual(kw["key"], "treadmill-alice")


if __name__ == "__main__":
    unittest.main()
