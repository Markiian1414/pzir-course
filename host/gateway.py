import argparse
import json
import re
import threading
import time

import paho.mqtt.client as mqtt
import serial

from contract import (
    DEVICE_ID, TOPIC_TELEMETRY, TOPIC_ERROR, TOPIC_CMD, TOPIC_ACK,
    make_telemetry_event, make_error_event, make_ack, to_json, validate_command
)
from scenario import load_scenario, replay

serial_lock = threading.Lock()

MAX_LINE_LEN = 64
_LINE_RE = re.compile(r"^([SEA]),(\d+),(-?\d+|applied)$", re.ASCII)


def parse_uart_line(line: str):
    """Розбирає рядок від плати.

    Повертає (kind, число, число|"applied") або None, якщо рядок пошкоджений.
    Ніколи не піднімає виняток: сміття на UART не повинно зупиняти шлюз.
    """
    line = line.strip()
    if len(line) > MAX_LINE_LEN:
        return None
    match = _LINE_RE.match(line)
    if match is None:
        return None
    kind, first, second = match.groups()
    if kind == "A":
        return ("A", int(first), second) if second == "applied" else None
    if second == "applied":
        return None
    return (kind, int(first), int(second))


def command_to_wire(payload: bytes, now=None):
    """Команда з MQTT -> рядок для плати C,<id>,<0|1>.

    None: команда для іншого пристрою.
    ValueError: команда некоректна або прострочена (прострочену на плату не передаємо).
    """
    cmd = json.loads(payload.decode("utf-8"))
    if not isinstance(cmd, dict):
        raise ValueError("command must be a JSON object")
    if cmd.get("device_id") != DEVICE_ID:
        return None
    validate_command(cmd, now)
    return f"C,{cmd['command_id']},{cmd['state']}\n".encode("ascii")


def handle_uart_line(line: str, publish, offset: float = 0.0, accept_samples: bool = True) -> bool:
    """Обробляє один рядок від плати.

    publish(topic, payload_str) - функція відправки в MQTT.
    accept_samples=False (режим відтворення): вимірювання S/E від плати ігноруються,
    а підтвердження A обробляються як завжди.
    Повертає True, якщо рядок коректний, і False, якщо його відкинуто.
    """
    parsed = parse_uart_line(line)
    if parsed is None:
        print(f"UART INVALID LINE: {line[:MAX_LINE_LEN]!r}", flush=True)
        return False

    kind, val1, val2 = parsed
    if kind in ("S", "E") and not accept_samples:
        return True
    source = "modeled" if offset else "sensor"
    if kind == "S":
        shifted_temp_c100 = val2 + int(round(offset * 100))
        event = make_telemetry_event(DEVICE_ID, val1, shifted_temp_c100, source)
        publish(TOPIC_TELEMETRY, to_json(event))
        print(f"PUB TELEMETRY: seq={val1} {event['event_id']} = {event['value']} C", flush=True)
    elif kind == "E":
        event = make_error_event(DEVICE_ID, val1, val2, source)
        publish(TOPIC_ERROR, to_json(event))
        print(f"PUB ERROR: seq={val1} {event['event_id']} code={val2}", flush=True)
    elif kind == "A":
        ack = make_ack(DEVICE_ID, val1, "applied")
        publish(TOPIC_ACK, to_json(ack))
        print(f"PUB ACK: command_id={val1}", flush=True)
    return True


def open_serial(port: str, baud: int):
    return serial.Serial(port, baud, timeout=1.0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--broker", default="127.0.0.1")
    parser.add_argument("--offset", type=float, default=0.0,
                        help="Зміщення температури в °C (дані позначаються source=modeled)")
    parser.add_argument("--replay", metavar="CSV",
                        help="Відтворити сценарій із CSV замість вимірювань плати (source=simulated)")
    parser.add_argument("--speed", type=float, default=1.0,
                        help="Прискорення відтворення сценарію (наприклад, 4)")
    args = parser.parse_args()
    if args.speed <= 0:
        parser.error("--speed must be positive")
    try:
        scenario_rows = load_scenario(args.replay) if args.replay else None
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    ser = None  # поточне з'єднання з платою (None, поки порт не відкрито)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe(TOPIC_CMD, qos=1)
            print("GATEWAY MQTT READY", flush=True)
        else:
            print("MQTT CONNECT FAILED:", reason_code, flush=True)

    def on_message(client, userdata, message):
        try:
            wire_cmd = command_to_wire(message.payload)
            if wire_cmd is None:
                return
            if ser is None:
                raise ValueError("UART is not connected")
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

    def publish(topic: str, payload: str) -> None:
        client.publish(topic, payload, qos=1)

    stop_replay = threading.Event()
    replay_thread = None
    if scenario_rows is not None:
        replay_thread = threading.Thread(
            target=replay, args=(scenario_rows, publish, args.speed, stop_replay), daemon=True)
        replay_thread.start()

    try:
        while True:
            if ser is None:
                try:
                    ser = open_serial(args.port, args.baud)
                    print(f"UART OPENED: {args.port} @ {args.baud} (offset={args.offset:+.1f} C)", flush=True)
                except (serial.SerialException, OSError) as exc:
                    print(f"UART OPEN FAILED: {exc}; retry in 2 s", flush=True)
                    time.sleep(2.0)
                    continue

            try:
                raw = ser.readline()
            except (serial.SerialException, OSError) as exc:
                print(f"UART LOST: {exc}", flush=True)
                try:
                    ser.close()
                except Exception:
                    pass
                ser = None
                continue

            if not raw:
                continue
            try:
                line = raw.decode("ascii").strip()
            except UnicodeDecodeError:
                print("UART GARBAGE BYTES DROPPED", flush=True)
                continue
            if not line:
                continue

            handle_uart_line(line, publish, args.offset, accept_samples=scenario_rows is None)
    except KeyboardInterrupt:
        print("STOPPING GATEWAY...", flush=True)
    finally:
        stop_replay.set()
        if replay_thread is not None:
            replay_thread.join(timeout=2.0)
        client.loop_stop()
        client.disconnect()
        if ser is not None:
            ser.close()


if __name__ == "__main__":
    main()