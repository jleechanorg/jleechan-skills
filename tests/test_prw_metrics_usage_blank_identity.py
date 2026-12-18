import json

import pytest

from scripts.prw_metrics import load_usage_feeds


@pytest.mark.parametrize(("field", "value"), [
    ("session_id", ""), ("session_id", "  "), ("tool", ""), ("tool", "\t"),
])
def test_usage_report_drops_blank_session_identity_without_losing_valid_row(tmp_path, field, value):
    stamp = "2026-12-18T00:00:00Z"
    good = {"tool": "fixture", "session_id": "real-session", "first_at": stamp,
            "last_at": stamp, "active_sec": 0, "models": {}}
    bad = {**good, field: value}
    file = tmp_path / "usage.json"
    file.write_text(json.dumps({"schema": "prw-local-usage.v1", "machine": "fixture",
                                "generated_at": stamp, "sessions": [bad, good]}))
    feeds, problems = load_usage_feeds([file])
    assert feeds[0]["sessions"] == [good]
    assert problems == ["usage.json: dropped 1 invalid sessions"]
