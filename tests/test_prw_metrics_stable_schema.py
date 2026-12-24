"""Report comparison must not swallow changes to other JSON documents."""
import json

from scripts import prw_metrics


def test_generic_json_timestamp_change_is_visible():
    old = json.dumps({"schema": "generic.v1", "generated_at": "old", "window": "old"})
    new = json.dumps({"schema": "generic.v1", "generated_at": "new", "window": "new"})
    assert prw_metrics._stable(old) != prw_metrics._stable(new)


def test_untagged_json_timestamp_change_is_visible():
    old = json.dumps({"generated_at": "old", "window": 1})
    new = json.dumps({"generated_at": "new", "window": 2})
    assert prw_metrics._stable(old) != prw_metrics._stable(new)


def test_usage_feed_rolling_window_is_still_ignored():
    old = {"schema": "prw-local-usage.v1", "generated_at": "old", "window": 1, "sessions": []}
    new = dict(old, generated_at="new", window=2)
    assert prw_metrics._stable(json.dumps(old)) == prw_metrics._stable(json.dumps(new))


def test_markdown_still_ignores_data_cutoff():
    old = "**Data cutoff (UTC)** old\n| Report |"
    new = "**Data cutoff (UTC)** new\n| Report |"
    assert prw_metrics._stable(old) == prw_metrics._stable(new)
