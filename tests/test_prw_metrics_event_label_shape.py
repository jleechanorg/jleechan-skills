"""Test GraphQL label event normalization without network access."""
import pytest

from scripts import prw_metrics


@pytest.mark.parametrize("label", [["legacy"], {"name": ["old"]}, {"name": True}, None])
def test_missing_or_nontext_label_is_unattributed(label):
    row = {"__typename": "LabeledEvent", "createdAt": "2026-12-18T12:00:00Z", "label": label}
    event = prw_metrics._event(row)
    assert event["type"] == "labeled"
    assert event["label"] is None


def test_valid_label_and_unlabel_events_keep_the_name():
    event = prw_metrics._event({
        "__typename": "UnlabeledEvent", "createdAt": "2026-12-18T12:00:00Z",
        "label": {"name": "stage:2-evidence"},
    })
    assert event["type"] == "unlabeled"
    assert event["label"] == "stage:2-evidence"
