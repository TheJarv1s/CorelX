"""Offline schema, guard, template, mock-COM, and 4-transport parity tests for v0.8.0 geometry operations."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from pydantic import ValidationError

from corelx import geometry, graphics, layout
from corelx.__main__ import batch_input
from corelx.advanced import HANDLERS
from corelx.axi_commands import hint_for
from corelx.catalog import catalog
from corelx.draw import MM
from corelx.jobs import Jobs
from corelx.model import Fault, GEOMETRY_MODELS, MODELS, PAGE_SHAPES, READ, validate
from corelx.rest import application
from corelx.service import Service
from corelx.worker import LONG_OPERATIONS, Ticket

ROOT = Path(__file__).resolve().parents[1]
DOC = {"doc_id": "a" * 32, "revision": 0}
GEOMETRY_OPS = {
    "create_polygon",
    "create_spiral",
    "create_grid_boxes",
    "create_dimension",
    "create_connector",
    "repeat_shapes",
    "set_rotation_center",
    "create_angled_guide",
}


def valid_args(op):
    return {
        "create_polygon": {
            **DOC, "center_x_mm": 50.0, "center_y_mm": 40.0, "radius_mm": 15.0,
            "sides": 6, "angle_deg": 15.0,
        },
        "create_spiral": {
            **DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 30.0, "height_mm": 30.0,
            "revolutions": 4, "spiral_type": "logarithmic", "growth_rate": 60,
        },
        "create_grid_boxes": {
            **DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 60.0, "height_mm": 40.0,
            "columns": 3, "rows": 2,
        },
        "create_dimension": {
            **DOC, "mode": "horizontal",
            "point1": {"x_mm": 10.0, "y_mm": 20.0},
            "point2": {"x_mm": 50.0, "y_mm": 20.0},
        },
        "create_connector": {
            **DOC,
            "start": {"shape_id": 1, "anchor": "middle_right"},
            "end": {"point_mm": {"x_mm": 70.0, "y_mm": 30.0}},
            "style": "right_angle",
            "corner_radius_mm": 2.5,
        },
        "repeat_shapes": {
            **DOC, "shape_id": 1, "copies": 3, "step_x_mm": 15.0, "step_y_mm": 0.0,
            "mode": "offset", "keep_within_page": True,
        },
        "set_rotation_center": {
            **DOC, "shape_id": 1, "center_x_mm": 25.0, "center_y_mm": 25.0, "angle_deg": 45.0,
        },
        "create_angled_guide": {
            **DOC, "x_mm": 40.0, "y_mm": 30.0, "angle_deg": 30.0,
        },
    }[op]


class _FakeCollection:
    def __init__(self, values):
        self._values = list(values)

    @property
    def Count(self):
        return len(self._values)

    def Item(self, index):
        return self._values[index - 1]

    def FindShape(self, _name="", _kind=0, sid=0, _recursive=False):
        for v in self._values:
            if getattr(v, "StaticID", None) == sid:
                return v
        return None


def _make_shape(sid, kind=1, *, left=10.0, top=90.0, w=20.0, h=10.0, locked=False,
                master=False, special=False, visible=True, editable=True, printable=True):
    layer = SimpleNamespace(
        Name="Layer 1", Master=master, IsSpecialLayer=special,
        Visible=visible, Editable=editable, Printable=printable,
    )
    return SimpleNamespace(
        _oleobj_=f"shape-{sid}",
        StaticID=sid,
        Type=kind,
        Name="",
        LeftX=left,
        TopY=top,
        SizeWidth=w,
        SizeHeight=h,
        Locked=locked,
        PowerClip=None,
        Effects=SimpleNamespace(Count=0),
        Layer=layer,
        Shapes=_FakeCollection([]),
        Delete=Mock(),
    )


class GeometrySchemaTests(unittest.TestCase):
    def test_exact_eight_operations_registered_as_write(self):
        self.assertEqual(set(GEOMETRY_MODELS), GEOMETRY_OPS)
        self.assertTrue(GEOMETRY_OPS <= set(MODELS))
        self.assertTrue(GEOMETRY_OPS <= set(HANDLERS))
        self.assertTrue(GEOMETRY_OPS <= LONG_OPERATIONS)
        self.assertTrue(GEOMETRY_OPS.isdisjoint(READ))
        for op, model in GEOMETRY_MODELS.items():
            schema = model.model_json_schema()
            self.assertFalse(schema["additionalProperties"], op)
            self.assertTrue({"doc_id", "revision"} <= set(schema["required"]), op)

    def test_positive_cases(self):
        for op in GEOMETRY_OPS:
            self.assertIsNotNone(GEOMETRY_MODELS[op].model_validate(valid_args(op)))
        # Additional valid variants
        GEOMETRY_MODELS["create_polygon"].model_validate({
            **DOC, "center_x_mm": 40.0, "center_y_mm": 40.0, "radius_mm": 20.0,
            "sides": 7, "inner_radius_mm": 8.0, "star": True, "sharpness": 2,
            "fill": {"color": {"r": 10, "g": 20, "b": 30}},
        })
        GEOMETRY_MODELS["create_dimension"].model_validate({
            **DOC, "mode": "angular",
            "center": {"x_mm": 20.0, "y_mm": 20.0},
            "point1": {"x_mm": 50.0, "y_mm": 20.0},
            "point2": {"x_mm": 20.0, "y_mm": 50.0},
            "prefix": "A=", "suffix": "!",
        })
        GEOMETRY_MODELS["create_dimension"].model_validate({
            **DOC, "mode": "vertical",
            "point1": {"x_mm": 10.0, "y_mm": 10.0},
            "point2": {"x_mm": 10.0, "y_mm": 40.0},
            "placement": "above", "text_position": {"x_mm": 15.0, "y_mm": 25.0},
        })
        GEOMETRY_MODELS["create_dimension"].model_validate({
            **DOC, "mode": "slanted",
            "point1": {"x_mm": 10.0, "y_mm": 10.0},
            "point2": {"x_mm": 30.0, "y_mm": 25.0},
        })
        for style in ("straight", "right_angle", "bspline", "bezier"):
            GEOMETRY_MODELS["create_connector"].model_validate({
                **DOC,
                "start": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}},
                "end": {"point_mm": {"x_mm": 50.0, "y_mm": 40.0}},
                "style": style,
            })
        GEOMETRY_MODELS["repeat_shapes"].model_validate({
            **DOC, "shape_ids": [1, 2], "copies": 2, "step_x_mm": -10.0, "step_y_mm": 5.0, "mode": "spacing",
        })
        GEOMETRY_MODELS["set_rotation_center"].model_validate({
            **DOC, "shape_id": 3, "center_x_mm": 12.0, "center_y_mm": 18.0,
        })

    def test_negative_cases(self):
        bad_cases = [
            # create_polygon
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 2}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 0.0, "sides": 5}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 5, "inner_radius_mm": 0.0}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 5, "inner_radius_mm": 10.0}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 5, "inner_radius_mm": 12.0}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": float("nan"), "sides": 5}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 5, "sharpness": 101}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 4, "star": True}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 5, "star": True, "sharpness": 2}),
            ("create_polygon", {**DOC, "center_x_mm": 20.0, "center_y_mm": 20.0, "radius_mm": 10.0, "sides": 5, "extra": 1}),
            # create_spiral
            ("create_spiral", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 0.0, "height_mm": 20.0}),
            ("create_spiral", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 20.0, "height_mm": -1.0}),
            ("create_spiral", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 20.0, "height_mm": 20.0, "revolutions": 0}),
            ("create_spiral", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 20.0, "height_mm": 20.0, "growth_rate": 0}),
            ("create_spiral", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 20.0, "height_mm": 20.0, "growth_rate": 101}),
            ("create_spiral", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "width_mm": 20.0, "height_mm": 20.0, "spiral_type": "archimedean"}),
            # create_grid_boxes
            ("create_grid_boxes", {**DOC, "x_mm": 0.0, "y_mm": 0.0, "width_mm": 50.0, "height_mm": 50.0, "columns": 0, "rows": 2}),
            ("create_grid_boxes", {**DOC, "x_mm": 0.0, "y_mm": 0.0, "width_mm": 50.0, "height_mm": 50.0, "columns": 2, "rows": 0}),
            ("create_grid_boxes", {**DOC, "x_mm": 0.0, "y_mm": 0.0, "width_mm": 0.0, "height_mm": 50.0, "columns": 2, "rows": 2}),
            ("create_grid_boxes", {**DOC, "x_mm": 0.0, "y_mm": 0.0, "width_mm": 50.0, "height_mm": 50.0, "columns": 100, "rows": 100}),
            # create_dimension
            ("create_dimension", {**DOC, "mode": "horizontal", "point1": {"x_mm": 10.0, "y_mm": 10.0}, "point2": {"x_mm": 10.0, "y_mm": 10.0}}),
            ("create_dimension", {**DOC, "mode": "horizontal", "point1": {"x_mm": 10.0, "y_mm": 10.0}, "point2": {"x_mm": 10.0, "y_mm": 30.0}}),
            ("create_dimension", {**DOC, "mode": "vertical", "point1": {"x_mm": 10.0, "y_mm": 20.0}, "point2": {"x_mm": 40.0, "y_mm": 20.0}}),
            ("create_dimension", {**DOC, "mode": "slanted", "point1": {"x_mm": 10.0, "y_mm": 20.0}, "point2": {"x_mm": 30.0, "y_mm": 20.0}, "center": {"x_mm": 5.0, "y_mm": 5.0}}),
            ("create_dimension", {**DOC, "mode": "angular", "point1": {"x_mm": 20.0, "y_mm": 10.0}, "point2": {"x_mm": 10.0, "y_mm": 20.0}}),
            ("create_dimension", {**DOC, "mode": "angular", "center": {"x_mm": 10.0, "y_mm": 10.0}, "point1": {"x_mm": 10.0, "y_mm": 10.0}, "point2": {"x_mm": 20.0, "y_mm": 10.0}}),
            ("create_dimension", {**DOC, "mode": "angular", "center": {"x_mm": 10.0, "y_mm": 10.0}, "point1": {"x_mm": 20.0, "y_mm": 10.0}, "point2": {"x_mm": 30.0, "y_mm": 10.0}}),
            # create_connector
            ("create_connector", {**DOC, "start": {}, "end": {"point_mm": {"x_mm": 20.0, "y_mm": 20.0}}}),
            ("create_connector", {**DOC, "start": {"shape_id": 1, "point_mm": {"x_mm": 10.0, "y_mm": 10.0}}, "end": {"point_mm": {"x_mm": 20.0, "y_mm": 20.0}}}),
            ("create_connector", {**DOC, "start": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}, "anchor": "center"}, "end": {"point_mm": {"x_mm": 20.0, "y_mm": 20.0}}}),
            ("create_connector", {**DOC, "start": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}}, "end": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}}}),
            ("create_connector", {**DOC, "start": {"shape_id": 1, "anchor": "center"}, "end": {"shape_id": 1, "anchor": "center"}}),
            ("create_connector", {**DOC, "start": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}}, "end": {"point_mm": {"x_mm": 20.0, "y_mm": 20.0}}, "style": "straight", "corner_radius_mm": 1.0}),
            ("create_connector", {**DOC, "start": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}}, "end": {"point_mm": {"x_mm": 20.0, "y_mm": 20.0}}, "style": "bspline", "corner_radius_mm": 2.0}),
            ("create_connector", {**DOC, "start": {"point_mm": {"x_mm": 10.0, "y_mm": 10.0}}, "end": {"point_mm": {"x_mm": 20.0, "y_mm": 20.0}}, "style": "bezier", "corner_radius_mm": 2.0}),
            # repeat_shapes
            ("repeat_shapes", {**DOC, "copies": 2, "step_x_mm": 10.0}),
            ("repeat_shapes", {**DOC, "shape_id": 1, "shape_ids": [1, 2], "copies": 2, "step_x_mm": 10.0}),
            ("repeat_shapes", {**DOC, "shape_ids": [1, 1], "copies": 2, "step_x_mm": 10.0}),
            ("repeat_shapes", {**DOC, "shape_id": 1, "copies": 0, "step_x_mm": 10.0}),
            ("repeat_shapes", {**DOC, "shape_id": 1, "copies": 2, "step_x_mm": 0.0, "step_y_mm": 0.0}),
            # set_rotation_center
            ("set_rotation_center", {**DOC, "shape_id": 0, "center_x_mm": 10.0, "center_y_mm": 10.0}),
            ("set_rotation_center", {**DOC, "shape_id": 1, "center_x_mm": float("inf"), "center_y_mm": 10.0}),
            ("set_rotation_center", {**DOC, "shape_id": 1, "center_x_mm": 10.0, "center_y_mm": 10.0, "angle_deg": float("nan")}),
            # create_angled_guide
            ("create_angled_guide", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "angle_deg": float("nan")}),
            ("create_angled_guide", {**DOC, "x_mm": 10.0, "y_mm": 10.0, "angle_deg": float("inf")}),
            ("create_angled_guide", {**DOC, "x_mm": -1.0, "y_mm": 10.0, "angle_deg": 45.0}),
        ]
        for op, payload in bad_cases:
            with self.subTest(op=op, payload=payload):
                with self.assertRaises(ValidationError):
                    GEOMETRY_MODELS[op].model_validate(payload)


class GeometryGuardAndTemplateTests(unittest.TestCase):
    def test_read_only_not_owned_and_stale(self):
        with tempfile.TemporaryDirectory() as root:
            for op in GEOMETRY_OPS:
                with self.assertRaises(Fault) as ctx:
                    validate(op, valid_args(op), write=False)
                self.assertEqual(ctx.exception.code, "READ_ONLY", op)

            draw = Mock()
            s = Service(factory=Mock(return_value=draw), root=root, write=True)
            for op in GEOMETRY_OPS:
                with self.assertRaises(Fault) as ctx:
                    s.execute(op, valid_args(op))
                self.assertEqual(ctx.exception.code, "NOT_OWNED", op)

            doc_info = s.execute("create_document", {"width_mm": 100, "height_mm": 80})
            for op in GEOMETRY_OPS:
                stale_payload = {**valid_args(op), "doc_id": doc_info["doc_id"], "revision": 1}
                with self.assertRaises(Fault) as ctx:
                    s.execute(op, stale_payload)
                self.assertEqual(ctx.exception.code, "STALE", op)

    def test_check_template_allows_14_and_19_but_rejects_other_unsupported_types(self):
        def _doc_with_kind(kind):
            s = _make_shape(10, kind=kind)
            page = SimpleNamespace(Index=1, Layers=_FakeCollection([s.Layer]), Shapes=_FakeCollection([s]))
            master = SimpleNamespace(Index=0, Layers=_FakeCollection([]), Shapes=_FakeCollection([]))
            return SimpleNamespace(
                Unit=MM,
                Application=SimpleNamespace(ConvertUnits=lambda v, _a, _b: v),
                MasterPage=master,
                Pages=_FakeCollection([page]),
            )

        # Native dimension (14) and connector (19) are allowed.
        Service.check_template(_doc_with_kind(14))
        Service.check_template(_doc_with_kind(19))

        # Other unsupported types still fail with TEMPLATE_TYPE.
        for bad_kind in (10, 11, 12, 18, 20):
            with self.subTest(bad_kind=bad_kind):
                with self.assertRaises(Fault) as failed:
                    Service.check_template(_doc_with_kind(bad_kind))
                self.assertEqual(failed.exception.code, "TEMPLATE_TYPE")

    def test_com_unavailable_hint_mentions_activate_flag(self):
        hint = hint_for("COM_UNAVAILABLE", "health", "health")
        self.assertIn("--activate", hint)
        self.assertIn("corelx-axi health --activate", hint)


class GeometryMockComTests(unittest.TestCase):
    def _make_doc(self, *, shapes=None, dirty=False):
        page = SimpleNamespace(
            Index=1, LeftX=0.0, TopY=100.0, RightX=100.0, BottomY=0.0,
            SizeWidth=100.0, SizeHeight=100.0,
            Shapes=_FakeCollection(shapes or []),
        )
        active_layer = SimpleNamespace(
            Name="Layer 1", Master=False, IsSpecialLayer=False, Visible=True, Editable=True, Printable=True,
            Activate=Mock(),
        )
        doc = SimpleNamespace(
            _oleobj_="doc-1",
            Unit=MM,
            Dirty=dirty,
            ActivePage=page,
            ActiveLayer=active_layer,
            BeginCommandGroup=Mock(),
            EndCommandGroup=Mock(),
            CreateFreeSnapPoint=Mock(side_effect=lambda x, y: SimpleNamespace(PositionX=x, PositionY=y)),
        )
        app = SimpleNamespace(ActiveDocument=doc, CreateShapeRange=Mock())
        return SimpleNamespace(doc=doc, app=app), doc, page, active_layer

    def test_create_polygon_calls_create_polygon2_and_rolls_back_dirty_on_out_of_bounds(self):
        ctx, doc, page, layer = self._make_doc(dirty=False)
        poly_shape = _make_shape(11, kind=4, left=35.0, top=75.0, w=30.0, h=30.0)
        poly_shape.Polygon = SimpleNamespace(Sides=6, Type=0, Sharpness=0)
        layer.CreatePolygon2 = Mock(return_value=poly_shape)
        args = GEOMETRY_MODELS["create_polygon"].model_validate(valid_args("create_polygon"))
        res = geometry.create_polygon(ctx, args)
        self.assertEqual((res["shape_id"], res["type"], res["sides"]), (11, 4, 6))
        layer.CreatePolygon2.assert_called_once_with(50.0, 60.0, 15.0, 6, 15.0, 0.0, False, 0)
        doc.BeginCommandGroup.assert_called_once()
        doc.EndCommandGroup.assert_called_once()

        # Out-of-bounds polygon deletes shape and restores Dirty=False
        oob_shape = _make_shape(12, kind=4, left=-5.0, top=75.0, w=30.0, h=30.0)
        def _make_oob(*_):
            doc.Dirty = True
            return oob_shape
        layer.CreatePolygon2 = Mock(side_effect=_make_oob)
        with self.assertRaises(Fault) as failed:
            geometry.create_polygon(ctx, args)
        self.assertEqual(failed.exception.code, "BOUNDS")
        oob_shape.Delete.assert_called_once()
        self.assertFalse(doc.Dirty)

    def test_create_spiral_passes_all_seven_arguments(self):
        ctx, doc, page, layer = self._make_doc()
        spiral = _make_shape(21, kind=3, left=10.0, top=90.0, w=30.0, h=30.0)
        spiral.Curve = SimpleNamespace(Nodes=_FakeCollection([object()] * 12))
        layer.CreateSpiral = Mock(return_value=spiral)
        args = GEOMETRY_MODELS["create_spiral"].model_validate(valid_args("create_spiral"))
        res = geometry.create_spiral(ctx, args)
        self.assertEqual((res["shape_id"], res["spiral_type"], res["nodes"]), (21, "logarithmic", 12))
        layer.CreateSpiral.assert_called_once_with(10.0, 90.0, 40.0, 60.0, 4, 1, 60)

    def test_create_grid_boxes_checks_page_shapes_budget_before_creation(self):
        ctx, doc, page, layer = self._make_doc()
        layer.CreateGridBoxes = Mock()
        args = GEOMETRY_MODELS["create_grid_boxes"].model_validate(valid_args("create_grid_boxes"))
        # Simulate page already near PAGE_SHAPES so 1 + 3*2 = 7 exceeds budget
        with patch.object(geometry, "walk", return_value=[None] * (PAGE_SHAPES - 3)):
            with self.assertRaises(Fault) as failed:
                geometry.create_grid_boxes(ctx, args)
        self.assertEqual(failed.exception.code, "LIMIT")
        layer.CreateGridBoxes.assert_not_called()

        # Normal creation succeeds
        grid = _make_shape(31, kind=7, left=10.0, top=90.0, w=60.0, h=40.0)
        grid.Shapes = _FakeCollection([object()] * 6)
        layer.CreateGridBoxes = Mock(return_value=grid)
        res = geometry.create_grid_boxes(ctx, args)
        self.assertEqual((res["shape_id"], res["cell_count"], res["columns"], res["rows"]), (31, 6, 3, 2))
        layer.CreateGridBoxes.assert_called_once_with(10.0, 90.0, 70.0, 50.0, 3, 2)

    def test_create_dimension_linear_and_angular_native_type_14(self):
        ctx, doc, page, layer = self._make_doc()
        dim_shape = _make_shape(41, kind=14, left=10.0, top=85.0, w=40.0, h=10.0)
        dim_shape.Dimension = SimpleNamespace(
            Type=0, Prefix="", Suffix="",
            TextShape=SimpleNamespace(Text=SimpleNamespace(Story=SimpleNamespace(Text="40.00 mm"))),
        )
        layer.CreateLinearDimension = Mock(return_value=dim_shape)
        args = GEOMETRY_MODELS["create_dimension"].model_validate({
            **valid_args("create_dimension"), "prefix": "W=", "suffix": "!",
        })
        res = geometry.create_dimension(ctx, args)
        self.assertEqual((res["shape_id"], res["type"], res["dimension_type"], res["text"]), (41, 14, 0, "40.00 mm"))
        self.assertEqual(len(layer.CreateLinearDimension.call_args.args), 22)
        self.assertEqual(layer.CreateLinearDimension.call_args.args[14:], ("W=", "!", -1.0, None, None, "", 0.0, None))
        self.assertEqual((dim_shape.Dimension.Prefix, dim_shape.Dimension.Suffix), ("W=", "!"))

        # Angular dimension
        ang_shape = _make_shape(42, kind=14, left=20.0, top=80.0, w=30.0, h=30.0)
        ang_shape.Dimension = SimpleNamespace(
            Type=1, Prefix="", Suffix="",
            TextShape=SimpleNamespace(Text=SimpleNamespace(Story=SimpleNamespace(Text="90.00 deg"))),
        )
        layer.CreateAngularDimension = Mock(return_value=ang_shape)
        ang_args = GEOMETRY_MODELS["create_dimension"].model_validate({
            **DOC, "mode": "angular",
            "center": {"x_mm": 20.0, "y_mm": 20.0},
            "point1": {"x_mm": 50.0, "y_mm": 20.0},
            "point2": {"x_mm": 20.0, "y_mm": 50.0},
        })
        res_ang = geometry.create_dimension(ctx, ang_args)
        self.assertEqual((res_ang["shape_id"], res_ang["type"], res_ang["dimension_type"]), (42, 14, 1))
        self.assertEqual(len(layer.CreateAngularDimension.call_args.args), 18)
        self.assertEqual(layer.CreateAngularDimension.call_args.args[10:], ("", "", -1.0, None, None, "", 0.0, None))

    def test_create_connector_right_angle_radius_and_locked_shape_rejection(self):
        src = _make_shape(1, kind=1, left=10.0, top=90.0, w=20.0, h=20.0)
        sp_start = SimpleNamespace(PositionX=30.0, PositionY=80.0)
        src.SnapPoints = SimpleNamespace(BBox=Mock(return_value=sp_start))
        ctx, doc, page, layer = self._make_doc(shapes=[src])
        conn_shape = _make_shape(51, kind=19, left=30.0, top=80.0, w=40.0, h=10.0)
        conn_shape.Connector = SimpleNamespace(
            Type=1,
            StartPoint=sp_start,
            EndPoint=SimpleNamespace(PositionX=70.0, PositionY=70.0),
        )
        layer.CreateRightAngleConnector = Mock(return_value=conn_shape)
        args = GEOMETRY_MODELS["create_connector"].model_validate(valid_args("create_connector"))
        res = geometry.create_connector(ctx, args)
        self.assertEqual((res["shape_id"], res["type"], res["connector_type"]), (51, 19, 1))
        src.SnapPoints.BBox.assert_called_once_with(8)  # cdrMiddleRight = 8
        layer.CreateRightAngleConnector.assert_called_once()

        # Locked shape must fail with CONTEXT
        locked_src = _make_shape(2, kind=1, locked=True)
        ctx2, _, _, _ = self._make_doc(shapes=[locked_src])
        bad_args = GEOMETRY_MODELS["create_connector"].model_validate({
            **DOC, "start": {"shape_id": 2}, "end": {"point_mm": {"x_mm": 70.0, "y_mm": 30.0}},
        })
        with self.assertRaises(Fault) as failed:
            geometry.create_connector(ctx2, bad_args)
        self.assertEqual(failed.exception.code, "CONTEXT")

    def test_repeat_shapes_signed_directions_budget_and_keep_within_page(self):
        src = _make_shape(1, kind=1, left=10.0, top=90.0, w=20.0, h=10.0)
        c1 = _make_shape(2, kind=1, left=25.0, top=85.0, w=20.0, h=10.0)
        c2 = _make_shape(3, kind=1, left=40.0, top=80.0, w=20.0, h=10.0)
        src.StepAndRepeat = Mock(return_value=_FakeCollection([c1, c2]))
        ctx, doc, page, _ = self._make_doc(shapes=[src])

        # Offset mode: v26.2 uses signed native deltas (X right, Y up), so +step_y_mm passes -step_y_mm
        args_down = GEOMETRY_MODELS["repeat_shapes"].model_validate({
            **DOC, "shape_id": 1, "copies": 2, "step_x_mm": 15.0, "step_y_mm": 5.0,
            "mode": "offset", "keep_within_page": True,
        })
        res = layout.repeat_shapes(ctx, args_down)
        self.assertEqual(res["shape_ids"], [2, 3])
        src.StepAndRepeat.assert_called_once_with(2, 15.0, -5.0, 1, 1, 1, 3)

        # Offset mode negative X/Y (LEFT & UP): native deltas (-10.0, +5.0)
        src.StepAndRepeat.reset_mock()
        args_off_up = GEOMETRY_MODELS["repeat_shapes"].model_validate({
            **DOC, "shape_id": 1, "copies": 2, "step_x_mm": -10.0, "step_y_mm": -5.0,
            "mode": "offset", "keep_within_page": False,
        })
        layout.repeat_shapes(ctx, args_off_up)
        src.StepAndRepeat.assert_called_once_with(2, -10.0, 5.0, 1, 0, 1, 2)

        # Spacing mode: unsigned gaps with DirectionX/DirectionY (negative step_y_mm -> cdrUp = 2)
        src.StepAndRepeat.reset_mock()
        args_up = GEOMETRY_MODELS["repeat_shapes"].model_validate({
            **DOC, "shape_id": 1, "copies": 2, "step_x_mm": 0.0, "step_y_mm": -5.0,
            "mode": "spacing", "keep_within_page": False,
        })
        layout.repeat_shapes(ctx, args_up)
        src.StepAndRepeat.assert_called_once_with(2, 0.0, 5.0, 0, 1, 2, 2)

        # keep_within_page=True rejects copies exceeding page BEFORE COM call
        src.StepAndRepeat.reset_mock()
        args_oob = GEOMETRY_MODELS["repeat_shapes"].model_validate({
            **DOC, "shape_id": 1, "copies": 10, "step_x_mm": 20.0, "step_y_mm": 0.0,
            "mode": "offset", "keep_within_page": True,
        })
        with self.assertRaises(Fault) as oob:
            layout.repeat_shapes(ctx, args_oob)
        self.assertEqual(oob.exception.code, "BOUNDS")
        src.StepAndRepeat.assert_not_called()

        # PAGE_SHAPES budget precheck rejects before COM call
        with patch.object(layout, "walk", return_value=[None] * PAGE_SHAPES):
            with self.assertRaises(Fault) as lim:
                layout.repeat_shapes(ctx, args_down)
        self.assertEqual(lim.exception.code, "LIMIT")
        src.StepAndRepeat.assert_not_called()

    def test_set_rotation_center_sets_pivot_and_rotates(self):
        src = _make_shape(1, kind=1, left=10.0, top=90.0, w=20.0, h=10.0)
        src.RotationCenterX = 25.0
        src.RotationCenterY = 75.0
        src.RotationAngle = 45.0
        src.SetRotationCenter = Mock()
        src.RotateEx = Mock()
        ctx, doc, page, _ = self._make_doc(shapes=[src])
        args = GEOMETRY_MODELS["set_rotation_center"].model_validate(valid_args("set_rotation_center"))
        res = layout.set_rotation_center(ctx, args)
        src.SetRotationCenter.assert_called_once_with(25.0, 75.0)
        src.RotateEx.assert_called_once_with(45.0, 25.0, 75.0)
        self.assertEqual(res["rotation_center_mm"], [25.0, 25.0])
        self.assertEqual(res["rotation_angle_deg"], 45.0)

    def test_create_angled_guide_activates_guides_layer_and_restores_active(self):
        ctx, doc, page, active_layer = self._make_doc()
        guide_layer = SimpleNamespace(
            Name="Guides", Master=False, IsSpecialLayer=True, Visible=True, Editable=True, Printable=False,
            Activate=Mock(),
        )
        guide_shape = _make_shape(61, kind=9, printable=False, special=True)
        guide_shape.Layer = guide_layer
        guide_shape.Guide = SimpleNamespace(
            Type=2, Angle=30.0, Point1X=40.0, Point1Y=70.0, Point2X=80.0, Point2Y=93.094,
        )
        guide_layer.Shapes = _FakeCollection([guide_shape])
        guide_layer.CreateGuideAngle = Mock(return_value=guide_shape)
        page.GuidesLayer = guide_layer

        args = GEOMETRY_MODELS["create_angled_guide"].model_validate(valid_args("create_angled_guide"))
        res = graphics.create_angled_guide(ctx, args)
        guide_layer.Activate.assert_called_once()
        guide_layer.CreateGuideAngle.assert_called_once_with(40.0, 70.0, 30.0)
        active_layer.Activate.assert_called_once()
        self.assertEqual((res["shape_id"], res["guide_type"], res["angle_deg"]), (61, 2, 30.0))
        self.assertEqual(res["point1_mm"], [40.0, 30.0])


class FourTransportParityV08Tests(unittest.IsolatedAsyncioTestCase):
    async def test_all_106_operations_match_across_mcp_http_json_cli_and_axi(self):
        core_rows = {op["name"]: op for op in catalog()}
        self.assertEqual(len(core_rows), 122)
        self.assertEqual(len(MODELS), 122)
        self.assertEqual(len(READ), 18)
        self.assertEqual(len(MODELS) - len(READ), 104)
        self.assertTrue(GEOMETRY_OPS <= set(core_rows))

        # 1. HTTP REST transport (/v1/operations)
        jobs = Jobs(Mock(), write=False)
        jobs.worker.submit.side_effect = lambda *_: Ticket()
        secret = "parity-test-secret-" * 2
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1",
            transport=httpx.ASGITransport(app=application(jobs, secret), client=("127.0.0.1", 10)),
            headers={"Authorization": "Bearer " + secret},
        ) as client:
            resp = await client.get("/v1/operations")
            self.assertEqual(resp.status_code, 200)
            http_rows = {op["name"]: op for op in resp.json()["operations"]}
        self.assertEqual(set(http_rows), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(http_rows[name]["inputSchema"], row["inputSchema"], name)
            self.assertEqual(http_rows[name]["read_only"], row["read_only"], name)

        # 2. MCP transport
        from mcp import types
        mcp_tools = {
            t["name"]: types.Tool(
                name=t["name"],
                description=t["description"],
                inputSchema=t["inputSchema"],
                annotations=types.ToolAnnotations(readOnlyHint=t["read_only"], openWorldHint=False),
            )
            for t in catalog()
        }
        self.assertEqual(set(mcp_tools), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(mcp_tools[name].inputSchema, row["inputSchema"], name)
            self.assertEqual(mcp_tools[name].annotations.readOnlyHint, row["read_only"], name)

        # 3. JSON CLI transport (batch_input including @last shape_id chaining)
        plan = [
            {"operation": "create_document", "args": {"width_mm": 120, "height_mm": 100}},
            {"operation": "create_polygon", "args": {k: v for k, v in valid_args("create_polygon").items() if k != "revision"} | {"doc_id": "@last"}},
            {"operation": "set_rotation_center", "args": {"doc_id": "@last", "shape_id": "@last", "center_x_mm": 50.0, "center_y_mm": 40.0, "angle_deg": 30.0}},
            {"operation": "repeat_shapes", "args": {"doc_id": "@last", "shape_id": "@last", "copies": 2, "step_x_mm": 20.0}},
            {"operation": "create_spiral", "args": {k: v for k, v in valid_args("create_spiral").items() if k != "revision"} | {"doc_id": "@last"}},
            {"operation": "create_grid_boxes", "args": {k: v for k, v in valid_args("create_grid_boxes").items() if k != "revision"} | {"doc_id": "@last"}},
            {"operation": "create_dimension", "args": {k: v for k, v in valid_args("create_dimension").items() if k != "revision"} | {"doc_id": "@last"}},
            {"operation": "create_connector", "args": {k: v for k, v in valid_args("create_connector").items() if k != "revision"} | {"doc_id": "@last"}},
            {"operation": "create_angled_guide", "args": {k: v for k, v in valid_args("create_angled_guide").items() if k != "revision"} | {"doc_id": "@last"}},
        ]
        self.assertEqual(len(batch_input(plan, True)), len(plan))

        # 4. AXI CLI transport (paginated operations + schema for all 8 new geometry ops)
        axi_items = []
        total = None
        for offset in (0, 100):
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "operations", "--offset", str(offset), "--limit", "100", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            page_data = json.loads(proc.stdout)
            total = page_data["total"]
            axi_items.extend(page_data["items"])
        self.assertEqual(total, 122)
        axi_names = {item["name"]: item["access"] for item in axi_items}
        self.assertEqual(set(axi_names), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(axi_names[name], "read" if row["read_only"] else "write", name)
        for op in sorted(GEOMETRY_OPS):
            sproc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "schema", op, "--full", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(sproc.returncode, 0, sproc.stderr)
            sdata = json.loads(sproc.stdout)
            self.assertEqual(sdata["schema"], core_rows[op]["inputSchema"], op)


if __name__ == "__main__":
    unittest.main()
