import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contract  # noqa: E402
import gateway  # noqa: E402
import store  # noqa: E402
from processor import Processor, ACK_TIMEOUT_SEC, COMMAND_TTL_SEC  # noqa: E402


def fresh_command(command_id=5, state=1, ttl=10.0, device_id=contract.DEVICE_ID, issued_ago=0.0):
    issued = datetime.now(timezone.utc) - timedelta(seconds=issued_ago)
    return contract.make_command(device_id, command_id, state, issued.isoformat(),
                                 (issued + timedelta(seconds=ttl)).isoformat())


def expired_command():
    """Команда, видана 20 с тому з терміном дії 10 с: уже прострочена."""
    return fresh_command(ttl=10.0, issued_ago=20.0)


class CommandContractTests(unittest.TestCase):
    def test_fresh_command_is_accepted(self):
        contract.validate_command(fresh_command())

    def test_expired_command_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "expired"):
            contract.validate_command(expired_command())

    def test_command_expires_exactly_at_expires_at(self):
        cmd = fresh_command(ttl=10.0)
        expires = datetime.fromisoformat(cmd["expires_at"])
        contract.validate_command(cmd, now=expires - timedelta(seconds=1))
        with self.assertRaises(ValueError):
            contract.validate_command(cmd, now=expires)

    def test_bad_commands_are_rejected(self):
        good = fresh_command()
        bad_cases = [
            dict(good, state=2),
            dict(good, state=True),
            dict(good, command_id=-1),
            dict(good, command_id="5"),
            dict(good, expires_at="2026-12-12T10:00:00"),        # без часового поясу
            dict(good, extra=1),
        ]
        missing = dict(good)
        del missing["expires_at"]
        bad_cases.append(missing)
        for case in bad_cases:
            with self.assertRaises(ValueError, msg=str(case)):
                contract.validate_command(case)


class GatewayCommandTests(unittest.TestCase):
    def test_valid_command_goes_to_the_board(self):
        wire = gateway.command_to_wire(json.dumps(fresh_command(7, 1)).encode())
        self.assertEqual(wire, b"C,7,1\n")

    def test_expired_command_is_not_sent_to_the_board(self):
        with self.assertRaises(ValueError):
            gateway.command_to_wire(json.dumps(expired_command()).encode())

    def test_command_for_another_device_is_ignored(self):
        payload = json.dumps(fresh_command(device_id="other-device")).encode()
        self.assertIsNone(gateway.command_to_wire(payload))

    def test_garbage_command_is_rejected(self):
        for raw in (b"not json", b"[]", b'{"device_id": "stm32-f411-01"}'):
            with self.assertRaises(ValueError):
                gateway.command_to_wire(raw)


class CommandLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "test.db")
        self.sent = []
        self.proc = Processor(lambda topic, payload: self.sent.append(
            (topic.rsplit("/", 1)[1], json.loads(payload))), self.db)
        for seq, value in enumerate([71.0, 72.0, 73.0]):
            event = contract.make_telemetry_event(contract.DEVICE_ID, seq, int(value * 100))
            self.proc.handle_message(contract.TOPIC_TELEMETRY, json.dumps(event).encode())
        self.first = self.sent[-1][1]

    def commands_sent(self):
        return [p for t, p in self.sent if t == "cmd"]

    def status(self, cid):
        with sqlite3.connect(self.db) as db:
            return db.execute("SELECT status FROM commands WHERE command_id = ?", (cid,)).fetchone()[0]

    def test_command_carries_issued_at_and_expires_at(self):
        issued = datetime.fromisoformat(self.first["issued_at"])
        expires = datetime.fromisoformat(self.first["expires_at"])
        self.assertEqual((expires - issued).total_seconds(), COMMAND_TTL_SEC)
        contract.validate_command(self.first)

    def test_retry_keeps_the_same_id_and_deadline(self):
        created = datetime.fromisoformat(self.first["issued_at"])
        self.proc.check_timeouts(created + timedelta(seconds=ACK_TIMEOUT_SEC + 0.5))
        retry = self.commands_sent()[-1]
        self.assertEqual(len(self.commands_sent()), 2)
        self.assertEqual(retry["command_id"], self.first["command_id"])
        self.assertEqual(retry["expires_at"], self.first["expires_at"])    # термін не подовжується
        self.assertEqual(retry["issued_at"], self.first["issued_at"])

    def test_no_retries_after_expiry_and_status_is_timeout(self):
        expires = datetime.fromisoformat(self.first["expires_at"])
        self.proc.check_timeouts(expires + timedelta(seconds=1))
        self.assertEqual(self.status(self.first["command_id"]), "timeout")
        self.proc.check_timeouts(expires + timedelta(seconds=30))
        self.assertEqual(len(self.commands_sent()), 1)                     # жодних повторів після терміну

    def test_late_ack_after_expiry_does_not_mark_applied(self):
        expires = datetime.fromisoformat(self.first["expires_at"])
        self.proc.check_timeouts(expires + timedelta(seconds=1))
        ack = contract.make_ack(contract.DEVICE_ID, self.first["command_id"])
        self.proc.handle_message(contract.TOPIC_ACK, json.dumps(ack).encode())
        self.assertEqual(self.status(self.first["command_id"]), "timeout")

    def test_pending_command_from_old_database_gets_a_default_deadline(self):
        old = os.path.join(tempfile.mkdtemp(), "old.db")
        store.init_db(old)
        created = datetime.now(timezone.utc) - timedelta(seconds=60)
        with sqlite3.connect(old) as db:                                  # команда без expires_at (стара схема)
            db.execute("INSERT INTO commands (device_id, state, status, created_at, updated_at, retries) "
                       "VALUES (?, 1, 'pending', ?, ?, 0)", (contract.DEVICE_ID, created.isoformat(), created.isoformat()))
        proc = Processor(lambda topic, payload: None, old)
        proc.check_timeouts()
        with sqlite3.connect(old) as db:
            self.assertEqual(db.execute("SELECT status FROM commands").fetchone()[0], "timeout")


if __name__ == "__main__":
    unittest.main()