"""Regression cases for opt-in bleed imposition and PowerClip preservation."""
from types import SimpleNamespace
import unittest
from pydantic import ValidationError

from corelx.model import Fault
from corelx.impose_options import ExtendedImposeGrid
from corelx.sheet import artwork_within_allowance, grid_plan, page_art, verify_artwork

DOC = {"doc_id": "a" * 32, "revision": 0}
GRID = {**DOC, "rows": 1, "columns": 2, "width_mm": 84,
        "height_mm": 60, "margin_x_mm": 5, "margin_y_mm": 5,
        "gap_x_mm": 4, "slots": [{"page": 1, "rotation_deg": 90}, {"page": 1}]}


class BleedGridTests(unittest.TestCase):
    def test_expanded_cells_reserve_clear_gap_and_keep_trim_center(self):
        plan = grid_plan(ExtendedImposeGrid.model_validate({**GRID, "bleed_mm": 2}),
                         {1: (30, 20)})
        self.assertEqual(plan[0][0][2], (12.5, 15, 20, 30))
        self.assertEqual(plan[0][1][2], (46.5, 20, 30, 20))
        self.assertGreaterEqual((46.5 - 2) - (12.5 + 20 + 2), 4)

    def test_trim_fits_but_bleed_envelope_does_not(self):
        with self.assertRaisesRegex(Fault, "100%"):
            grid_plan(ExtendedImposeGrid.model_validate({**GRID, "bleed_mm": 3}),
                      {1: (32, 20)})

    def test_default_preserves_trim_only_and_powerclip_rejection(self):
        args = ExtendedImposeGrid.model_validate(GRID)
        self.assertEqual(args.bleed_mm, 0)
        self.assertFalse(args.allow_powerclips)

    def test_reject_invalid_bleed(self):
        for value in (-1, 25.1, "3", float("nan")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                ExtendedImposeGrid.model_validate({**GRID, "bleed_mm": value})

    def test_only_artwork_inside_explicit_allowance(self):
        self.assertTrue(artwork_within_allowance((-2, -3, 104, 56), (100, 50), 3))
        self.assertFalse(artwork_within_allowance((-3.1, 0, 100, 50), (100, 50), 3))
        self.assertFalse(artwork_within_allowance((0, 0, 104, 50), (100, 50), 3))
        self.assertFalse(artwork_within_allowance((-0.1, 0, 100, 50), (100, 50), 0))
        self.assertFalse(artwork_within_allowance((0, 0, -1, 50), (100, 50), 0))
        self.assertFalse(artwork_within_allowance((float('nan'), 0, 1, 1), (100, 50), 0))


class ClipTransformTests(unittest.TestCase):
    def setUp(self):
        self.before = ((1, "frame", None, "page", True, (5, 4, 20, 10)),
                       (2, "artwork", 0, "clip", None, (2, 5, 15, 8)))
        self.cell = (20, 10, 30, 40)
        # 90-degree CCW rotation: x'=old y, y'=40-old x-w
        self.after = ((1, "frame", None, "page", True, (24, 25, 10, 20)),
                      (2, "artwork", 0, "clip", None, (25, 33, 8, 15)))

    def test_preserve_clipped_overhang_and_nesting_after_rotation(self):
        verify_artwork(self.before, self.after, (40, 30), 90, self.cell)

    def test_refuses_missing_or_mutated_clipped_child(self):
        for altered in (self.after[:1],
                        (self.after[0], (*self.after[1][:-1], (25, 34, 8, 15))),
                        (self.after[0], (2, "artwork", None, "page", None, self.after[1][-1])),
                        ((1, "frame", None, "page", False, self.after[0][-1]), self.after[1])):
            with self.subTest(altered=altered), self.assertRaises(Fault):
                verify_artwork(self.before, altered, (40, 30), 90, self.cell)

    def test_page_art_adds_top_level_shapes_back_to_front_across_layers(self):
        class Coll:
            def __init__(self, *items):
                self._items = items
                self.Count = len(items)
            def Item(self, i):
                return self._items[i - 1]
        def shp(sid, name):
            return SimpleNamespace(StaticID=sid, Type=1, Name=name, PowerClip=None, Locked=False,
                                   Effects=SimpleNamespace(Count=0), Shapes=Coll())
        top_fg = shp(1, "TopLayerFront")
        top_bg = shp(2, "TopLayerBack")
        bot_fg = shp(3, "BottomLayerFront")
        bot_bg = shp(4, "BottomLayerBack")
        layers = Coll(
            SimpleNamespace(Master=False, IsSpecialLayer=False, Visible=True, Printable=True, Shapes=Coll(top_fg, top_bg)),
            SimpleNamespace(Master=False, IsSpecialLayer=False, Visible=True, Printable=True, Shapes=Coll(bot_fg, bot_bg)),
        )
        added = []
        app = SimpleNamespace(CreateShapeRange=lambda: SimpleNamespace(Add=added.append))
        page = SimpleNamespace(Index=1, Background=0, PrintExportBackground=False, Layers=layers)
        _, total = page_art(app, page)
        self.assertEqual(total, 4)
        self.assertEqual([s.Name for s in added],
                         ["BottomLayerBack", "BottomLayerFront", "TopLayerBack", "TopLayerFront"])


if __name__ == "__main__":
    unittest.main()
