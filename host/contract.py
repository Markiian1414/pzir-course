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

# Політика часу: подія старша за MAX_EVENT_AGE_SEC або «з майбутнього» (дрейф годинників) відхиляється.
MAX_EVENT_AGE_SEC = 30.0
MAX_FUTURE_SEC = 5.0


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


def check_fresh(observed_at: str, received_at: str,
                max_age_sec: float = MAX_EVENT_AGE_SEC, max_future_sec: float = MAX_FUTURE_SEC) -> None:
    """Відхиляє події зі старим часом і з майбутнього (обидва часи в UTC з часовим поясом)."""
    delta = (datetime.fromisoformat(received_at) - datetime.fromisoformat(observed_at)).total_seconds()
    if delta > max_age_sec:
        raise ValueError(f"stale event: observed {delta:.0f} s before receipt")
    if delta < -max_future_sec:
        raise ValueError(f"event from the future: observed {-delta:.0f} s after receipt")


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


def make_command(device_id: str, command_id: int, state: int,
                 issued_at: str, expires_at: str) -> dict:
    return {
        "schema_version": 1,
        "command_id": command_id,
        "device_id": device_id,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "action": "set_led",
        "state": state,
    }


def validate_command(cmd: dict, now=None) -> dict:
    """Перевіряє команду; прострочену (expires_at у минулому) відхиляє."""
    required = {"schema_version", "command_id", "device_id",
                "issued_at", "expires_at", "action", "state"}
    if not isinstance(cmd, dict) or set(cmd) != required:
        raise ValueError("invalid command fields")
    if type(cmd["schema_version"]) is not int or cmd["schema_version"] != 1:
        raise ValueError("unsupported schema_version")
    if type(cmd["command_id"]) is not int or cmd["command_id"] < 0:
        raise ValueError("invalid command_id")
    if type(cmd["state"]) is not int or cmd["state"] not in (0, 1):
        raise ValueError("invalid command state")
    _check_iso_utc(cmd["issued_at"])
    _check_iso_utc(cmd["expires_at"])
    expires = datetime.fromisoformat(cmd["expires_at"])
    if expires < datetime.fromisoformat(cmd["issued_at"]):
        raise ValueError("expires_at is earlier than issued_at")
    if (now or datetime.now(timezone.utc)) >= expires:
        raise ValueError("command expired")
    return cmd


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