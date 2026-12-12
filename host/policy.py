"""Правило варіанта 15 «Тепловий режим ПК».

Чиста логіка без MQTT і БД, тому її легко тестувати.
Основа: приклад advance() з розділу 6.2 методички, доповнений
перевіркою безперервності seq та обривом серії при помилках.

  * сповіщення вмикається, коли температура > HIGH у HIGH_COUNT послідовних
    валідних зразках (рівно 70.0 не вмикає);
  * сповіщення знімається, коли температура < LOW у LOW_COUNT послідовних
    валідних зразках (рівно 65.0 не скасовує);
  * помилка датчика, невалідна подія або пропуск у seq обривають серію,
    але саме сповіщення (on) не змінюють.
"""
from dataclasses import dataclass
from typing import Optional

HIGH = 70.0
LOW = 65.0
HIGH_COUNT = 3
LOW_COUNT = 2


@dataclass(frozen=True)
class AlarmState:
    on: bool = False                 # чи активне сповіщення
    hot: int = 0                     # скільки поспіль зразків > HIGH
    cool: int = 0                    # скільки поспіль зразків < LOW (коли on)
    last_seq: Optional[int] = None   # seq останньої обробленої події


def _is_next(state: AlarmState, seq: int) -> bool:
    return state.last_seq is not None and seq == state.last_seq + 1


def advance(state: AlarmState, seq: int, value: float):
    """Обробляє валідний зразок. Повертає (новий_стан, дія), дія: "alarm_on" / "alarm_off" / None."""
    contiguous = _is_next(state, seq)
    hot_before = state.hot if contiguous else 0
    cool_before = state.cool if contiguous else 0

    if state.on:
        cool = cool_before + 1 if value < LOW else 0
        if cool >= LOW_COUNT:
            return AlarmState(False, 0, 0, seq), "alarm_off"
        return AlarmState(True, 0, cool, seq), None

    hot = hot_before + 1 if value > HIGH else 0
    if hot >= HIGH_COUNT:
        return AlarmState(True, 0, 0, seq), "alarm_on"
    return AlarmState(False, hot, 0, seq), None


def on_invalid(state: AlarmState, seq: Optional[int] = None) -> AlarmState:
    """Помилка датчика або невалідна подія: серії обриваються, on лишається як є."""
    return AlarmState(state.on, 0, 0, state.last_seq if seq is None else seq)