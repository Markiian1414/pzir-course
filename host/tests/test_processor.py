import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contract  # noqa: E402
from processor import Processor  # noqa: E402
from scenario import ScenarioPlayer, load_scenario  # noqa: E402

SCENARIO = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "scenarios", "overheat.csv")


class ProcessorTestCase(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "test.db")
        self.sent = []
        self.proc = self.new_processor()

    def new_processor(self):
        return Processor(lambda topic, payload: self.sent.append(
            (topic.rsplit("/", 1)[1], json.loads(payload))), self.db)

    def feed(self, event, topic=contract.TOPIC_TELEMETRY):
        self.proc.handle_message(topic, json.dumps(event).encode())

    def telemetry(self, seq, value_c):
        return contract.make_telemetry_event(contract.DEVICE_ID, seq, int(round(value_c * 100)))

    def rows(self, table):
        with sqlite3.connect(self.db) as db:
            return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def commands(self):
        return [p["state"] for t, p in self.sent if t == "cmd"]


class ProcessorTests(ProcessorTestCase):
    def test_t4_duplicate_event_id_gives_one_record_and_no_extra_command(self):
        for seq, value in enumerate([60.0, 71.0, 72.0]):
            self.feed(self.telemetry(seq, value))
        trigger = self.telemetry(3, 73.0)
        self.feed(trigger)
        self.feed(trigger)                                   # той самий event_id вдруге
        self.assertEqual(self.rows("telemetry"), 4)
        self.assertEqual(self.commands(), [1])

    def test_t5_wrong_value_is_rejected_and_nothing_is_stored(self):
        bad = self.telemetry(0, 72.0)
        bad["value"] = "hot"
        self.feed(bad)
        self.assertEqual(self.rows("telemetry"), 0)
        self.assertEqual(self.commands(), [])

    def test_wrong_value_breaks_the_streak(self):
        self.feed(self.telemetry(0, 71.0))
        self.feed(self.telemetry(1, 72.0))
        bad = self.telemetry(2, 73.0)
        bad["value"] = "n/a"
        self.feed(bad)
        self.feed(self.telemetry(3, 74.0))
        self.assertEqual(self.commands(), [])

    def test_ack_marks_command_applied(self):
        for seq, value in enumerate([71.0, 72.0, 73.0]):
            self.feed(self.telemetry(seq, value))
        cid = self.sent[-1][1]["command_id"]
        self.feed(contract.make_ack(contract.DEVICE_ID, cid), contract.TOPIC_ACK)
        with sqlite3.connect(self.db) as db:
            status = db.execute("SELECT status FROM commands WHERE command_id = ?", (cid,)).fetchone()[0]
        self.assertEqual(status, "applied")

    def test_t7_no_ack_gives_timeout_not_applied(self):
        for seq, value in enumerate([71.0, 72.0, 73.0]):
            self.feed(self.telemetry(seq, value))
        cid = self.sent[-1][1]["command_id"]
        now = datetime.now(timezone.utc)
        for second in (5, 10, 15, 20):                       # перевірки без жодного ACK
            self.proc.check_timeouts(now + timedelta(seconds=second))
        with sqlite3.connect(self.db) as db:
            status = db.execute("SELECT status FROM commands WHERE command_id = ?", (cid,)).fetchone()[0]
        self.assertEqual(status, "timeout")                  # невідомо, а не applied
        published = len([1 for t, _ in self.sent if t == "cmd"])
        self.assertEqual(published, 2)                       # відправка і одне повторення до кінця терміну

    def test_ack_for_superseded_command_is_ignored(self):
        for seq, value in enumerate([71.0, 72.0, 73.0]):
            self.feed(self.telemetry(seq, value))            # alarm_on, команда 1
        first = self.sent[-1][1]["command_id"]
        self.feed(self.telemetry(3, 60.0))
        self.feed(self.telemetry(4, 60.0))                   # alarm_off, команда 2 замінює 1
        self.feed(contract.make_ack(contract.DEVICE_ID, first), contract.TOPIC_ACK)
        with sqlite3.connect(self.db) as db:
            status = db.execute("SELECT status FROM commands WHERE command_id = ?", (first,)).fetchone()[0]
        self.assertEqual(status, "superseded")

    def test_t10_rule_state_survives_processor_restart(self):
        self.feed(self.telemetry(0, 71.0))
        self.feed(self.telemetry(1, 72.0))
        self.proc = self.new_processor()                     # «перезапуск» процесора
        self.feed(self.telemetry(2, 73.0))
        self.assertEqual(self.commands(), [1])

    def test_garbage_payloads_do_not_crash_the_processor(self):
        for raw in (b"not json", b"[]", b"\xff\xfe", b'{"x": 1}'):
            self.proc.handle_message(contract.TOPIC_TELEMETRY, raw)
        self.proc.handle_message(contract.TOPIC_ACK, b"[1, 2]")
        self.assertEqual(self.rows("telemetry"), 0)


class ScenarioTests(ProcessorTestCase):
    def test_scenario_file_is_valid_and_large_enough(self):
        rows = load_scenario(SCENARIO)
        self.assertGreaterEqual(len([r for r in rows if r.quality in ("ok", "error", "bad", "dup")]), 30)
        self.assertTrue({"ok", "error", "dup", "gap", "bad"} <= {r.quality for r in rows})
        values = [float(r.value) for r in rows if r.quality == "ok"]
        self.assertTrue(any(v < 65 for v in values) and any(v > 70 for v in values))

    def test_scenario_gives_four_commands_in_the_right_order(self):
        player = ScenarioPlayer()
        for row in load_scenario(SCENARIO):
            for topic, payload in player.messages_for(row):
                self.proc.handle_message(topic, payload.encode())
        self.assertEqual(self.commands(), [1, 0, 1, 0])      # on, off, on, off
        self.assertEqual(self.rows("errors"), 1)
        ok_rows = len([r for r in load_scenario(SCENARIO) if r.quality == "ok"])
        self.assertEqual(self.rows("telemetry"), ok_rows)    # dup і bad у БД не потрапили

    def test_scenario_events_are_marked_simulated(self):
        player = ScenarioPlayer()
        first = load_scenario(SCENARIO)[0]
        (_, payload), = player.messages_for(first)
        self.assertEqual(json.loads(payload)["source"], "simulated")

    def test_bad_scenario_files_are_rejected(self):
        folder = tempfile.mkdtemp()
        cases = {
            "header.csv": "time,value\n0,1\n",
            "quality.csv": "offset_s,value,quality\n0,1,wow\n",
            "order.csv": "offset_s,value,quality\n5,50,ok\n1,50,ok\n",
            "number.csv": "offset_s,value,quality\n0,abc,ok\n",
        }
        for name, text in cases.items():
            path = os.path.join(folder, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            with self.assertRaises(ValueError, msg=name):
                load_scenario(path)


if __name__ == "__main__":
    unittest.main()