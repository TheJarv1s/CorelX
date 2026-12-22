"""Contract regressions for the published v0.2 batch API on the new atomic engine."""
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from corelx import batch
from corelx.model import Fault, MODELS, READ, validate
from corelx.service import Service


TARGET = {"doc_id": "a" * 32, "revision": 0}
RECT = {"kind": "rect", "x_mm": 1, "y_mm": 1, "width_mm": 5, "height_mm": 4}


class BatchShapesTests(unittest.TestCase):
    def test_registered_and_read_only_guarded(self):
        self.assertIn("create_shapes_batch", MODELS)
        self.assertNotIn("create_shapes_batch", READ)
        with self.assertRaisesRegex(Fault, "allow-test-write"):
            validate("create_shapes_batch", {}, write=False)

    def test_validation_rules(self):
        for shape in ([], [{"kind": "star", "x_mm": 1, "y_mm": 1}],
                      [{**RECT, "outline": {"color": {"r": 0, "g": 0, "b": 0}}}]):
            with self.subTest(shape=shape), self.assertRaises(Fault):
                validate("create_shapes_batch", {**TARGET, "shapes": shape}, True)

    def test_legacy_mixed_shapes_styles_and_fields(self):
        a = validate("create_shapes_batch", {**TARGET, "label": "Ural batch", "return_ids": True, "shapes": [
            {**RECT, "radius_mm": 2, "name": "box1", "apply_fill": True, "fill": None,
             "outline": {"color": {"r": 0, "g": 0, "b": 0}, "width_mm": .1}},
            {"kind": "ellipse", "x_mm": 10, "y_mm": 1, "width_mm": 4, "height_mm": 3,
             "fill": {"r": 255, "g": 0, "b": 0}, "outline": {"color": None}},
            {"kind": "path", "start": {"x_mm": 10, "y_mm": 10}, "closed": True,
             "segments": [{"end": {"x_mm": 15, "y_mm": 10}},
                          {"end": {"x_mm": 15, "y_mm": 15}, "control1": {"x_mm": 12, "y_mm": 11},
                           "control2": {"x_mm": 15, "y_mm": 13}}],
             "apply_fill": True, "outline": {"color": {"c": 0, "m": 100, "y": 100, "k": 0}, "width_mm": .08}}
        ]}, True)
        rect, ellipse, path = a.shapes
        self.assertEqual((a.label, rect.name, rect.radius_mm), ("Ural batch", "box1", 2))
        self.assertIsNone(rect.fill)
        self.assertEqual(rect.outline.color.model_dump(), {"r": 0, "g": 0, "b": 0})
        self.assertEqual(ellipse.fill.color.model_dump(), {"r": 255, "g": 0, "b": 0})
        self.assertIsNone(ellipse.outline)
        self.assertTrue(path.closed)
        self.assertIsNone(path.fill)
        self.assertEqual(path.outline.color.model_dump(), {"c": 0, "m": 100, "y": 100, "k": 0})

    def test_preflight_rejects_out_of_bounds_and_excess_objects(self):
        bad = validate("create_shapes_batch", {**TARGET, "shapes": [{**RECT, "x_mm": 49}]}, True)
        with self.assertRaises(Fault) as ctx:
            batch.preflight(bad.shapes, 50, 50, 0)
        self.assertEqual(ctx.exception.code, "BOUNDS")
        good = validate("create_shapes_batch", {**TARGET, "shapes": [RECT], "return_ids": False}, True)
        with self.assertRaises(Fault) as ctx:
            batch.preflight(good.shapes, 50, 50, 5000)
        self.assertEqual(ctx.exception.code, "LIMIT")
        batch.preflight(good.shapes, 50, 50, 0)

    def test_unknown_partial_failure_blocks_document(self):
        app = Mock()
        app.Optimization = False
        doc = Mock()
        app.ActiveDocument = doc
        page = doc.ActivePage
        page.Shapes.Count = 1
        page.SizeWidth = page.SizeHeight = 20
        draw = Mock(app=app)
        draw.snapshot.return_value = ("changed",)
        service = SimpleNamespace(draw=draw, assets=Mock(), finish=Mock())
        record = SimpleNamespace(doc=doc, blocked=False, state=("baseline",), files=SimpleNamespace(root="test-output"))
        a = validate("create_shapes_batch", {**TARGET, "shapes": [RECT]}, True)
        def fail(*_):
            page.Shapes.Count = 2
            raise RuntimeError("style failure")
        with patch("corelx.batch.import_shapes", side_effect=fail):
            with self.assertRaises(Fault) as ctx:
                batch.create(service, record, a)
        self.assertEqual(ctx.exception.code, "BATCH_UNKNOWN")
        self.assertTrue(record.blocked)
        self.assertFalse(app.Optimization)
        service.finish.assert_not_called()

    def test_service_increments_revision_once_for_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            draw = Mock()
            doc = draw.create.return_value
            doc.ActivePage.Shapes.Count = 0
            doc.ActivePage.SizeWidth = doc.ActivePage.SizeHeight = 20
            doc.ActiveLayer.Name = "Layer 1"
            service = Service(write=True, factory=lambda _: draw, root=tmp)
            handle = service.execute("create_document", {"width_mm": 20, "height_mm": 20})
            payload = {"doc_id": handle["doc_id"], "revision": 0, "shapes": [RECT], "return_ids": False}
            with patch("corelx.batch.import_shapes", return_value={"created_count": 1, "error_count": 0, "errors": []}) as imported:
                result = service.execute("create_shapes_batch", payload)
            self.assertEqual(result["created_count"], 1)
            self.assertEqual(result["revision"], 1)
            self.assertNotIn("shape_ids", result)
            imported.assert_called_once()
            doc.BeginCommandGroup.assert_called_once()
            doc.EndCommandGroup.assert_called_once()


if __name__ == "__main__":
    unittest.main()
