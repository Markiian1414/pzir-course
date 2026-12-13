import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import contract  # noqa: E402
import gateway  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_valid_lines(self):
        self.assertEqual(gateway.parse_uart_line("S,5,2345"), ("S", 5, 2345))
        self.assertEqual(gateway.parse_uart_line("S,0,-1250"), ("S", 0, -1250))
        self.assertEqual(gateway.parse_uart_line("E,7,1"), ("E", 7, 1))
        self.assertEqual(gateway.parse_uart_line("A,12,applied\r\n"), ("A", 12, "applied"))

    def test_broken_lines_never_raise(self):
        broken = ["", "S", "S,abc,1", "S,1,", "S,1_0,5", "X,1,1", "A,1,nope", "S,1,applied",
                  "S,1,2,3", "S,-1,5", "S," + "9" * 5000 + ",1", "A,1,applied\x00", "\xff\xfe"]
        for line in broken:
            self.assertIsNone(gateway.parse_uart_line(line), repr(line[:20]))


class HandleLineTests(unittest.TestCase):
    def setUp(self):
        self.published = []
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)

    def publish(self, topic, payload):
        self.published.append((topic, json.loads(payload)))

    def test_sample_goes_to_telemetry_as_sensor(self):
        self.assertTrue(gateway.handle_uart_line("S,3,2345", self.publish))
        topic, event = self.published[0]
        self.assertEqual(topic, contract.TOPIC_TELEMETRY)
        self.assertEqual((event["value"], event["source"], event["seq"]), (23.45, "sensor", 3))
        contract.validate_telemetry_event(event)

    def test_offset_marks_data_as_modeled(self):
        gateway.handle_uart_line("S,3,2000", self.publish, offset=50.0)
        event = self.published[0][1]
        self.assertEqual((event["value"], event["source"]), (70.0, "modeled"))

    def test_sensor_error_goes_to_error_topic(self):
        gateway.handle_uart_line("E,4,1", self.publish)
        topic, event = self.published[0]
        self.assertEqual((topic, event["value"]), (contract.TOPIC_ERROR, 1))
        contract.validate_error_event(event)

    def test_ack_goes_to_ack_topic(self):
        gateway.handle_uart_line("A,9,applied", self.publish)
        topic, ack = self.published[0]
        self.assertEqual((topic, ack["command_id"], ack["status"]), (contract.TOPIC_ACK, 9, "applied"))

    def test_same_seq_after_board_restart_gets_a_new_event_id(self):
        gateway.handle_uart_line("S,0,2000", self.publish)
        gateway.handle_uart_line("S,0,2000", self.publish)
        self.assertNotEqual(self.published[0][1]["event_id"], self.published[1][1]["event_id"])

    def test_garbage_line_publishes_nothing(self):
        self.assertFalse(gateway.handle_uart_line("S,abc,1", self.publish))
        self.assertEqual(self.published, [])

    def test_replay_mode_ignores_board_samples_but_keeps_acks(self):
        gateway.handle_uart_line("S,1,2000", self.publish, accept_samples=False)
        gateway.handle_uart_line("E,2,1", self.publish, accept_samples=False)
        gateway.handle_uart_line("A,3,applied", self.publish, accept_samples=False)
        self.assertEqual([topic for topic, _ in self.published], [contract.TOPIC_ACK])


class FakeMqttClient:
    published = []

    def __init__(self, *args, **kwargs):
        pass

    def connect(self, *args, **kwargs):
        pass

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def publish(self, topic, payload, qos=0):
        FakeMqttClient.published.append((topic, json.loads(payload)))


class FakeSerial:
    def __init__(self, script):
        self.script = script

    def readline(self):
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self):
        pass

    def write(self, data):
        pass

    def flush(self):
        pass


class GatewayLoopTests(unittest.TestCase):
    def test_garbage_port_loss_and_reconnect_do_not_stop_the_gateway(self):
        """T8 для UART: сміття відкидається, обрив порту переживається, після відновлення дані йдуть."""
        FakeMqttClient.published = []
        script = [
            b"S,0,2345\r\n", b"S,abc,1\r\n", b"\xff\xfe\x80\r\n", b"E,1,1\r\n",
            gateway.serial.SerialException("device disconnected"),     # обрив порту
            b"A,5,applied\r\n", b"S,0,2400\r\n",                       # після відновлення seq знову з 0
            KeyboardInterrupt(),
        ]
        opens = []

        def fake_open(port, baud):
            opens.append(port)
            if len(opens) == 2:                                        # перша спроба перепідключення невдала
                raise gateway.serial.SerialException("busy")
            return FakeSerial(script)

        output = io.StringIO()
        with mock.patch.object(gateway.mqtt, "Client", FakeMqttClient), \
                mock.patch.object(gateway, "open_serial", fake_open), \
                mock.patch.object(gateway.time, "sleep", lambda s: None), \
                mock.patch.object(sys, "argv", ["gateway.py"]), \
                contextlib.redirect_stdout(output):
            gateway.main()

        topics = [topic.rsplit("/", 1)[1] for topic, _ in FakeMqttClient.published]
        self.assertEqual(topics, ["telemetry", "error", "ack", "telemetry"])
        text = output.getvalue()
        self.assertIn("UART LOST", text)
        self.assertIn("UART OPEN FAILED", text)
        self.assertEqual(text.count("UART OPENED"), 2)
        ids = [p["event_id"] for _, p in FakeMqttClient.published if "event_id" in p]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()