import json

import pytest

from scripts.prw_metrics import load_usage_feeds


STAMP = "2026-12-18T00:00:00Z"
OUTSIDE_UTC_RANGE = "0001-01-01T00:00:00+01:00"


def _session(session_id, first=STAMP, last=STAMP):
    return {"tool": "fixture", "session_id": session_id, "first_at": first,
            "last_at": last, "active_sec": 0, "models": {}}


def _write(path, generated_at, *sessions):
    path.write_text(json.dumps({"schema": "prw-local-usage.v1", "machine": "fixture",
                               "generated_at": generated_at, "sessions": sessions}),
                    encoding="utf-8")


def test_bad_feed_timestamp_does_not_abort_other_feeds(tmp_path):
    bad, good = tmp_path / "a.json", tmp_path / "b.json"
    _write(bad, OUTSIDE_UTC_RANGE, _session("bad"))
    _write(good, STAMP, _session("ok"))
    feeds, problems = load_usage_feeds([tmp_path])
    assert [s["session_id"] for s in feeds[0]["sessions"]] == ["ok"]
    assert problems == ["a.json: unreadable (OverflowError)"]


@pytest.mark.parametrize("field", ["first", "last"])
def test_bad_session_timestamp_is_dropped_without_losing_peers(tmp_path, field):
    path = tmp_path / "data.json"
    _write(path, STAMP, _session("bad", **{field: OUTSIDE_UTC_RANGE}), _session("ok"))
    feeds, problems = load_usage_feeds([path])
    assert [s["session_id"] for s in feeds[0]["sessions"]] == ["ok"]
    assert problems == ["data.json: dropped 1 invalid sessions"]
