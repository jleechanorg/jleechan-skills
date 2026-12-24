import pytest

from scripts.prw_metrics import _usage_metrics, parse_iso_utc


@pytest.mark.parametrize(("eligible", "expected"), [(True, {"demo/app#1"}), (False, set())])
def test_usage_snapshot_cannot_attribute_work_to_prs_at_or_after_cutoff(eligible, expected):
    cutoff = "2026-12-18T12:00:00Z"
    source = {"branch": "feature", "repo": "demo/app"}
    prs = [
        dict(source, number=1, created_at="2026-12-18T11:00:00Z"),
        dict(source, number=2, created_at=cutoff),
        dict(source, number=3, created_at="2026-12-18T13:00:00Z"),
    ]
    feed = {"machine": "fixture", "generated_at": cutoff, "sessions": [
        dict(source, tool="fixture", models={}, active_sec=5,
             first_at="2026-12-18T10:00:00Z", last_at="2026-12-18T11:30:00Z"),
    ]}
    result = _usage_metrics([feed], [], prs if eligible else prs[1:], parse_iso_utc(cutoff))
    assert set(result["per_pr"]) == expected
    assert result["unattributed"]["sessions"] == (0 if eligible else 1)
