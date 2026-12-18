import pytest

from scripts.prw_metrics import _dur, _n


@pytest.mark.parametrize(("distribution", "duration", "count"), [
    (None, "UNKNOWN", "UNKNOWN"),
    ({"n": 0, "p50": None}, "UNKNOWN", 0),
    ({"n": 1, "p50": 0}, "0s", 1),
    ({"n": 1, "p50": 75}, "1m 15s", 1),
])
def test_pr_metrics_distinguish_unknown_duration_from_measured_zero(distribution, duration, count):
    assert _dur(distribution, "p50") == duration
    assert _n(distribution) == count
