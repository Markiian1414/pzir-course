import json
from datetime import datetime, timezone

DEVICE_ID = "stm32-f411-01"
TOPIC_TELEMETRY = f"pzir/v15/{DEVICE_ID}/telemetry"
TOPIC_ERROR = f"pzir/v15/{DEVICE_ID}/error"
TOPIC_CMD = f"pzir/v15/{DEVICE_ID}/cmd"
TOPIC_ACK = f"pzir/v15/{DEVICE_ID}/ack"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check_iso_utc(ts: str) -> None:
    if not isinstance(ts, str):
        raise ValueError("observed_at must be string")
    stamp = datetime.fromisoformat(ts)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("timezone required in observed_at")


def make_telemetry_event(device_id: str, seq: int, temp_c100: int) -> dict:
    return {
        "schema_version": 1,
        "event_id": f"{device_id}-{seq}",
        "device_id": device_id,
        "seq": seq,
        "observed_at": utc_now_iso(),
        "metric": "temperature",
        "value": round(temp_c100 / 100.0, 2),
        "unit": "C",
        "source": "ds18b20",
    }


def validate_telemetry_event(event: dict) -> dict:
    required = {
        "schema_version", "event_id", "device_id", "seq",
        "observed_at", "metric", "value", "unit", "source"
    }
    if not isinstance(event, dict) or set(event) != required:
        raise ValueError("invalid telemetry fields")
    if type(event["schema_version"]) is not int or event["schema_version"] != 1:
        raise ValueError("unsupported schema_version")
    if not isinstance(event["device_id"], str) or not event["device_id"]:
        raise ValueError("invalid device_id")
    if type(event["seq"]) is not int or event["seq"] < 0:
        raise ValueError("invalid seq")
    if event["event_id"] != f'{event["device_id"]}-{event["seq"]}':
        raise ValueError("invalid event_id")
    if event["metric"] != "temperature" or event["unit"] != "C":
        raise ValueError("invalid metric or unit")
    if event["source"] != "ds18b20":
        raise ValueError("invalid source")
    if type(event["value"]) not in (int, float):
        raise ValueError("invalid temperature value")
    if not -55.0 <= event["value"] <= 125.0:
        raise ValueError("temperature out of DS18B20 range")
    _check_iso_utc(event["observed_at"])
    return event


def make_error_event(device_id: str, seq: int, error_code: int) -> dict:
    return {
        "schema_version": 1,
        "event_id": f"{device_id}-err-{seq}",
        "device_id": device_id,
        "seq": seq,
        "observed_at": utc_now_iso(),
        "metric": "sensor_error",
        "value": error_code,
        "unit": "code",
        "source": "ds18b20",
    }


def validate_error_event(event: dict) -> dict:
    required = {
        "schema_version", "event_id", "device_id", "seq",
        "observed_at", "metric", "value", "unit", "source"
    }
    if not isinstance(event, dict) or set(event) != required:
        raise ValueError("invalid error fields")
    if type(event["schema_version"]) is not int or event["schema_version"] != 1:
        raise ValueError("unsupported schema_version")
    if event["event_id"] != f'{event["device_id"]}-err-{event["seq"]}':
        raise ValueError("invalid error event_id")
    if type(event["value"]) is not int:
        raise ValueError("invalid error code")
    _check_iso_utc(event["observed_at"])
    return event


def make_command(device_id: str, command_id: int, state: int) -> dict:
    return {
        "schema_version": 1,
        "command_id": command_id,
        "device_id": device_id,
        "observed_at": utc_now_iso(),
        "action": "set_led",
        "state": state,
    }


def make_ack(device_id: str, command_id: int, status: str = "applied") -> dict:
    return {
        "schema_version": 1,
        "command_id": command_id,
        "device_id": device_id,
        "observed_at": utc_now_iso(),
        "status": status,
    }


def to_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
