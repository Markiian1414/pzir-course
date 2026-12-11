import argparse
import json
import time
from datetime import datetime, timezone
import paho.mqtt.client as mqtt
from contract import (
    DEVICE_ID, TOPIC_TELEMETRY, TOPIC_ERROR, TOPIC_CMD, TOPIC_ACK,
    utc_now_iso, make_command, to_json
)
from store import (
    init_db, save_telemetry, save_error,
    create_command, get_pending_command, mark_command_retry, mark_command_status
)

TEMP_HIGH = 70.0
TEMP_LOW = 65.0
ACK_TIMEOUT_SEC = 4.0
MAX_RETRIES = 3

led_on = False


def send_led_command(client, desired_state: int):
    now = utc_now_iso()
    cid = create_command(DEVICE_ID, desired_state, now)
    cmd = make_command(DEVICE_ID, cid, desired_state)
    client.publish(TOPIC_CMD, to_json(cmd), qos=1)
    print(f"CMD ISSUED: id={cid} state={desired_state}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--broker", default="127.0.0.1")
    args = parser.parse_args()

    init_db()

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe([(TOPIC_TELEMETRY, 1), (TOPIC_ERROR, 1), (TOPIC_ACK, 1)])
            print("PROCESSOR READY", flush=True)
        else:
            print("CONNECT FAILED:", reason_code, flush=True)

    def on_message(client, userdata, message):
        global led_on
        try:
            payload = json.loads(message.payload.decode("utf-8"))
            topic = message.topic

            if topic == TOPIC_TELEMETRY:
                saved = save_telemetry(payload)
                temp = payload["value"]
                print(f"{'SAVED' if saved else 'DUPLICATE'} {payload['event_id']}: {temp} C", flush=True)

                if not saved:
                    return

                # Правило гістерезису 70 / 65
                pending = get_pending_command(DEVICE_ID)
                if pending is None:
                    if temp >= TEMP_HIGH and not led_on:
                        send_led_command(client, 1)
                    elif temp <= TEMP_LOW and led_on:
                        send_led_command(client, 0)

            elif topic == TOPIC_ERROR:
                saved = save_error(payload)
                print(f"{'SAVED' if saved else 'DUPLICATE'} ERROR {payload['event_id']}: code={payload['value']}", flush=True)

            elif topic == TOPIC_ACK:
                cid = payload.get("command_id")
                status = payload.get("status")
                if type(cid) is int and status == "applied":
                    pending = get_pending_command(DEVICE_ID)
                    if pending and pending[0] == cid:
                        led_on = (pending[1] == 1)
                        mark_command_status(cid, "applied", utc_now_iso())
                        print(f"CMD APPLIED: id={cid}, led_on={led_on}", flush=True)

        except (ValueError, TypeError, UnicodeDecodeError) as exc:
            print("REJECTED:", exc, flush=True)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pzir-processor")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.broker, 1883, 60)
    client.loop_start()

    try:
        while True:
            time.sleep(0.5)
            pending = get_pending_command(DEVICE_ID)
            if pending:
                cid, state, updated_at, retries = pending
                elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(updated_at)).total_seconds()
                if elapsed >= ACK_TIMEOUT_SEC:
                    now = utc_now_iso()
                    if retries < MAX_RETRIES:
                        mark_command_retry(cid, now)
                        cmd = make_command(DEVICE_ID, cid, state)
                        client.publish(TOPIC_CMD, to_json(cmd), qos=1)
                        print(f"CMD RETRY ({retries + 1}/{MAX_RETRIES}): id={cid} state={state}", flush=True)
                    else:
                        mark_command_status(cid, "timeout", now)
                        print(f"CMD TIMEOUT: id={cid}", flush=True)
    except KeyboardInterrupt:
        print("STOPPING PROCESSOR...", flush=True)
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
