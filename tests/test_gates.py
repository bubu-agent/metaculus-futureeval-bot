"""Test gate + anggaran waktu — tanpa API key, tanpa network."""

import unittest
from datetime import datetime, timedelta, timezone

from ensemble.gates import (
    build_time_budget,
    check_min_forecasters,
    check_still_open,
    sort_by_closing_time,
)


def _dt(minutes_from_now: float) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes_from_now)


class FakeQuestion:
    def __init__(self, close_in_minutes: float):
        self.close_time = _dt(close_in_minutes)


class TestTimeBudget(unittest.TestCase):
    def test_full_mode_when_plenty_time(self):
        b = build_time_budget(_dt(150))
        self.assertEqual(b.mode, "full")
        self.assertTrue(b.is_open)
        self.assertFalse(b.should_skip)
        self.assertFalse(b.use_fast_path)

    def test_fast_path_when_time_short(self):
        b = build_time_budget(_dt(30))
        self.assertEqual(b.mode, "fast")
        self.assertTrue(b.use_fast_path)
        self.assertTrue(b.is_open)

    def test_skip_when_almost_closed(self):
        b = build_time_budget(_dt(5))
        self.assertEqual(b.mode, "skip")
        self.assertTrue(b.should_skip)
        self.assertFalse(b.is_open)  # 5 menit <= margin 5 menit

    def test_closed_question(self):
        b = build_time_budget(_dt(-10))
        self.assertEqual(b.mode, "skip")
        self.assertFalse(b.is_open)

    def test_custom_thresholds(self):
        b = build_time_budget(
            _dt(20), fast_path_below_minutes=60, skip_below_minutes=15
        )
        self.assertEqual(b.mode, "fast")

    def test_naive_datetime_treated_as_utc(self):
        close = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=2)
        b = build_time_budget(close)
        self.assertEqual(b.mode, "full")


class TestStillOpenGate(unittest.TestCase):
    def test_open(self):
        self.assertTrue(check_still_open(_dt(120)))

    def test_closed(self):
        self.assertFalse(check_still_open(_dt(-1)))

    def test_inside_safety_margin(self):
        self.assertFalse(check_still_open(_dt(3), safety_margin_minutes=5))

    def test_just_outside_margin(self):
        self.assertTrue(check_still_open(_dt(6), safety_margin_minutes=5))


class TestMinForecasters(unittest.TestCase):
    def test_enough(self):
        self.assertTrue(check_min_forecasters(3, 2))

    def test_not_enough(self):
        self.assertFalse(check_min_forecasters(1, 2))

    def test_minimum_below_one_raises(self):
        with self.assertRaises(ValueError):
            check_min_forecasters(1, 0)


class TestSortByClosingTime(unittest.TestCase):
    def test_tightest_deadline_first(self):
        qs = [FakeQuestion(120), FakeQuestion(30), FakeQuestion(90)]
        ordered = sort_by_closing_time(qs)
        self.assertEqual(
            [q.close_time for q in ordered], sorted(q.close_time for q in qs)
        )


if __name__ == "__main__":
    unittest.main()
