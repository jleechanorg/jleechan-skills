from datetime import timedelta

import pytest

from scripts.prw_metrics import _window_of, parse_iso_utc


@pytest.mark.parametrize(("days_before", "micros", "expected"), [
    (14, -1, None), (14, 0, "w1"), (7, -1, "w1"), (7, 0, "w2"),
    (0, -1, "w2"), (0, 0, None), (0, 1, None),
])
def test_pr_metrics_windows_are_half_open_and_disjoint(days_before, micros, expected):
    cutoff = parse_iso_utc("2026-12-18T16:00:00Z")
    observed = cutoff - timedelta(days=days_before) + timedelta(microseconds=micros)
    assert _window_of(observed, cutoff) == expected
