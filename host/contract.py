import json
import uuid
from datetime import datetime, timezone

DEVICE_ID = "stm32-f411-01"
TOPIC_TELEMETRY = f"pzir/v15/{DEVICE_ID}/telemetry"
TOPIC_ERROR = f"pzir/v15/{DEVICE_ID}/error"
TOPIC_CMD = f"pzir/v15/{DEVICE_ID}/cmd"
TOPIC_ACK = f"pzir/v15/{DEVICE_ID}/ack"

# sensor    - реальне вимірювання DS18B20 без змін
# modeled   - реальне вимірювання, до якого шлюз додав зсув (--offset)
# simulated - значення з файлу сценарію (режим відтворення)
ALLOWED_SOURCES = {"sensor", "modeled", "simulated"}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_event_id() -> str:
    """Унікальний ідентифікатор події (UUID4), ключ дедуплікації в БД."""
    return str(uuid.uuid4())


def _check_event_id(value) -> None:
    if not isinstance(value, str):
        raise ValueError("event_id must be string")
    if str(uuid.UUID(value)) != value:
        raise ValueError("event_id must be a canonical lowercase UUID")


def _check_iso_utc(ts: str) -> None:
    if not isinstance(ts, str):
        raise ValueError("observed_at must be string")
    stamp = datetime.fromisoformat(ts)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("timezone required in observed_at")


def make_telemetry_event(device_id: str, seq: int, temp_c100: int, source: str = "sensor") -> dict:
    return {
        "schema_version": 1,
        "event_id": new_event_id(),
        "device_id": device_id,
        "seq": seq,
        "observed_at": utc_now_iso(),
        "metric": "temperature",
        "value": round(temp_c100 / 100.0, 2),
        "unit": "C",
        "source": source,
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
    _check_event_id(event["event_id"])
    if event["metric"] != "temperature" or event["unit"] != "C":
        raise ValueError("invalid metric or unit")
    if event["source"] not in ALLOWED_SOURCES:
        raise ValueError("invalid source")
    if type(event["value"]) not in (int, float):
        raise ValueError("invalid temperature value")
    if not -55.0 <= event["value"] <= 125.0:
        raise ValueError("temperature out of DS18B20 range")
    _check_iso_utc(event["observed_at"])
    return event


def make_error_event(device_id: str, seq: int, error_code: int, source: str = "sensor") -> dict:
    return {
        "schema_version": 1,
        "event_id": new_event_id(),
        "device_id": device_id,
        "seq": seq,
        "observed_at": utc_now_iso(),
        "metric": "sensor_error",
        "value": error_code,
        "unit": "code",
        "source": source,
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
    _check_event_id(event["event_id"])
    if event["source"] not in ALLOWED_SOURCES:
        raise ValueError("invalid source")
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