import argparse
import json
import time
from datetime import datetime, timedelta, timezone

import paho.mqtt.client as mqtt

from contract import (
    DEVICE_ID, TOPIC_TELEMETRY, TOPIC_ERROR, TOPIC_CMD, TOPIC_ACK,
    utc_now_iso, make_command, to_json
)
from policy import AlarmState, advance, on_invalid
from store import (
    DB_PATH, init_db, save_telemetry, save_error,
    create_command, get_pending_command, mark_command_retry, mark_command_status,
    supersede_pending, load_rule_state, save_rule_state, save_rejection
)

ACK_TIMEOUT_SEC = 4.0      # як часто повторювати команду, на яку немає ACK
COMMAND_TTL_SEC = 10.0     # термін дії команди: expires_at = issued_at + TTL


def topic_device(topic: str):
    """pzir/v15/<device_id>/<тип> -> device_id (або None, якщо тема несподівана)."""
    parts = topic.split("/")
    return parts[2] if len(parts) == 4 else None


class Processor:
    """Обробник подій: валідація, збереження, правило, команди."""

    def __init__(self, publish, db_path: str = DB_PATH):
        self.publish = publish          # publish(topic, payload_str)
        self.db_path = db_path
        init_db(db_path)
        row = load_rule_state(DEVICE_ID, db_path)
        if row is None:
            self.state = AlarmState()
        else:
            self.state = AlarmState(bool(row[0]), row[1], row[2], row[3])
            print(f"RULE STATE RESTORED: on={self.state.on} hot={self.state.hot} "
                  f"cool={self.state.cool} last_seq={self.state.last_seq}", flush=True)

    # ---------- допоміжне ----------
    def _persist_state(self) -> None:
        s = self.state
        save_rule_state(DEVICE_ID, int(s.on), s.hot, s.cool, s.last_seq,
                        utc_now_iso(), self.db_path)

    def _issue_command(self, action: str) -> None:
        led_state = 1 if action == "alarm_on" else 0
        now = utc_now_iso()
        expires = (datetime.fromisoformat(now) + timedelta(seconds=COMMAND_TTL_SEC)).isoformat()
        supersede_pending(DEVICE_ID, now, self.db_path)
        cid = create_command(DEVICE_ID, led_state, now, expires, self.db_path)
        cmd = make_command(DEVICE_ID, cid, led_state, now, expires)
        self.publish(TOPIC_CMD, to_json(cmd))
        print(f"CMD ISSUED: id={cid} action={action} state={led_state}", flush=True)

    # ---------- вхідні повідомлення ----------
    def handle_message(self, topic: str, raw: bytes) -> None:
        try:
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("payload must be a JSON object")
            if payload.get("device_id") != topic_device(topic):
                raise ValueError("device_id in payload does not match the topic")
            if topic == TOPIC_TELEMETRY:
                self._on_telemetry(payload)
            elif topic == TOPIC_ERROR:
                self._on_error(payload)
            elif topic == TOPIC_ACK:
                self._on_ack(payload)
        except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
            print("REJECTED:", exc, flush=True)
            save_rejection(topic, str(exc), raw, utc_now_iso(), self.db_path)
            if topic == TOPIC_TELEMETRY:
                # невалідна подія не є нормальним зразком: серія обривається
                self.state = on_invalid(self.state)
                self._persist_state()

    def _on_telemetry(self, payload: dict) -> None:
        saved = save_telemetry(payload, self.db_path)   # перевіряє схему та межі
        temp = payload["value"]
        print(f"{'SAVED' if saved else 'DUPLICATE'} {payload['event_id']}: {temp} C", flush=True)
        if not saved:
            return                                      # дубль правило не запускає

        new_state, action = advance(self.state, payload["seq"], temp)
        if action:
            self._issue_command(action)                 # спершу команда, потім стан
        self.state = new_state
        self._persist_state()

    def _on_error(self, payload: dict) -> None:
        saved = save_error(payload, self.db_path)
        print(f"{'SAVED' if saved else 'DUPLICATE'} ERROR {payload['event_id']}: "
              f"code={payload['value']}", flush=True)
        if not saved:
            return
        self.state = on_invalid(self.state, payload["seq"])
        self._persist_state()

    def _on_ack(self, payload: dict) -> None:
        cid = payload.get("command_id")
        status = payload.get("status")
        if type(cid) is int and status == "applied":
            pending = get_pending_command(DEVICE_ID, self.db_path)
            if pending and pending[0] == cid:
                mark_command_status(cid, "applied", utc_now_iso(), self.db_path)
                print(f"CMD APPLIED: id={cid}, led_state={pending[1]}", flush=True)

    # ---------- тайм-аути команд ----------
    def check_timeouts(self, now=None) -> None:
        pending = get_pending_command(DEVICE_ID, self.db_path)
        if not pending:
            return
        cid, state, updated_at, retries, created_at, expires_at = pending
        now_dt = now or datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        deadline = (datetime.fromisoformat(expires_at) if expires_at
                    else datetime.fromisoformat(created_at) + timedelta(seconds=COMMAND_TTL_SEC))
        if now_dt >= deadline:
            # ACK не прийшов до кінця терміну дії: статус команди невідомий, не "виконано"
            mark_command_status(cid, "timeout", now_iso, self.db_path)
            print(f"CMD TIMEOUT: id={cid} (немає ACK до expires_at, стан невідомий)", flush=True)
            return
        if (now_dt - datetime.fromisoformat(updated_at)).total_seconds() >= ACK_TIMEOUT_SEC:
            mark_command_retry(cid, now_iso, self.db_path)
            self.publish(TOPIC_CMD, to_json(make_command(DEVICE_ID, cid, state,
                                                        created_at, deadline.isoformat())))
            print(f"CMD RETRY ({retries + 1}): id={cid} state={state}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--broker", default="127.0.0.1")
    args = parser.parse_args()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pzir-processor")

    def publish(topic: str, payload: str) -> None:
        client.publish(topic, payload, qos=1)

    processor = Processor(publish)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe([(TOPIC_TELEMETRY, 1), (TOPIC_ERROR, 1), (TOPIC_ACK, 1)])
            print("PROCESSOR READY", flush=True)
        else:
            print("CONNECT FAILED:", reason_code, flush=True)

    def on_message(client, userdata, message):
        processor.handle_message(message.topic, message.payload)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.broker, 1883, 60)
    client.loop_start()

    try:
        while True:
            time.sleep(0.5)
            processor.check_timeouts()
    except KeyboardInterrupt:
        print("STOPPING PROCESSOR...", flush=True)
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()