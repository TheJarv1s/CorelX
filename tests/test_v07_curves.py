"""Offline schema, guard, mock-COM, and 4-transport parity tests for v0.7.0 curve operations."""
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

from corelx import vectors
from corelx.__main__ import batch_input
from corelx.advanced import HANDLERS
from corelx.catalog import catalog
from corelx.draw import MM
from corelx.jobs import Jobs
from corelx.model import CURVE_MODELS, Fault, MODELS, READ, validate
from corelx.rest import application
from corelx.service import Service
from corelx.worker import LONG_OPERATIONS, Ticket

ROOT = Path(__file__).resolve().parents[1]
DOC = {"doc_id": "a" * 32, "revision": 0}
CURVE_OPS = {
    "reverse_curve",
    "join_subpaths",
    "reduce_nodes_copy",
    "remove_overlaps_copy",
    "insert_curve_node",
    "set_bezier_handles",
    "round_curve_corners",
    "create_boundary_copy",
}


def valid_args(op):
    base = {**DOC, "shape_id": 7}
    return {
        "reverse_curve": base,
        "join_subpaths": {**base, "tolerance_mm": 0.2, "allow_reversals": True},
        "reduce_nodes_copy": {**base, "amount": 25.0, "max_deviation_mm": 0.5},
        "remove_overlaps_copy": base,
        "insert_curve_node": {**base, "segment_index": 1, "offset": 0.5, "offset_type": "relative"},
        "set_bezier_handles": {**base, "segment_index": 1, "start_handle": {"x_mm": 10.0, "y_mm": 12.0}},
        "round_curve_corners": {**base, "mode": "fillet", "radius_mm": 2.0},
        "create_boundary_copy": {**base, "place_on_top": True},
    }[op]


