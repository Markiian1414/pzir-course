import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contract  # noqa: E402
import store  # noqa: E402
from processor import Processor  # noqa: E402


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "test.db")
        self.sent = []
        self.proc = Processor(lambda topic, payload: self.sent.append(
            (topic.rsplit("/", 1)[1], json.loads(payload))), self.db)

    def event(self, seq, value_c, age_sec=0.0, device_id=contract.DEVICE_ID):
        event = contract.make_telemetry_event(device_id, seq, int(round(value_c * 100)))
        event["observed_at"] = (datetime.now(timezone.utc) - timedelta(seconds=age_sec)).isoformat()
        return event

    def feed(self, event, topic=contract.TOPIC_TELEMETRY):
        self.proc.handle_message(topic, json.dumps(event).encode())

    def count(self, table):
        with sqlite3.connect(self.db) as db:
            return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def reasons(self):
        with sqlite3.connect(self.db) as db:
            return [row[0] for row in db.execute("SELECT reason FROM rejections ORDER BY id")]

    def commands(self):
        return [p["state"] for t, p in self.sent if t == "cmd"]

    def test_t6_device_id_in_payload_must_match_topic(self):
        self.feed(self.event(0, 72.0, device_id="other-device"))
        self.assertEqual(self.count("telemetry"), 0)
        self.assertEqual(len(self.reasons()), 1)
        self.assertIn("device_id", self.reasons()[0])

    def test_t6_mismatch_breaks_the_streak(self):
        self.feed(self.event(0, 71.0))
        self.feed(self.event(1, 72.0))
        self.feed(self.event(2, 73.0, device_id="other-device"))
        self.feed(self.event(3, 74.0))
        self.assertEqual(self.commands(), [])

    def test_ack_for_another_device_is_rejected(self):
        self.feed(contract.make_ack("other-device", 1), contract.TOPIC_ACK)
        self.assertEqual(len(self.reasons()), 1)

    def test_t9_stale_event_is_rejected_and_logged(self):
        self.feed(self.event(0, 72.0, age_sec=120))
        self.assertEqual(self.count("telemetry"), 0)
        self.assertIn("stale", self.reasons()[0])

    def test_t9_event_from_the_future_is_rejected(self):
        self.feed(self.event(0, 72.0, age_sec=-60))
        self.assertEqual(self.count("telemetry"), 0)
        self.assertIn("future", self.reasons()[0])

    def test_t9_stale_event_does_not_count_towards_the_alarm(self):
        self.feed(self.event(0, 71.0))
        self.feed(self.event(1, 72.0))
        self.feed(self.event(2, 73.0, age_sec=120))
        self.feed(self.event(3, 74.0))
        self.assertEqual(self.commands(), [])

    def test_slightly_delayed_event_is_accepted(self):
        self.feed(self.event(0, 60.0, age_sec=10))
        self.assertEqual(self.count("telemetry"), 1)
        self.assertEqual(self.reasons(), [])

    def test_received_at_is_stored_and_not_earlier_than_observed_at(self):
        self.feed(self.event(0, 60.0))
        with sqlite3.connect(self.db) as db:
            observed, received = db.execute("SELECT observed_at, received_at FROM telemetry").fetchone()
        self.assertIsNotNone(received)
        self.assertGreaterEqual(datetime.fromisoformat(received), datetime.fromisoformat(observed))

    def test_garbage_is_logged_in_rejections(self):
        self.proc.handle_message(contract.TOPIC_TELEMETRY, b"not json")
        self.assertEqual(self.count("rejections"), 1)

    def test_old_database_is_migrated_in_place(self):
        old = os.path.join(tempfile.mkdtemp(), "old.db")
        with sqlite3.connect(old) as db:
            db.execute("""CREATE TABLE telemetry (event_id TEXT PRIMARY KEY, device_id TEXT NOT NULL,
                          seq INTEGER NOT NULL, observed_at TEXT NOT NULL, metric TEXT NOT NULL,
                          value REAL NOT NULL, unit TEXT NOT NULL, source TEXT NOT NULL)""")
            db.execute("INSERT INTO telemetry VALUES ('x', 'd', 1, 't', 'temperature', 20.0, 'C', 'sensor')")
        store.init_db(old)
        store.init_db(old)                                   # повторний виклик нічого не ламає
        with sqlite3.connect(old) as db:
            columns = [row[1] for row in db.execute("PRAGMA table_info(telemetry)")]
            kept = db.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0]
        self.assertIn("received_at", columns)
        self.assertEqual(kept, 1)                            # старі дані збережено


if __name__ == "__main__":
    unittest.main()