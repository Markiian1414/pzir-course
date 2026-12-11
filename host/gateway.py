import argparse
import json
import threading
import serial
import paho.mqtt.client as mqtt
from contract import (
    DEVICE_ID, TOPIC_TELEMETRY, TOPIC_ERROR, TOPIC_CMD, TOPIC_ACK,
    make_telemetry_event, make_error_event, make_ack, to_json
)

serial_lock = threading.Lock()

def parse_uart_line(line: str):
    parts = line.strip().split(",")
    if len(parts) != 3:
        return None
    kind, p1, p2 = parts
    if kind == "S":
        return ("S", int(p1), int(p2))
    if kind == "E":
        return ("E", int(p1), int(p2))
    if kind == "A" and p2 == "applied":
        return ("A", int(p1), p2)
    return None

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--broker", default="127.0.0.1")
    parser.add_argument("--offset", type=float, default=0.0,
                        help="Зміщення температури в °C для тестування порогів")
    args = parser.parse_args()

    ser = serial.Serial(args.port, args.baud, timeout=1.0)
    print(f"UART OPENED: {args.port} @ {args.baud} (offset={args.offset:+.1f} C)", flush=True)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe(TOPIC_CMD, qos=1)
            print("GATEWAY MQTT READY", flush=True)
        else:
            print("MQTT CONNECT FAILED:", reason_code, flush=True)

    def on_message(client, userdata, message):
        try:
            cmd = json.loads(message.payload.decode("utf-8"))
            if cmd.get("device_id") != DEVICE_ID:
                return
            cid = cmd["command_id"]
            state = cmd["state"]
            if type(cid) is not int or cid < 0 or state not in (0, 1):
                raise ValueError("invalid command payload")

            wire_cmd = f"C,{cid},{state}\n".encode("ascii")
            with serial_lock:
                ser.write(wire_cmd)
                ser.flush()
            print(f"UART TX -> {wire_cmd.decode().strip()}", flush=True)
        except Exception as exc:
            print("CMD REJECTED:", exc, flush=True)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="pzir-gateway")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(args.broker, 1883, 60)
    client.loop_start()

    try:
        while True:
            raw = ser.readline()
            if not raw:
                continue
            try:
                line = raw.decode("ascii").strip()
            except UnicodeDecodeError:
                print("UART GARBAGE BYTES DROPPED", flush=True)
                continue

            if not line:
                continue

            parsed = parse_uart_line(line)
            if parsed is None:
                print(f"UART INVALID LINE: {line}", flush=True)
                continue

            kind, val1, val2 = parsed
            if kind == "S":
                shifted_temp_c100 = val2 + int(round(args.offset * 100))
                event = make_telemetry_event(DEVICE_ID, val1, shifted_temp_c100)
                client.publish(TOPIC_TELEMETRY, to_json(event), qos=1)
                print(f"PUB TELEMETRY: {event['event_id']} = {event['value']} C", flush=True)
            elif kind == "E":
                event = make_error_event(DEVICE_ID, val1, val2)
                client.publish(TOPIC_ERROR, to_json(event), qos=1)
                print(f"PUB ERROR: {event['event_id']} code={val2}", flush=True)
            elif kind == "A":
                ack = make_ack(DEVICE_ID, val1, "applied")
                client.publish(TOPIC_ACK, to_json(ack), qos=1)
                print(f"PUB ACK: command_id={val1}", flush=True)
    except KeyboardInterrupt:
        print("STOPPING GATEWAY...", flush=True)
    finally:
        client.loop_stop()
        client.disconnect()
        ser.close()

if __name__ == "__main__":
    main()