class CurveSchemaTests(unittest.TestCase):
    def test_exact_eight_operations_registered_as_write(self):
        self.assertEqual(set(CURVE_MODELS), CURVE_OPS)
        self.assertTrue(CURVE_OPS <= set(MODELS))
        self.assertTrue(CURVE_OPS <= set(HANDLERS))
        self.assertTrue(CURVE_OPS <= LONG_OPERATIONS)
        self.assertTrue(CURVE_OPS.isdisjoint(READ))
        for op, model in CURVE_MODELS.items():
            schema = model.model_json_schema()
            self.assertFalse(schema["additionalProperties"], op)
            self.assertTrue({"doc_id", "revision"} <= set(schema["required"]), op)

    def test_positive_cases(self):
        for op in CURVE_OPS:
            parsed = CURVE_MODELS[op].model_validate(valid_args(op))
            self.assertIsNotNone(parsed)
        # Additional valid variants
        CURVE_MODELS["reverse_curve"].model_validate({**DOC, "shape_id": 1, "subpath_index": 2})
        CURVE_MODELS["reduce_nodes_copy"].model_validate({**DOC, "shape_id": 1})
        CURVE_MODELS["insert_curve_node"].model_validate({
            **DOC, "shape_id": 1, "subpath_index": 1, "offset": 5.0, "offset_type": "absolute",
        })
        CURVE_MODELS["insert_curve_node"].model_validate({
            **DOC, "shape_id": 1, "subpath_index": 1, "segment_index": 2, "offset": 0.25, "offset_type": "param",
        })
        CURVE_MODELS["set_bezier_handles"].model_validate({
            **DOC, "shape_id": 1, "segment_index": 1, "start_node_type": "smooth", "end_node_type": "cusp",
        })
        CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 1, "mode": "scallop", "radius_mm": 1.5, "node_indices": [1, 3],
        })
        CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 1, "mode": "chamfer", "distance_a_mm": 2.0,
        })
        CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 1, "mode": "chamfer", "distance_a_mm": 2.0, "distance_b_mm": 3.0,
        })
        CURVE_MODELS["create_boundary_copy"].model_validate({
            **DOC, "shape_ids": [1, 2, 3], "offset_x_mm": 10.0, "offset_y_mm": -5.0, "place_on_top": False,
        })

    def test_negative_cases_nan_bounds_indices_and_combinations(self):
        bad_cases = [
            # reverse_curve
            ("reverse_curve", {**DOC, "shape_id": 1, "subpath_index": 0}),
            ("reverse_curve", {**DOC, "shape_id": 1, "subpath_index": -1}),
            ("reverse_curve", {**DOC, "shape_id": 1, "extra": True}),
            # join_subpaths
            ("join_subpaths", {**DOC, "shape_id": 1, "tolerance_mm": -0.1}),
            ("join_subpaths", {**DOC, "shape_id": 1, "tolerance_mm": float("nan")}),
            ("join_subpaths", {**DOC, "shape_id": 1, "tolerance_mm": float("inf")}),
            ("join_subpaths", {**DOC, "shape_id": 1, "allow_reversals": 1}),
            # reduce_nodes_copy
            ("reduce_nodes_copy", {**DOC, "shape_id": 1, "amount": -1.0}),
            ("reduce_nodes_copy", {**DOC, "shape_id": 1, "amount": 101.0}),
            ("reduce_nodes_copy", {**DOC, "shape_id": 1, "amount": float("nan")}),
            ("reduce_nodes_copy", {**DOC, "shape_id": 1, "max_deviation_mm": 0.0}),
            ("reduce_nodes_copy", {**DOC, "shape_id": 1, "max_deviation_mm": -0.5}),
            ("reduce_nodes_copy", {**DOC, "shape_id": 1, "max_deviation_mm": float("inf")}),
            # remove_overlaps_copy
            ("remove_overlaps_copy", {**DOC, "shape_id": 0}),
            ("remove_overlaps_copy", {**DOC, "shape_id": 1, "in_place": True}),
            # insert_curve_node
            ("insert_curve_node", {**DOC, "shape_id": 1, "offset": 0.5}),  # missing target
            ("insert_curve_node", {**DOC, "shape_id": 1, "segment_index": 0, "offset": 0.5}),
            ("insert_curve_node", {**DOC, "shape_id": 1, "subpath_index": 0, "offset": 0.5}),
            ("insert_curve_node", {**DOC, "shape_id": 1, "segment_index": 1, "offset": 0.0, "offset_type": "relative"}),
            ("insert_curve_node", {**DOC, "shape_id": 1, "segment_index": 1, "offset": 1.0, "offset_type": "relative"}),
            ("insert_curve_node", {**DOC, "shape_id": 1, "segment_index": 1, "offset": 1.2, "offset_type": "param"}),
            ("insert_curve_node", {**DOC, "shape_id": 1, "segment_index": 1, "offset": 0.0, "offset_type": "absolute"}),
            ("insert_curve_node", {**DOC, "shape_id": 1, "segment_index": 1, "offset": float("nan"), "offset_type": "absolute"}),
            # set_bezier_handles
            ("set_bezier_handles", {**DOC, "shape_id": 1, "segment_index": 1}),  # no changes
            ("set_bezier_handles", {**DOC, "shape_id": 1, "segment_index": 0, "start_node_type": "cusp"}),
            ("set_bezier_handles", {**DOC, "shape_id": 1, "segment_index": 1, "subpath_index": 0, "start_node_type": "cusp"}),
            ("set_bezier_handles", {**DOC, "shape_id": 1, "segment_index": 1, "start_handle": {"x_mm": float("nan"), "y_mm": 1.0}}),
            # round_curve_corners
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet"}),  # missing radius
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet", "radius_mm": 0.0}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet", "radius_mm": float("nan")}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet", "radius_mm": 2.0, "distance_a_mm": 1.0}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "scallop", "distance_a_mm": 1.0}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "chamfer"}),  # missing distance_a_mm
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "chamfer", "distance_a_mm": 0.0}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "chamfer", "distance_a_mm": 2.0, "radius_mm": 1.0}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet", "radius_mm": 2.0, "node_indices": []}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet", "radius_mm": 2.0, "node_indices": [0]}),
            ("round_curve_corners", {**DOC, "shape_id": 1, "mode": "fillet", "radius_mm": 2.0, "node_indices": [1, 1]}),
            # create_boundary_copy
            ("create_boundary_copy", {**DOC}),  # neither shape_id nor shape_ids
            ("create_boundary_copy", {**DOC, "shape_id": 1, "shape_ids": [1, 2]}),  # both
            ("create_boundary_copy", {**DOC, "shape_ids": []}),
            ("create_boundary_copy", {**DOC, "shape_ids": [2, 2]}),  # duplicate
            ("create_boundary_copy", {**DOC, "shape_id": 1, "delete_source": True}),  # forbidden
            ("create_boundary_copy", {**DOC, "shape_id": 1, "offset_x_mm": float("nan")}),
        ]
        for op, payload in bad_cases:
            with self.subTest(op=op, payload=payload):
                with self.assertRaises(ValidationError):
                    CURVE_MODELS[op].model_validate(payload)


