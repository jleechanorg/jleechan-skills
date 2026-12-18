import pytest

from scripts.prw_metrics import _stage_number


@pytest.mark.parametrize(
    ("label", "expected"),
    [("stage:²-review", 99), ("stage:Ⅳ-review", 99), ("stage:٢-review", 99),
     ("stage:10-review", 10), ("stage:2", 2), ("stage:ready", 99), ("stage:", 99)],
)
def test_stage_rank_is_ascii_decimal_or_unknown(label, expected):
    assert _stage_number(label) == expected
