import pytest

from scripts.prw_metrics import _event


@pytest.mark.parametrize("value", [None, [], "legacy", False])
def test_metrics_skip_nonobject_timeline_rows(value):
    assert _event(value) is None


def test_well_formed_comment_remains_an_event():
    event = _event({"__typename": "IssueComment", "createdAt": "2026-12-18T00:00:00Z",
                    "author": {"login": "example", "__typename": "User"}})
    assert event["actor"] == "example"
    assert event["at"] == "2026-12-18T00:00:00Z"