class CurveGuardTests(unittest.TestCase):
    def test_read_only_unauthorized_and_stale_revision(self):
        with tempfile.TemporaryDirectory() as root:
            # 1. Read-only mode rejects all 8 operations before touching COM.
            for op in CURVE_OPS:
                with self.assertRaises(Fault) as ctx:
                    validate(op, valid_args(op), write=False)
                self.assertEqual(ctx.exception.code, "READ_ONLY", op)

            # 2. Unauthorized handle -> NOT_OWNED.
            draw = Mock()
            s = Service(factory=Mock(return_value=draw), root=root, write=True)
            for op in CURVE_OPS:
                with self.assertRaises(Fault) as ctx:
                    s.execute(op, valid_args(op))
                self.assertEqual(ctx.exception.code, "NOT_OWNED", op)

            # 3. Stale revision -> STALE.
            doc_info = s.execute("create_document", {"width_mm": 80, "height_mm": 60})
            for op in CURVE_OPS:
                stale_payload = {**valid_args(op), "doc_id": doc_info["doc_id"], "revision": 1}
                with self.assertRaises(Fault) as ctx:
                    s.execute(op, stale_payload)
                self.assertEqual(ctx.exception.code, "STALE", op)


class _FakeCollection:
    def __init__(self, values):
        self._values = list(values)

    @property
    def Count(self):
        return len(self._values)

    def Item(self, index):
        return self._values[index - 1]


def _make_line_segment(x0, y0, x1, y1):
    return SimpleNamespace(
        Type=0,
        StartNode=SimpleNamespace(PositionX=x0, PositionY=y0),
        EndNode=SimpleNamespace(PositionX=x1, PositionY=y1),
    )


def _make_curve_shape(sid, segments, *, z_order=2, layer_name="Layer 1", ole_id=None):
    curve = SimpleNamespace(
        Nodes=_FakeCollection([object()] * (len(segments) + 1)),
        SubPaths=_FakeCollection([SimpleNamespace(Closed=True, IsClockwise=True, Nodes=_FakeCollection([object()] * 3))]),
        Segments=_FakeCollection(segments),
        Closed=True,
        Length=40.0,
        Area=100.0,
    )
    return SimpleNamespace(
        _oleobj_=ole_id or f"shape-{sid}",
        StaticID=sid,
        Type=3,
        Name="Orig",
        LeftX=10.0,
        TopY=90.0,
        SizeWidth=10.0,
        SizeHeight=10.0,
        ZOrder=z_order,
        Locked=False,
        PowerClip=None,
        Effects=SimpleNamespace(Count=0),
        Layer=SimpleNamespace(Name=layer_name, Master=False, IsSpecialLayer=False, Visible=True, Editable=True),
        Curve=curve,
    )


