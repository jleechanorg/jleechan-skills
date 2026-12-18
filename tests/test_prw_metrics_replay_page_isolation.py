import json

import pytest

from scripts.prw_metrics import replay_runner


def _write(directory, filename, body):
    (directory / filename).write_text(json.dumps(body), encoding="utf-8")


def test_local_replay_ignores_unrelated_json_and_uses_filename_order(tmp_path):
    _write(tmp_path, "90-last.json", {"data": {"search": {"marker": "last"}}})
    _write(tmp_path, "10-first.json", {"data": {"search": {"marker": "first"}}})
    _write(tmp_path, "20-other.json", {"data": {"node": {"marker": "ignore"}}})
    replay = replay_runner(tmp_path)
    assert replay([])["data"]["search"]["marker"] == "first"
    assert replay([])["data"]["search"]["marker"] == "last"
    with pytest.raises(RuntimeError, match="replay directory has no more pages"):
        replay([])


def test_offline_timeline_continuation_does_not_consume_a_search_page(tmp_path):
    _write(tmp_path, "10-search.json", {"data": {"search": {"marker": "retained"}}})
    replay = replay_runner(tmp_path)
    assert replay(["-f", "id=fixture"]) == {"data": {"node": None}}
    assert replay([])["data"]["search"]["marker"] == "retained"
