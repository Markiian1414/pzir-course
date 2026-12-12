import sqlite3
from contract import validate_telemetry_event, validate_error_event

DB_PATH = "telemetry.db"


def init_db(path: str = DB_PATH) -> None:
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS telemetry (
            event_id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            observed_at TEXT NOT NULL,
            metric TEXT NOT NULL,
            value REAL NOT NULL,
            unit TEXT NOT NULL,
            source TEXT NOT NULL
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS idx_telemetry_device_seq
                      ON telemetry (device_id, seq DESC)""")

        db.execute("""CREATE TABLE IF NOT EXISTS errors (
            event_id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            observed_at TEXT NOT NULL,
            error_code INTEGER NOT NULL,
            source TEXT NOT NULL
        )""")

        db.execute("""CREATE TABLE IF NOT EXISTS commands (
            command_id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL,
            state INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            retries INTEGER NOT NULL DEFAULT 0
        )""")

        db.execute("""CREATE TABLE IF NOT EXISTS rule_state (
            device_id TEXT PRIMARY KEY,
            alarm_on INTEGER NOT NULL,
            hot INTEGER NOT NULL,
            cool INTEGER NOT NULL,
            last_seq INTEGER,
            updated_at TEXT NOT NULL
        )""")


def save_telemetry(event: dict, path: str = DB_PATH) -> bool:
    validate_telemetry_event(event)
    with sqlite3.connect(path) as db:
        cur = db.execute(
            """INSERT OR IGNORE INTO telemetry
               (event_id, device_id, seq, observed_at, metric, value, unit, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event["event_id"], event["device_id"], event["seq"],
                event["observed_at"], event["metric"], event["value"],
                event["unit"], event["source"],
            ),
        )
        return cur.rowcount == 1


def save_error(event: dict, path: str = DB_PATH) -> bool:
    validate_error_event(event)
    with sqlite3.connect(path) as db:
        cur = db.execute(
            """INSERT OR IGNORE INTO errors
               (event_id, device_id, seq, observed_at, error_code, source)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                event["event_id"], event["device_id"], event["seq"],
                event["observed_at"], event["value"], event["source"],
            ),
        )
        return cur.rowcount == 1


def create_command(device_id: str, state: int, now_iso: str, path: str = DB_PATH) -> int:
    with sqlite3.connect(path) as db:
        cur = db.execute(
            """INSERT INTO commands (device_id, state, status, created_at, updated_at, retries)
               VALUES (?, ?, 'pending', ?, ?, 0)""",
            (device_id, state, now_iso, now_iso),
        )
        return cur.lastrowid


def get_pending_command(device_id: str, path: str = DB_PATH):
    with sqlite3.connect(path) as db:
        return db.execute(
            """SELECT command_id, state, updated_at, retries
               FROM commands
               WHERE device_id = ? AND status = 'pending'
               ORDER BY command_id DESC LIMIT 1""",
            (device_id,),
        ).fetchone()


def mark_command_retry(command_id: int, now_iso: str, path: str = DB_PATH) -> None:
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE commands SET retries = retries + 1, updated_at = ? WHERE command_id = ?",
            (now_iso, command_id),
        )


def mark_command_status(command_id: int, status: str, now_iso: str, path: str = DB_PATH) -> None:
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE commands SET status = ?, updated_at = ? WHERE command_id = ? AND status = 'pending'",
            (status, now_iso, command_id),
        )


def supersede_pending(device_id: str, now_iso: str, path: str = DB_PATH) -> None:
    """Нова команда замінює ще не підтверджену: стара більше не повторюється."""
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE commands SET status = 'superseded', updated_at = ? "
            "WHERE device_id = ? AND status = 'pending'",
            (now_iso, device_id),
        )


def load_rule_state(device_id: str, path: str = DB_PATH):
    """Повертає (alarm_on, hot, cool, last_seq) або None, якщо стану ще немає."""
    with sqlite3.connect(path) as db:
        return db.execute(
            "SELECT alarm_on, hot, cool, last_seq FROM rule_state WHERE device_id = ?",
            (device_id,),
        ).fetchone()


def save_rule_state(device_id: str, alarm_on: int, hot: int, cool: int,
                    last_seq, now_iso: str, path: str = DB_PATH) -> None:
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO rule_state (device_id, alarm_on, hot, cool, last_seq, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(device_id) DO UPDATE SET
                   alarm_on = excluded.alarm_on,
                   hot = excluded.hot,
                   cool = excluded.cool,
                   last_seq = excluded.last_seq,
                   updated_at = excluded.updated_at""",
            (device_id, alarm_on, hot, cool, last_seq, now_iso),
        )