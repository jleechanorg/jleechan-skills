"""An unusable event timestamp should not abort neighboring PR metrics."""
import pytest

from scripts import prw_metrics


@pytest.mark.parametrize("at", [42, ["2026-12-18T12:00:00Z"], "  ", "legacy", None])
def test_missing_or_invalid_time_does_not_produce_event(at):
    assert prw_metrics._event({"__typename": "IssueComment", "createdAt": at}) is None


def test_valid_timestamp_stays_available():
    at = "2026-12-18T12:00:00Z"
    event = prw_metrics._event({
        "__typename": "IssueComment", "createdAt": at,
        "author": {"login": "fixture", "__typename": "User"},
    })
    assert (event["type"], event["at"], event["actor"]) == ("comment", at, "fixture")