class CurveLogicAndMockComTests(unittest.TestCase):
    def test_curve_max_deviation_mm(self):
        square = [
            ("line", (0.0, 0.0), (10.0, 0.0)),
            ("line", (10.0, 0.0), (10.0, 10.0)),
            ("line", (10.0, 10.0), (0.0, 10.0)),
            ("line", (0.0, 10.0), (0.0, 0.0)),
        ]
        self.assertAlmostEqual(vectors.curve_max_deviation_mm(square, square), 0.0, places=6)
        shifted = [
            ("line", (0.0, 0.5), (10.0, 0.5)),
            ("line", (10.0, 0.5), (10.0, 10.0)),
            ("line", (10.0, 10.0), (0.0, 10.0)),
            ("line", (0.0, 10.0), (0.0, 0.5)),
        ]
        self.assertAlmostEqual(vectors.curve_max_deviation_mm(square, shifted), 0.5, places=3)

    def test_reduce_nodes_copy_uses_zero_duplicate_offset_and_fails_closed_on_deviation(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0, Shapes=_FakeCollection([]))
        doc = SimpleNamespace(Unit=MM, ActivePage=page, Dirty=False)
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90), _make_line_segment(20, 90, 20, 80)])
        dup = _make_curve_shape(11, [_make_line_segment(10, 88, 20, 88), _make_line_segment(20, 88, 20, 80)])
        dup.Delete = Mock()
        dup.Curve.AutoReduceNodes = Mock()

        def _duplicate(dx, dy):
            doc.Dirty = True
            return dup

        src.Duplicate = Mock(side_effect=_duplicate)
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        args = CURVE_MODELS["reduce_nodes_copy"].model_validate({**DOC, "shape_id": 10, "max_deviation_mm": 0.5})
        with patch.object(vectors, "shape", return_value=src), patch.object(vectors, "room"):
            with self.assertRaises(Fault) as failed:
                vectors.reduce_nodes_copy(ctx, args)
        self.assertEqual(failed.exception.code, "DEVIATION")
        src.Duplicate.assert_called_once_with(0.0, 0.0)
        dup.Curve.AutoReduceNodes.assert_called_once_with(-1.0, False)
        dup.Delete.assert_called_once()
        self.assertFalse(doc.Dirty)

    def test_rollback_preserves_prior_dirty_flag(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0, Shapes=_FakeCollection([]))
        doc = SimpleNamespace(Unit=MM, ActivePage=page, Dirty=True)
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90), _make_line_segment(20, 90, 20, 80)])
        dup = _make_curve_shape(11, [_make_line_segment(10, 88, 20, 88), _make_line_segment(20, 88, 20, 80)])
        dup.Delete = Mock()
        dup.Curve.AutoReduceNodes = Mock()
        src.Duplicate = Mock(return_value=dup)
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        args = CURVE_MODELS["reduce_nodes_copy"].model_validate({**DOC, "shape_id": 10, "max_deviation_mm": 0.5})
        with patch.object(vectors, "shape", return_value=src), patch.object(vectors, "room"):
            with self.assertRaises(Fault) as failed:
                vectors.reduce_nodes_copy(ctx, args)
        self.assertEqual(failed.exception.code, "DEVIATION")
        dup.Delete.assert_called_once()
        self.assertTrue(doc.Dirty)

    def test_remove_overlaps_copy_deletes_duplicate_on_empty_result(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0, Shapes=_FakeCollection([]))
        doc = SimpleNamespace(Unit=MM, ActivePage=page)
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90)])
        dup = _make_curve_shape(11, [_make_line_segment(10, 90, 20, 90)])
        dup.Delete = Mock()
        dup.Curve.RemoveOverlaps = Mock(return_value=None)
        src.Duplicate = Mock(return_value=dup)
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        args = CURVE_MODELS["remove_overlaps_copy"].model_validate({**DOC, "shape_id": 10})
        with patch.object(vectors, "shape", return_value=src), patch.object(vectors, "room"):
            with self.assertRaises(Fault) as failed:
                vectors.remove_overlaps_copy(ctx, args)
        self.assertEqual(failed.exception.code, "EMPTY_RESULT")
        src.Duplicate.assert_called_once_with(0.0, 0.0)
        dup.Delete.assert_called_once()

    def test_round_curve_corners_checks_node_bool_return_and_noop_oversized_radius(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0)
        doc = SimpleNamespace(Unit=MM, ActivePage=page, Dirty=False)
        n1, n2 = SimpleNamespace(Fillet=Mock(return_value=False)), SimpleNamespace(Fillet=Mock(return_value=True))
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90)])
        src.Curve.Nodes = _FakeCollection([n1, n2])
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        # First node False -> recoverable GEOMETRY fault, clean Dirty flag restored
        args = CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 10, "mode": "fillet", "radius_mm": 2.0, "node_indices": [1],
        })
        with patch.object(vectors, "shape", return_value=src):
            with self.assertRaises(Fault) as failed:
                vectors.round_curve_corners(ctx, args)
        self.assertEqual(failed.exception.code, "GEOMETRY")
        self.assertFalse(doc.Dirty)
        # Corel v26 regression: oversized radius returns True with no geometry change -> GEOMETRY fault
        n1.Fillet.return_value = True
        with patch.object(vectors, "shape", return_value=src):
            with self.assertRaises(Fault) as noop_failed:
                vectors.round_curve_corners(ctx, args)
        self.assertEqual(noop_failed.exception.code, "GEOMETRY")
        # Whole-curve oversized radius no-op -> GEOMETRY fault
        src.Fillet = Mock()
        whole_args = CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 10, "mode": "fillet", "radius_mm": 500.0,
        })
        with patch.object(vectors, "shape", return_value=src):
            with self.assertRaises(Fault) as whole_failed:
                vectors.round_curve_corners(ctx, whole_args)
        self.assertEqual(whole_failed.exception.code, "GEOMETRY")
        # Second node (index 1, processed after index 2 in descending order) False -> MUTATION_UNCERTAIN
        def _mutate_curve(*_):
            src.Curve.Length -= 1.5
            return True
        n2.Fillet.side_effect = _mutate_curve
        n1.Fillet.return_value = False
        args2 = CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 10, "mode": "fillet", "radius_mm": 2.0, "node_indices": [1, 2],
        })
        with patch.object(vectors, "shape", return_value=src):
            with self.assertRaises(Fault) as failed2:
                vectors.round_curve_corners(ctx, args2)
        self.assertEqual(failed2.exception.code, "MUTATION_UNCERTAIN")

    def test_round_curve_corners_processes_node_indices_descending(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0)
        doc = SimpleNamespace(Unit=MM, ActivePage=page)
        order = []
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90)])

        def _make_node(idx):
            def _fillet(*_):
                order.append(idx)
                src.Curve.Length -= 1.0
                return True
            return SimpleNamespace(Fillet=Mock(side_effect=_fillet))

        src.Curve.Nodes = _FakeCollection([_make_node(i) for i in range(1, 5)])
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        args = CURVE_MODELS["round_curve_corners"].model_validate({
            **DOC, "shape_id": 10, "mode": "fillet", "radius_mm": 2.0, "node_indices": [2, 4, 3],
        })
        with patch.object(vectors, "shape", return_value=src):
            vectors.round_curve_corners(ctx, args)
        self.assertEqual(order, [4, 3, 2])

    def test_create_boundary_copy_hardcodes_delete_source_false_and_checks_place_on_top(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0, Shapes=_FakeCollection([]))
        doc = SimpleNamespace(Unit=MM, ActivePage=page)
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90)], z_order=2)
        boundary = _make_curve_shape(20, [_make_line_segment(10, 90, 20, 90)], z_order=3)  # below src!
        boundary.Delete = Mock()
        src.CreateBoundary = Mock(return_value=boundary)
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        args = CURVE_MODELS["create_boundary_copy"].model_validate({
            **DOC, "shape_id": 10, "offset_x_mm": 5.0, "offset_y_mm": 3.0, "place_on_top": True,
        })
        with patch.object(vectors, "shape", return_value=src), patch.object(vectors, "room"):
            with self.assertRaises(Fault) as failed:
                vectors.create_boundary_copy(ctx, args)
        self.assertEqual(failed.exception.code, "VERIFY")
        src.CreateBoundary.assert_called_once_with(0.0, 0.0, True, False)
        boundary.Delete.assert_called_once()

    def test_create_boundary_copy_applies_offset_via_move_y_downward(self):
        page = SimpleNamespace(LeftX=0.0, TopY=100.0, SizeWidth=100.0, SizeHeight=100.0, Shapes=_FakeCollection([]))
        doc = SimpleNamespace(Unit=MM, ActivePage=page)
        src = _make_curve_shape(10, [_make_line_segment(10, 90, 20, 90)], z_order=2)
        boundary = _make_curve_shape(20, [_make_line_segment(10, 90, 20, 90)], z_order=1)
        boundary.Move = Mock()
        src.CreateBoundary = Mock(return_value=boundary)
        ctx = SimpleNamespace(doc=doc, app=SimpleNamespace())
        args = CURVE_MODELS["create_boundary_copy"].model_validate({
            **DOC, "shape_id": 10, "offset_x_mm": 5.0, "offset_y_mm": 7.0, "place_on_top": True,
        })
        with patch.object(vectors, "shape", return_value=src), patch.object(vectors, "room"):
            res = vectors.create_boundary_copy(ctx, args)
        self.assertEqual(res["shape_id"], 20)
        src.CreateBoundary.assert_called_once_with(0.0, 0.0, True, False)
        boundary.Move.assert_called_once_with(5.0, -7.0)


class FourTransportParityTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_98_operations_match_across_mcp_http_json_cli_and_axi(self):
        core_rows = {op["name"]: op for op in catalog()}
        self.assertEqual(len(core_rows), 114)
        self.assertEqual(len(MODELS), 114)
        self.assertTrue(CURVE_OPS <= set(core_rows))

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

        # 2. MCP transport (corelx.mcp_server uses catalog() directly)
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

        # 3. JSON CLI transport (batch_input validates against MODELS)
        create = {"operation": "create_document", "args": {"width_mm": 100, "height_mm": 80}}
        path = {"operation": "create_path", "args": {
            "doc_id": "@last", "start": {"x_mm": 10, "y_mm": 10},
            "segments": [{"end": {"x_mm": 40, "y_mm": 10}}, {"end": {"x_mm": 40, "y_mm": 40}}],
            "closed": True,
        }}
        curve_steps = [
            {"operation": op, "args": {k: v for k, v in valid_args(op).items() if k != "revision"} | {"doc_id": "@last"}}
            for op in sorted(CURVE_OPS)
        ]
        self.assertEqual(len(batch_input([create, path, *curve_steps], True)), 10)

        # 4. AXI CLI transport (operations + schema for all 8 new curve ops)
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
        self.assertEqual(total, 114)
        axi_names = {item["name"]: item["access"] for item in axi_items}
        self.assertEqual(set(axi_names), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(axi_names[name], "read" if row["read_only"] else "write", name)
        for op in sorted(CURVE_OPS):
            sproc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "schema", op, "--full", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(sproc.returncode, 0, sproc.stderr)
            sdata = json.loads(sproc.stdout)
            self.assertEqual(sdata["schema"], core_rows[op]["inputSchema"], op)


if __name__ == "__main__":
    unittest.main()
