"""Isolated growth profile tests using synthetic channels and manual metrics."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

import growth_profiles as profiles


class GrowthProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "app.sqlite"
        with sqlite3.connect(self.path) as c:
            c.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, title TEXT)")
            c.execute("INSERT INTO jobs(title) VALUES ('Existing app data')")
        profiles.init(self.path)

    def test_defaults_and_idempotency(self):
        defaults = profiles.list_profiles(self.path)
        self.assertEqual([p["slug"] for p in defaults], ["masculino", "feminino", "achadinhos"])
        for p in defaults:
            self.assertEqual(p["target"], 1000)
            self.assertEqual(p["daily_limit"], 4)
            self.assertIs(p["paused"], True)
            self.assertIsNone(p["followers"])
            self.assertIsNone(p["followers_at"])
            self.assertIsNone(p["buffer_channel_id"])
        p = profiles.update_profile(self.path, "masculino", name="Perfil de teste", daily_limit=6)
        after = profiles.init(self.path)
        self.assertEqual(len(after), 3)
        self.assertEqual(after[0]["id"], p["id"])
        self.assertEqual(after[0]["name"], "Perfil de teste")
        self.assertEqual(after[0]["daily_limit"], 6)
        with sqlite3.connect(self.path) as c:
            self.assertEqual(c.execute("SELECT title FROM jobs").fetchone()[0], "Existing app data")

    def test_create_update_and_validations(self):
        p = profiles.create_profile(self.path, name="Novo perfil", slug="novo", handle="@test.user")
        self.assertIsInstance(p["id"], int)
        self.assertEqual(profiles.get_profile(self.path, p["id"]), p)
        self.assertEqual(profiles.get_profile(self.path, str(p["id"])), p)
        self.assertEqual(profiles.get_profile(self.path, "novo"), p)
        self.assertEqual(profiles.create_profile(self.path, name="São Paulo")["slug"], "sao-paulo")
        with self.assertRaises(ValueError):
            profiles.create_profile(self.path, name="Duplicado", slug="novo")
        for field, value in [
            ("name", " "), ("name", "bad\x00name"), ("handle", "https://example.invalid"),
            ("daily_limit", 3), ("daily_limit", 7), ("daily_limit", False),
            ("daily_limit", 4.5), ("daily_limit", "4.0"), ("target", 0), ("target", True),
            ("paused", 0), ("paused", "false"), ("buffer_channel_id", "bad channel"),
            ("slug", "changed"), ("id", 9), ("followers", 123),
        ]:
            with self.subTest(field=field, value=value):
                with self.assertRaises(ValueError):
                    profiles.update_profile(self.path, p["id"], **{field: value})
        self.assertEqual(profiles.get_profile(self.path, p["id"]), p)
        with self.assertRaises(ValueError):
            profiles.get_profile(self.path, "missing")

    def test_channel_binding_and_activation(self):
        with self.assertRaises(ValueError):
            profiles.update_profile(self.path, "masculino", paused=False)
        p = profiles.update_profile(self.path, "masculino", buffer_channel_id="fake-channel-1")
        self.assertTrue(p["paused"])
        self.assertEqual(p["buffer_channel_id"], "fake-channel-1")
        with self.assertRaises(ValueError):
            profiles.update_profile(self.path, "feminino", buffer_channel_id="  fake-channel-1 ")
        with self.assertRaises(ValueError):
            profiles.create_profile(self.path, name="Duplicado", buffer_channel_id="fake-channel-1")
        p = profiles.update_profile(self.path, "masculino", paused=False)
        self.assertFalse(p["paused"])
        with self.assertRaises(ValueError):
            profiles.update_profile(self.path, "masculino", buffer_channel_id=None)
        p = profiles.update_profile(self.path, "masculino", paused=True, buffer_channel_id=None)
        self.assertIsNone(p["buffer_channel_id"])
        other = profiles.update_profile(self.path, "feminino", buffer_channel_id="fake-channel-1", paused=False)
        self.assertFalse(other["paused"])

    def test_queue_history_prohibits_channel_rebind(self):
        p = profiles.update_profile(self.path, "masculino", buffer_channel_id="fake-channel-1")
        with sqlite3.connect(self.path) as c:
            c.execute("""CREATE TABLE growth_publication_queue
                (id INTEGER PRIMARY KEY, profile_id INTEGER, channel_id TEXT, status TEXT)""")
            c.execute("""INSERT INTO growth_publication_queue(profile_id, channel_id, status)
                VALUES (?, ?, 'cancelado')""", (p["id"], p["buffer_channel_id"]))
        for new_channel in (None, "fake-channel-2"):
            with self.assertRaises(ValueError):
                profiles.update_profile(self.path, "masculino", buffer_channel_id=new_channel)
        q = profiles.update_profile(self.path, "masculino", daily_limit=5, buffer_channel_id="fake-channel-1")
        self.assertEqual(q["daily_limit"], 5)

    def test_manual_snapshots_are_nullable_and_profile_specific(self):
        before = profiles.profile_summary(self.path, "masculino")
        self.assertFalse(before["has_followers_snapshot"])
        for key in ("followers", "followers_at", "followers_source", "remaining", "progress_pct", "target_reached"):
            self.assertIsNone(before[key])
        now = int(time.time())
        zero = profiles.record_followers(self.path, "masculino", 0, captured_at=now-20)
        self.assertEqual(zero["followers"], 0)
        self.assertEqual(zero["progress_pct"], 0)
        self.assertEqual(zero["remaining"], 1000)
        self.assertFalse(zero["target_reached"])
        self.assertEqual(zero["followers_source"], "manual")
        progress = profiles.record_followers(self.path, "masculino", 250, captured_at=now-10)
        self.assertEqual(progress["remaining"], 750)
        self.assertEqual(progress["progress_pct"], 25)
        profiles.record_followers(self.path, "masculino", 20, captured_at=now-15)
        self.assertEqual(profiles.get_profile(self.path, "masculino")["followers"], 250)
        self.assertEqual(
            [h["followers"] for h in profiles.followers_history(self.path, "masculino")],
            [0, 20, 250],
        )
        completed = profiles.record_followers(self.path, "masculino", 1001)
        self.assertTrue(completed["target_reached"])
        self.assertEqual(completed["progress_pct"], 100)
        self.assertEqual(completed["remaining"], 0)
        self.assertEqual(profiles.list_summaries(self.path)[0], completed)
        self.assertIsNone(profiles.profile_summary(self.path, "feminino")["followers"])
        for count in (None, -1, True, 4.5, float("nan"), 2**63):
            with self.subTest(count=count):
                with self.assertRaises(ValueError):
                    profiles.record_followers(self.path, "achadinhos", count)
        with self.assertRaises(ValueError):
            profiles.record_followers(self.path, "achadinhos", 1, captured_at=now+600)
        self.assertIsNone(profiles.profile_summary(self.path, "achadinhos")["followers"])

    def test_connection_is_preserved_and_nested_transaction_owned_by_caller(self):
        c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.row_factory = sqlite3.Row
        profiles.init(c)
        p = profiles.get_profile(c, "masculino")
        c.execute("BEGIN")
        profiles.update_profile(c, p["id"], name="Temporary")
        self.assertTrue(c.in_transaction)
        self.assertEqual(profiles.get_profile(c, p["id"])["name"], "Temporary")
        c.rollback()
        self.assertEqual(profiles.get_profile(c, p["id"])["name"], "Masculino")


if __name__ == "__main__":
    unittest.main()
