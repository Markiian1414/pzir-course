"""HTTP API та сторінка моніторингу (стандартна бібліотека, лише читання БД).

  GET /                                   сторінка dashboard.html
  GET /api/devices/<id>/latest            остання подія або null
  GET /api/devices/<id>/events?limit=&offset=   до limit подій у часовому порядку
  GET /api/devices/<id>/state             тривога, остання команда, стан світлодіода, остання помилка
"""
import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from contract import DEVICE_ID
from store import DB_PATH, init_db

DASHBOARD = Path(__file__).with_name("dashboard.html")
DEVICE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
INT_RE = re.compile(r"-?[0-9]{1,9}")
EVENT_COLUMNS = "event_id, device_id, seq, observed_at, metric, value, unit, source"


def query_all(sql: str, params: tuple = ()) -> list:
    with closing(sqlite3.connect(DB_PATH, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params).fetchall()]


def int_param(query: dict, name: str, default: int, low: int, high: int) -> int:
    raw = query.get(name, [str(default)])[0]
    if not INT_RE.fullmatch(raw):
        raise ValueError(f"invalid {name}")
    value = int(raw)
    if not low <= value <= high:
        raise ValueError(f"{name} must be {low}..{high}")
    return value


def device_is_known(device_id: str) -> bool:
    if device_id == DEVICE_ID:
        return True
    return bool(query_all("SELECT 1 FROM telemetry WHERE device_id = ? LIMIT 1", (device_id,))
                or query_all("SELECT 1 FROM errors WHERE device_id = ? LIMIT 1", (device_id,)))


def get_latest(device_id: str):
    rows = query_all(f"SELECT {EVENT_COLUMNS} FROM telemetry WHERE device_id = ? "
                     "ORDER BY rowid DESC LIMIT 1", (device_id,))
    return rows[0] if rows else None


def get_events(device_id: str, limit: int, offset: int) -> list:
    rows = query_all(f"SELECT {EVENT_COLUMNS} FROM telemetry WHERE device_id = ? "
                     "ORDER BY rowid DESC LIMIT ? OFFSET ?", (device_id, limit, offset))
    rows.reverse()                      # у часовому порядку: від старішої до новішої
    return rows


def get_state(device_id: str) -> dict:
    rule = query_all("SELECT alarm_on, hot, cool, updated_at FROM rule_state WHERE device_id = ?",
                     (device_id,))
    commands = query_all("SELECT command_id, state, status, created_at, updated_at, retries "
                         "FROM commands WHERE device_id = ? ORDER BY command_id DESC LIMIT 1",
                         (device_id,))
    errors = query_all("SELECT event_id, seq, observed_at, error_code, source FROM errors "
                       "WHERE device_id = ? ORDER BY rowid DESC LIMIT 1", (device_id,))

    alarm = None
    if rule:
        alarm = {"on": bool(rule[0]["alarm_on"]), "hot": rule[0]["hot"],
                 "cool": rule[0]["cool"], "updated_at": rule[0]["updated_at"]}
    last_command = commands[0] if commands else None
    # Світлодіод «відомий» лише після підтвердження (ACK); без нього стан невідомий.
    if last_command is None:
        led = None
    elif last_command["status"] == "applied":
        led = "on" if last_command["state"] else "off"
    else:
        led = "unknown"
    return {"device_id": device_id, "alarm": alarm, "last_command": last_command,
            "led": led, "last_error": errors[0] if errors else None}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            return self.send_bytes(200, DASHBOARD.read_bytes(), "text/html; charset=utf-8")

        parts = url.path.strip("/").split("/")
        if len(parts) != 4 or parts[:2] != ["api", "devices"] \
                or parts[3] not in ("latest", "events", "state"):
            return self.reply(404, {"error": "route not found"})
        device_id, kind = parts[2], parts[3]
        if not DEVICE_RE.fullmatch(device_id):
            return self.reply(400, {"error": "invalid device_id"})

        query = parse_qs(url.query)
        try:
            limit = int_param(query, "limit", 30, 1, 100)
            offset = int_param(query, "offset", 0, 0, 1_000_000)
            if not device_is_known(device_id):
                return self.reply(404, {"error": "unknown device"})
            if kind == "latest":
                return self.reply(200, get_latest(device_id))
            if kind == "events":
                return self.reply(200, get_events(device_id, limit, offset))
            return self.reply(200, get_state(device_id))
        except ValueError as exc:
            return self.reply(400, {"error": str(exc)})
        except sqlite3.Error as exc:
            return self.reply(500, {"error": f"database error: {exc}"})

    def reply(self, status: int, value) -> None:
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, data, "application/json; charset=utf-8")

    def send_bytes(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):    # без шуму від опитування кожні 2 с
        pass


def main() -> None:
    init_db()
    print("API http://127.0.0.1:8000", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
    except KeyboardInterrupt:
        print("STOPPING API...", flush=True)


if __name__ == "__main__":
    main()