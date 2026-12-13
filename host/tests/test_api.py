import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import api  # noqa: E402
import contract  # noqa: E402
import store  # noqa: E402
from processor import Processor  # noqa: E402

D = contract.DEVICE_ID


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "api.db")
        self.old_db_path = api.DB_PATH
        api.DB_PATH = self.db
        store.init_db(self.db)
        self.sent = []
        self.proc = Processor(lambda topic, payload: self.sent.append(
            (topic.rsplit("/", 1)[1], json.loads(payload))), self.db)
        self.server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        api.DB_PATH = self.old_db_path

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read(), err.headers

    def get_json(self, path):
        status, body, _ = self.get(path)
        return status, json.loads(body)

    def feed(self, seq, value_c, source="sensor"):
        event = contract.make_telemetry_event(D, seq, int(round(value_c * 100)), source)
        self.proc.handle_message(contract.TOPIC_TELEMETRY, json.dumps(event).encode())
        return event

    def three_hot_samples(self):
        for seq, value in enumerate([71.0, 72.0, 73.0]):
            self.feed(seq, value)
        return self.sent[-1][1]["command_id"]


class ApiTests(ApiTestCase):
    def test_latest_is_null_for_known_device_without_events(self):
        self.assertEqual(self.get_json(f"/api/devices/{D}/latest"), (200, None))
        self.assertEqual(self.get_json(f"/api/devices/{D}/events"), (200, []))

    def test_unknown_route_and_unknown_device_give_404(self):
        self.assertEqual(self.get("/nope")[0], 404)
        self.assertEqual(self.get(f"/api/devices/{D}/other")[0], 404)
        self.assertEqual(self.get("/api/devices/some-other-device/latest")[0], 404)

    def test_bad_parameters_give_400(self):
        for query in ("limit=0", "limit=101", "limit=abc", "limit=-1", "offset=-1", "limit=1_0", "offset=1.5"):
            self.assertEqual(self.get(f"/api/devices/{D}/events?{query}")[0], 400, query)
        self.assertEqual(self.get("/api/devices/bad%20id/latest")[0], 400)
        self.assertEqual(self.get("/api/devices/" + "a" * 65 + "/latest")[0], 400)

    def test_sql_injection_attempt_is_rejected(self):
        self.assertEqual(self.get("/api/devices/x'%20OR%20'1'='1/latest")[0], 400)

    def test_latest_returns_the_newest_event_with_source(self):
        self.feed(0, 20.0, "sensor")
        last = self.feed(1, 21.5, "simulated")
        status, item = self.get_json(f"/api/devices/{D}/latest")
        self.assertEqual(status, 200)
        self.assertEqual(item["event_id"], last["event_id"])
        self.assertEqual((item["value"], item["unit"], item["source"]), (21.5, "C", "simulated"))

    def test_events_are_chronological_and_offset_counts_from_the_newest(self):
        for seq in range(6):
            self.feed(seq, 20.0 + seq)
        _, last_three = self.get_json(f"/api/devices/{D}/events?limit=3")
        self.assertEqual([e["seq"] for e in last_three], [3, 4, 5])
        _, shifted = self.get_json(f"/api/devices/{D}/events?limit=3&offset=2")
        self.assertEqual([e["seq"] for e in shifted], [1, 2, 3])

    def test_dashboard_page_is_served(self):
        status, body, headers = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("<title>".encode(), body)


class ApiStateTests(ApiTestCase):
    def test_state_is_empty_before_any_data(self):
        _, state = self.get_json(f"/api/devices/{D}/state")
        self.assertIsNone(state["alarm"])
        self.assertIsNone(state["last_command"])
        self.assertIsNone(state["led"])

    def test_led_is_unknown_until_ack_then_on(self):
        cid = self.three_hot_samples()
        _, state = self.get_json(f"/api/devices/{D}/state")
        self.assertTrue(state["alarm"]["on"])
        self.assertEqual(state["last_command"]["status"], "pending")
        self.assertEqual(state["led"], "unknown")
        self.proc.handle_message(contract.TOPIC_ACK, json.dumps(contract.make_ack(D, cid)).encode())
        _, state = self.get_json(f"/api/devices/{D}/state")
        self.assertEqual((state["last_command"]["status"], state["led"]), ("applied", "on"))

    def test_without_ack_the_led_stays_unknown_not_off(self):
        self.three_hot_samples()
        expires = datetime.fromisoformat(self.sent[-1][1]["expires_at"])
        self.proc.check_timeouts(expires + timedelta(seconds=1))
        _, state = self.get_json(f"/api/devices/{D}/state")
        self.assertEqual(state["last_command"]["status"], "timeout")
        self.assertEqual(state["led"], "unknown")

    def test_last_sensor_error_is_reported(self):
        error = contract.make_error_event(D, 0, 3)
        self.proc.handle_message(contract.TOPIC_ERROR, json.dumps(error).encode())
        _, state = self.get_json(f"/api/devices/{D}/state")
        self.assertEqual(state["last_error"]["error_code"], 3)


if __name__ == "__main__":
    unittest.main()