import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from corelx.batch_shapes import create_shapes_batch
from corelx.model import Fault, MODELS, READ, validate
from corelx.service import Service


class FakeColor:
    def __init__(self, spec):
        self.spec = spec


class FakeOutline:
    def __init__(self):
        self.Width = None
        self.no_outline = False
        self.copied_color = None
        self.Color = self

    def CopyAssign(self, c):
        self.copied_color = c

    def SetNoOutline(self):
        self.no_outline = True


class FakeFill:
    def __init__(self):
        self.applied = None

    def ApplyNoFill(self):
        self.applied = "none"

    def ApplyUniformFill(self, c):
        self.applied = c


class FakeShape:
    def __init__(self, sid, kind, args):
        self.StaticID = sid
        self.kind = kind
        self.args = args
        self.Name = ""
        self.Fill = FakeFill()
        self.Outline = FakeOutline()


class FakeSubPath:
    def __init__(self, sx, sy):
        self.start = (sx, sy)
        self.segments = []
        self.Closed = False

    def AppendLineSegment(self, ex, ey):
        self.segments.append(("line", ex, ey))

    def AppendCurveSegment2(self, ex, ey, c1x, c1y, c2x, c2y):
        self.segments.append(("cubic", ex, ey, c1x, c1y, c2x, c2y))


class FakeCurve:
    def __init__(self):
        self.subpaths = []

    def CreateSubPath(self, sx, sy):
        sp = FakeSubPath(sx, sy)
        self.subpaths.append(sp)
        return sp


class FakeLayer:
    def __init__(self, name="Layer 1"):
        self.Name = name
        self.Master = False
        self.IsSpecialLayer = False
        self.Editable = True
        self.Visible = True
        self.shapes = []
        self.fail_on_call = None
        self._call = 0

    def _next(self, kind, args):
        self._call += 1
        if self.fail_on_call == self._call:
            raise RuntimeError("simulated COM failure")
        s = FakeShape(100 + self._call, kind, args)
        self.shapes.append(s)
        return s

    def CreateRectangle2(self, *args):
        return self._next("rect", args)

    def CreateEllipse2(self, *args):
        return self._next("ellipse", args)

    def CreateCurve(self, crv):
        return self._next("curve", crv)


class FakeCollection:
    def __init__(self, items):
        self._items = items

    @property
    def Count(self):
        return len(self._items)

    def Item(self, idx):
        return self._items[idx - 1]


class FakeApp:
    def __init__(self):
        self.Optimization = False
        self.opt_history = []
        self.refreshed = 0

    def __setattr__(self, key, value):
        if key == "Optimization" and hasattr(self, "opt_history"):
            self.opt_history.append(value)
        super().__setattr__(key, value)

    def CreateCurve(self, doc):
        return FakeCurve()

    def CreateRGBColor(self, r, g, b):
        return FakeColor(("rgb", r, g, b))

    def CreateCMYKColor(self, c, m, y, k):
        return FakeColor(("cmyk", c, m, y, k))

    def Refresh(self):
        self.refreshed += 1


class FakeDoc:
    def __init__(self, layer, w=200.0, h=200.0):
        self.Name = "Untitled-1"
        self.ActiveLayer = layer
        self.ActivePage = SimpleNamespace(
            LeftX=0.0,
            TopY=h,
            SizeWidth=w,
            SizeHeight=h,
            Shapes=FakeCollection(layer.shapes),
            Layers=FakeCollection([layer]),
        )
        self.begun = []
        self.ended = 0

    def BeginCommandGroup(self, label):
        self.begun.append(label)

    def EndCommandGroup(self):
        self.ended += 1


