"""Відтворення сценарію з CSV: джерело даних без датчика.

Формат файлу (заголовок обов'язковий): offset_s,value,quality
  offset_s - секунди від початку відтворення (не спадає);
  value    - температура в °C (ok), код помилки (error), будь-що (bad), порожньо (dup, gap);
  quality  - ok    нормальна подія;
             error помилка датчика (value = код);
             dup   повторна відправка попередньої події з тим самим event_id;
             gap   загублений пакет (seq збільшується, повідомлення немає);
             bad   некоректне значення (в payload потрапляє текст).
Усі події мають source = "simulated".
"""
import csv
import threading
import time
from dataclasses import dataclass

from contract import (
    DEVICE_ID, TOPIC_TELEMETRY, TOPIC_ERROR,
    make_telemetry_event, make_error_event, to_json
)

QUALITIES = {"ok", "error", "dup", "gap", "bad"}
SOURCE = "simulated"


@dataclass(frozen=True)
class Row:
    offset_s: float
    value: str
    quality: str


def load_scenario(path: str) -> list:
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or [n.strip() for n in reader.fieldnames] != ["offset_s", "value", "quality"]:
            raise ValueError(f"{path}: header must be offset_s,value,quality")
        previous = 0.0
        for number, raw in enumerate(reader, start=2):
            where = f"{path}:{number}"
            try:
                offset = float(raw["offset_s"])
            except (TypeError, ValueError):
                raise ValueError(f"{where}: offset_s is not a number") from None
            if offset < previous:
                raise ValueError(f"{where}: offset_s must not decrease")
            quality = (raw["quality"] or "").strip()
            if quality not in QUALITIES:
                raise ValueError(f"{where}: unknown quality {quality!r}")
            value = (raw["value"] or "").strip()
            if quality == "ok":
                try:
                    float(value)
                except ValueError:
                    raise ValueError(f"{where}: value must be a number for quality=ok") from None
            if quality == "error" and not value.lstrip("-").isdigit():
                raise ValueError(f"{where}: value must be an integer code for quality=error")
            rows.append(Row(offset, value, quality))
            previous = offset
    if not rows:
        raise ValueError(f"{path}: scenario is empty")
    return rows


class ScenarioPlayer:
    """Перетворює рядки сценарію на повідомлення MQTT (час і event_id створюються в момент відправки)."""

    def __init__(self, device_id: str = DEVICE_ID):
        self.device_id = device_id
        self.seq = 0
        self.last_telemetry = None

    def messages_for(self, row: Row) -> list:
        """Повертає список (topic, payload_json)."""
        if row.quality == "ok":
            event = make_telemetry_event(self.device_id, self.seq,
                                         int(round(float(row.value) * 100)), SOURCE)
            self.seq += 1
            self.last_telemetry = event
            return [(TOPIC_TELEMETRY, to_json(event))]
        if row.quality == "error":
            event = make_error_event(self.device_id, self.seq, int(row.value), SOURCE)
            self.seq += 1
            return [(TOPIC_ERROR, to_json(event))]
        if row.quality == "dup":
            if self.last_telemetry is None:
                return []
            return [(TOPIC_TELEMETRY, to_json(self.last_telemetry))]
        if row.quality == "gap":
            self.seq += 1
            return []
        # bad: структурно правильна подія, але значення не число
        event = make_telemetry_event(self.device_id, self.seq, 0, SOURCE)
        event["value"] = row.value or "n/a"
        self.seq += 1
        return [(TOPIC_TELEMETRY, to_json(event))]


def replay(rows: list, publish, speed: float = 1.0, stop: threading.Event = None) -> None:
    """Відтворює сценарій за графіком (speed > 1 прискорює). publish(topic, payload_str)."""
    stop = stop or threading.Event()
    player = ScenarioPlayer()
    started = time.monotonic()
    print(f"REPLAY START: {len(rows)} rows, speed x{speed:g}", flush=True)
    for index, row in enumerate(rows, start=1):
        wait = started + row.offset_s / speed - time.monotonic()
        if wait > 0 and stop.wait(wait):
            print("REPLAY STOPPED", flush=True)
            return
        for topic, payload in player.messages_for(row):
            publish(topic, payload)
        print(f"REPLAY {index}/{len(rows)}: t={row.offset_s:g}s {row.quality} {row.value}", flush=True)
    print("REPLAY FINISHED", flush=True)