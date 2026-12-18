import pytest

from scripts.prw_metrics import _cell


@pytest.mark.parametrize(("value", "expected"), [
    ("west\r\neast", "west east"),
    ("west\reast", "west east"),
    ("west\neast", "west east"),
    ("west|east", r"west\|east"),
    (42, "42"),
])
def test_metrics_table_cell_flattens_platform_line_endings(value, expected):
    assert _cell(value) == expected
