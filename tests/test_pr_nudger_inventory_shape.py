"""Owner inventory validation using fake cmux results only."""
import pathlib
import runpy
import unittest
from unittest.mock import patch

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "scripts/pr_nudger_discovery.py"
SURFACES = runpy.run_path(str(SOURCE))["terminal_surfaces"]


def inventory(surface, workspace_ref="ws:1"):
    return {"windows": [{"workspaces": [{"ref": workspace_ref, "id": "ws-id",
                                          "panes": [{"surfaces": [surface]}]}]}]}


def discover(tree):
    with patch.dict(SURFACES.__globals__, {"_cmux_json": lambda *args, **kw: tree}):
        return SURFACES(strict=True)


class SurfaceShapeTest(unittest.TestCase):
    def test_incomplete_terminal_coordinates_are_not_admitted(self):
        for row in ({"type": "terminal"}, {"type": "terminal", "ref": ""}):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "surface reference"):
                discover(inventory(row))

    def test_malformed_nested_node_is_not_an_inventory(self):
        with self.assertRaisesRegex(ValueError, "panes inventory"):
            discover({"windows": [{"workspaces": [None]}]})

    def test_nontext_tty_is_reported_as_bad_inventory(self):
        with self.assertRaisesRegex(ValueError, "tty"):
            discover(inventory({"type": "terminal", "ref": "sf:1", "tty": 42}))

    def test_existing_terminal_shape_and_nonterminal_entries(self):
        tree = inventory({"type": "terminal", "ref": "sf:1", "id": "sf-id", "tty": "/dev/pts/2"})
        tree["windows"][0]["workspaces"][0]["panes"][0]["surfaces"].append({"type": "browser"})
        self.assertEqual(discover(tree), [("ws:1", "sf:1", "ws-id", "sf-id", "pts/2")])


if __name__ == "__main__":
    unittest.main()