class BatchShapesTests(unittest.TestCase):
    def test_registered_and_read_only_guarded(self):
        self.assertIn("create_shapes_batch", MODELS)
        self.assertNotIn("create_shapes_batch", READ)
        with self.assertRaisesRegex(Fault, "allow-test-write"):
            validate("create_shapes_batch", {}, write=False)

    def test_validation_rules(self):
        base = {"doc_id": "a" * 32, "revision": 0}
        with self.assertRaisesRegex(Fault, "Invalid"):
            validate("create_shapes_batch", {**base, "shapes": []}, write=True)
        with self.assertRaisesRegex(Fault, "Invalid"):
            validate("create_shapes_batch", {**base, "shapes": [{"kind": "star", "x_mm": 1, "y_mm": 1}]}, write=True)
        with self.assertRaisesRegex(Fault, "Invalid"):
            validate("create_shapes_batch", {
                **base,
                "shapes": [{"kind": "rect", "x_mm": 1, "y_mm": 1, "width_mm": 5, "height_mm": 5,
                            "outline": {"color": {"r": 0, "g": 0, "b": 0}}}],
            }, write=True)

    def test_creates_mixed_shapes_with_inline_styles_in_one_group(self):
        layer = FakeLayer()
        app = FakeApp()
        doc = FakeDoc(layer)
        ctx = SimpleNamespace(app=app, doc=doc)
        payload = {
            "doc_id": "a" * 32,
            "revision": 0,
            "label": "Ural batch",
            "return_ids": True,
            "shapes": [
                {
                    "kind": "rect", "x_mm": 10, "y_mm": 20, "width_mm": 30, "height_mm": 15,
                    "radius_mm": 2, "name": "box1", "apply_fill": True, "fill": None,
                    "outline": {"color": {"r": 0, "g": 0, "b": 0}, "width_mm": 0.1},
                },
                {
                    "kind": "ellipse", "x_mm": 50, "y_mm": 20, "width_mm": 20, "height_mm": 10,
                    "fill": {"r": 255, "g": 0, "b": 0},
                    "outline": {"color": None},
                },
                {
                    "kind": "path",
                    "start": {"x_mm": 10, "y_mm": 50},
                    "segments": [
                        {"end": {"x_mm": 40, "y_mm": 50}},
                        {"end": {"x_mm": 40, "y_mm": 80},
                         "control1": {"x_mm": 50, "y_mm": 60},
                         "control2": {"x_mm": 50, "y_mm": 70}},
                    ],
                    "closed": True,
                    "apply_fill": True,
                    "outline": {"color": {"c": 0, "m": 100, "y": 100, "k": 0}, "width_mm": 0.08},
                },
            ],
        }
        a = validate("create_shapes_batch", payload, write=True)
        res = create_shapes_batch(ctx, a)

        self.assertEqual(res["created_count"], 3)
        self.assertEqual(res["error_count"], 0)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["shape_ids"], [101, 102, 103])
        self.assertEqual(doc.begun, ["Ural batch"])
        self.assertEqual(doc.ended, 1)
        self.assertEqual(app.opt_history, [True, False])
        self.assertFalse(app.Optimization)
        self.assertEqual(app.refreshed, 1)

        r_shape, e_shape, p_shape = layer.shapes
        self.assertEqual(r_shape.Name, "box1")
        self.assertEqual(r_shape.Fill.applied, "none")
        self.assertEqual(r_shape.Outline.Width, 0.1)
        self.assertEqual(r_shape.Outline.copied_color.spec, ("rgb", 0, 0, 0))
        self.assertEqual(e_shape.Fill.applied.spec, ("rgb", 255, 0, 0))
        self.assertTrue(e_shape.Outline.no_outline)
        self.assertEqual(p_shape.Fill.applied, "none")
        self.assertEqual(p_shape.Outline.copied_color.spec, ("cmyk", 0, 100, 100, 0))
        self.assertTrue(p_shape.args.subpaths[0].Closed)

    def test_return_ids_false_and_preflight_blocks_oob_before_com(self):
        layer = FakeLayer()
        app = FakeApp()
        doc = FakeDoc(layer, w=50.0, h=50.0)
        ctx = SimpleNamespace(app=app, doc=doc)
        bad = validate("create_shapes_batch", {
            "doc_id": "a" * 32, "revision": 0,
            "shapes": [{"kind": "rect", "x_mm": 40, "y_mm": 0, "width_mm": 20, "height_mm": 10}],
        }, write=True)
        with self.assertRaisesRegex(Fault, "exceeds"):
            create_shapes_batch(ctx, bad)
        self.assertEqual(app.opt_history, [])
        self.assertEqual(doc.begun, [])

        ok = validate("create_shapes_batch", {
            "doc_id": "a" * 32, "revision": 0, "return_ids": False,
            "shapes": [{"kind": "rect", "x_mm": 5, "y_mm": 5, "width_mm": 10, "height_mm": 10}],
        }, write=True)
        res = create_shapes_batch(ctx, ok)
        self.assertNotIn("shape_ids", res)

    def test_partial_error_restores_optimization(self):
        layer = FakeLayer()
        layer.fail_on_call = 2
        app = FakeApp()
        doc = FakeDoc(layer)
        ctx = SimpleNamespace(app=app, doc=doc)
        a = validate("create_shapes_batch", {
            "doc_id": "a" * 32, "revision": 0,
            "shapes": [
                {"kind": "rect", "x_mm": 1, "y_mm": 1, "width_mm": 5, "height_mm": 5},
                {"kind": "rect", "x_mm": 10, "y_mm": 1, "width_mm": 5, "height_mm": 5},
                {"kind": "ellipse", "x_mm": 20, "y_mm": 1, "width_mm": 5, "height_mm": 5},
            ],
        }, write=True)
        res = create_shapes_batch(ctx, a)
        self.assertEqual(res["created_count"], 2)
        self.assertEqual(res["error_count"], 1)
        self.assertEqual(res["errors"][0]["index"], 1)
        self.assertFalse(app.Optimization)
        self.assertEqual(doc.ended, 1)
        self.assertEqual(app.refreshed, 1)

    def test_service_increments_revision_once_for_batch(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        layer = FakeLayer()
        app = FakeApp()
        doc = FakeDoc(layer)
        draw = Mock()
        draw.app = app
        draw.create.return_value = doc
        s = Service(write=True, factory=lambda mode: draw, root=temp.name)
        handle = s.execute("create_document", {"width_mm": 200, "height_mm": 200})
        res = s.execute("create_shapes_batch", {
            "doc_id": handle["doc_id"], "revision": 0,
            "shapes": [
                {"kind": "rect", "x_mm": 1, "y_mm": 1, "width_mm": 10, "height_mm": 10},
                {"kind": "ellipse", "x_mm": 20, "y_mm": 1, "width_mm": 10, "height_mm": 10},
            ],
        })
        self.assertEqual(res["created_count"], 2)
        self.assertEqual(res["revision"], 1)


if __name__ == "__main__":
    unittest.main()
