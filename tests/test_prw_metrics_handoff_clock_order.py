import pytest

from scripts.prw_metrics import _measure_attempts, parse_iso_utc


@pytest.mark.parametrize(("closed", "expected"), [
    ("2026-12-18T09:59:59Z", []),
    ("2026-12-18T10:00:00Z", [("requested", "measured", 0)]),
    ("2026-12-18T10:00:01Z", [("requested", "measured", 1)]),
    (None, [("requested", "open", None)]),
])
def test_impossible_review_clock_is_not_used_in_handoff_latency(closed, expected):
    record = {"attempts": [{"kind": "requested", "opened_at": "2026-12-18T10:00:00Z",
                            "closed_at": closed, "closed_reason": "review"}]}
    assert list(_measure_attempts(record, parse_iso_utc("2026-12-18T12:00:00Z"))) == expected
