from scripts.prw_metrics import _stage_intervals, parse_iso_utc


def test_closed_pr_stage_dwell_cannot_include_later_label_edits():
    record = {"closed_at": "2026-12-18T11:00:00Z", "events": [
        {"type": "labeled", "label": "stage:2-review", "at": "2026-12-18T10:00:00Z"},
        {"type": "unlabeled", "label": "stage:2-review", "at": "2026-12-18T12:00:00Z"},
        {"type": "labeled", "label": "stage:3-late", "at": "2026-12-18T12:10:00Z"},
    ]}
    dwell, _ = _stage_intervals(record, parse_iso_utc("2026-12-18T13:00:00Z"))
    assert dwell == {"stage:2-review": 3600}


def test_open_pr_still_accumulates_dwell_until_snapshot_cutoff():
    record = {"closed_at": None, "events": [
        {"type": "labeled", "label": "stage:2-review", "at": "2026-12-18T10:00:00Z"},
    ]}
    dwell, applied = _stage_intervals(record, parse_iso_utc("2026-12-18T13:00:00Z"))
    assert dwell == {"stage:2-review": 10800}
    assert applied == {"stage:2-review"}
