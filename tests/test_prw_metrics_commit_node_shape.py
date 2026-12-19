"""Test exact commit event normalization against disposable fixtures."""
import pytest

from scripts import prw_metrics

TIME = "2026-12-18T12:00:00Z"


@pytest.mark.parametrize("author", [None, ["legacy"], "old"])
def test_malformed_author_does_not_discard_valid_commit(author):
    row = {"__typename": "PullRequestCommit", "commit": {"committedDate": TIME, "author": author}}
    event = prw_metrics._event(row)
    assert (event["type"], event["at"], event["actor"]) == ("commit", TIME, None)


def test_nonobject_commit_is_not_an_event():
    assert prw_metrics._event({"__typename": "PullRequestCommit", "commit": ["legacy"]}) is None


def test_valid_commit_author_is_still_attributed():
    row = {"__typename": "PullRequestCommit", "commit": {
        "committedDate": TIME, "author": {"user": {"login": "fixture", "__typename": "User"}}
    }}
    event = prw_metrics._event(row)
    assert (event["actor"], event["actor_type"]) == ("fixture", "User")
