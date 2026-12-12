import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from policy import AlarmState, advance, on_invalid  # noqa: E402


def run(values, state=None, start_seq=0):
    """Подає значення підряд (seq зростає на 1). Повертає (список дій, кінцевий стан)."""
    state = state or AlarmState()
    actions = []
    for offset, value in enumerate(values):
        state, action = advance(state, start_seq + offset, value)
        actions.append(action)
    return actions, state


class PolicyTests(unittest.TestCase):
    def test_t1_alarm_on_after_third_exceedance(self):
        actions, state = run([60.0, 71.0, 72.0, 73.0])
        self.assertEqual(actions, [None, None, None, "alarm_on"])
        self.assertTrue(state.on)

    def test_t2_boundary_70_does_not_trigger(self):
        actions, state = run([70.0, 70.0, 70.0, 70.0])
        self.assertEqual(actions, [None] * 4)
        self.assertFalse(state.on)

    def test_t3_alarm_off_only_after_two_values_below_65(self):
        _, state = run([71.0, 72.0, 73.0])
        self.assertTrue(state.on)
        actions, state = run([66.0, 64.0, 64.0], state, start_seq=3)
        self.assertEqual(actions, [None, None, "alarm_off"])
        self.assertFalse(state.on)

    def test_boundary_65_does_not_cancel(self):
        _, state = run([71.0, 72.0, 73.0])
        actions, state = run([65.0, 65.0, 65.0], state, start_seq=3)
        self.assertEqual(actions, [None] * 3)
        self.assertTrue(state.on)

    def test_hysteresis_between_thresholds_keeps_state(self):
        _, state = run([71.0, 72.0, 73.0])
        actions, state = run([68.0, 67.0, 66.0], state, start_seq=3)
        self.assertEqual(actions, [None] * 3)
        self.assertTrue(state.on)

    def test_non_consecutive_exceedances_do_not_trigger(self):
        actions, _ = run([71.0, 72.0, 69.0, 73.0, 74.0])
        self.assertEqual(actions, [None] * 5)

    def test_sensor_error_breaks_the_streak(self):
        state = AlarmState()
        state, a1 = advance(state, 0, 71.0)
        state, a2 = advance(state, 1, 72.0)
        state = on_invalid(state, 2)                   # E,2,<код>
        state, a3 = advance(state, 3, 73.0)
        self.assertEqual([a1, a2, a3], [None, None, None])
        self.assertFalse(state.on)

    def test_error_does_not_change_alarm_state(self):
        _, state = run([71.0, 72.0, 73.0])
        state = on_invalid(state, 3)
        self.assertTrue(state.on)

    def test_gap_in_seq_breaks_the_streak(self):
        state = AlarmState()
        state, _ = advance(state, 0, 71.0)
        state, _ = advance(state, 1, 72.0)
        state, action = advance(state, 3, 73.0)        # seq 2 загублено
        self.assertIsNone(action)
        self.assertFalse(state.on)

    def test_board_restart_breaks_the_streak(self):
        state = AlarmState()
        state, _ = advance(state, 10, 71.0)
        state, _ = advance(state, 11, 72.0)
        state, action = advance(state, 0, 73.0)        # плата перезапустилась, seq з 0
        self.assertIsNone(action)


if __name__ == "__main__":
    unittest.main()