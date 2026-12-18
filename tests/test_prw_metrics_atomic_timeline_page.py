import pytest

from scripts.prw_metrics import _complete_timeline


@pytest.mark.parametrize("invalid", [
    {"nodes": [{"marker": "bad"}]},
    {"nodes": "bad", "pageInfo": {"hasNextPage": False}},
    {"nodes": [{"marker": "bad"}], "pageInfo": {}},
])
def test_bad_continuation_does_not_mutate_timeline(invalid):
    original = {"hasNextPage": True, "endCursor": "first"}
    node = {"id": "fixture", "timelineItems": {"nodes": [{"marker": "first"}], "pageInfo": original}}
    _complete_timeline(node, lambda _args: {"data": {"node": {"timelineItems": invalid}}})
    assert node["timelineItems"] == {"nodes": [{"marker": "first"}], "pageInfo": original}


def test_good_terminal_continuation_appends_once():
    node = {"id": "fixture", "timelineItems": {
        "nodes": [{"marker": "first"}], "pageInfo": {"hasNextPage": True, "endCursor": "first"},
    }}
    last = {"nodes": [{"marker": "last"}], "pageInfo": {"hasNextPage": False, "endCursor": None}}
    _complete_timeline(node, lambda _args: {"data": {"node": {"timelineItems": last}}})
    assert node["timelineItems"] == {
        "nodes": [{"marker": "first"}, {"marker": "last"}], "pageInfo": last["pageInfo"],
    }
