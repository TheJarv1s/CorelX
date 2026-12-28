"""Live CorelDRAW v26 verification for the 8 v0.7.0 curve & laser-cutting operations.

Run strictly sequentially with exclusive CorelX COM access.
All outputs and artifacts are written under test-output/v0.7-curves/.
"""
from hashlib import sha256
import json
from math import hypot, isclose
from pathlib import Path
import shutil
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from corelx.draw import Draw, MM, bounds, items
from corelx.model import Fault
from corelx.service import Service

OUT_DIR = ROOT / "test-output" / "v0.7-curves"


def sha256_file(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def close_doc_quietly(doc):
    try:
        doc.Dirty = False
        doc.Close()
    except Exception:
        pass


def close_service(svc: Service):
    draw = svc.adapter
    try:
        for rec in reversed(list(svc.documents.values())):
            close_doc_quietly(rec.doc)
        svc.documents.clear()
        svc.adapter = None
    finally:
        if draw is not None:
            try:
                draw.lease.Close()
            except Exception:
                pass


def page_xy(page, x_mm, y_mm):
    return page.LeftX + x_mm, page.TopY - y_mm


def from_page_xy(page, x, y):
    return float(x - page.LeftX), float(page.TopY - y)


def node_coords_mm(page, curve_or_subpath):
    return [from_page_xy(page, n.PositionX, n.PositionY) for n in items(curve_or_subpath.Nodes, limit=4096)]


def make_poly_subpath(curve, page, pts, closed=True):
    sp = curve.CreateSubPath(*page_xy(page, pts[0][0], pts[0][1]))
    for x, y in pts[1:]:
        sp.AppendLineSegment(*page_xy(page, x, y))
    if closed:
        sp.Closed = True
    return sp


def set_stroke(app, shape_obj, width_mm, r, g, b):
    shape_obj.Outline.Width = width_mm
    shape_obj.Outline.Color.CopyAssign(app.CreateRGBColor(r, g, b))


def build_fixture(fixture_path: Path) -> Path:
    """Create a synthetic CDR fixture with all curve shapes needed for v0.7.0 tests."""
    draw = Draw("activate")
    app = draw.app
    doc = draw.create(220, 180)
    try:
        page = doc.ActivePage
        layer = doc.ActiveLayer

        # 1. Closed clockwise rectangle curve (10,10)-(50,40)
        c1 = app.CreateCurve(doc)
        make_poly_subpath(c1, page, [(10, 10), (50, 10), (50, 40), (10, 40)], closed=True)
        s_closed = layer.CreateCurve(c1)
        s_closed.Name = "closed_rect"
        set_stroke(app, s_closed, 0.5, 20, 40, 180)

        # 2. Open polyline curve (10,50)-(30,50)-(50,65)
        c2 = app.CreateCurve(doc)
        make_poly_subpath(c2, page, [(10, 50), (30, 50), (50, 65)], closed=False)
        s_open = layer.CreateCurve(c2)
        s_open.Name = "open_poly"
        set_stroke(app, s_open, 0.5, 180, 40, 20)

        # 3. Compound curve with hole (outer 60,10..110,50; inner hole 72,20..98,40)
        c3 = app.CreateCurve(doc)
        make_poly_subpath(c3, page, [(60, 10), (110, 10), (110, 50), (60, 50)], closed=True)
        make_poly_subpath(c3, page, [(72, 20), (72, 40), (98, 40), (98, 20)], closed=True)
        s_hole = layer.CreateCurve(c3)
        s_hole.Name = "compound_hole"
        s_hole.Fill.ApplyUniformFill(app.CreateRGBColor(40, 150, 90))
        set_stroke(app, s_hole, 0.4, 10, 10, 10)

        # 4. Multi-subpath open curve with small gap (0.4 mm) and reversed direction
        c4 = app.CreateCurve(doc)
        make_poly_subpath(c4, page, [(60, 60), (80, 60)], closed=False)
        # Reversed second segment starting at (100, 60) and ending at (80.4, 60) -> 0.4 mm gap
        make_poly_subpath(c4, page, [(100, 60), (80.4, 60)], closed=False)
        s_join_near = layer.CreateCurve(c4)
        s_join_near.Name = "join_near"
        set_stroke(app, s_join_near, 0.4, 0, 0, 0)

        # 5. Multi-subpath open curve with large gap (5.0 mm)
        c5 = app.CreateCurve(doc)
        make_poly_subpath(c5, page, [(60, 72), (80, 72)], closed=False)
        make_poly_subpath(c5, page, [(85, 72), (105, 72)], closed=False)
        s_join_far = layer.CreateCurve(c5)
        s_join_far.Name = "join_far"
        set_stroke(app, s_join_far, 0.4, 0, 0, 0)

        # 6. Dense compound curve with hole for reduce_nodes_copy (outer has many collinear + wavy nodes)
        c6 = app.CreateCurve(doc)
        outer_pts = []
        # Top edge with 12 intermediate points (slightly wavy by 0.15 mm)
        for i in range(13):
            x = 120 + i * (48 / 12)
            y = 10 + (0.15 if i % 2 == 1 and 0 < i < 12 else 0.0)
            outer_pts.append((x, y))
        for i in range(1, 9):
            x = 168 + (0.15 if i % 2 == 1 and i < 8 else 0.0)
            y = 10 + i * (36 / 8)
            outer_pts.append((x, y))
        for i in range(1, 13):
            x = 168 - i * (48 / 12)
            y = 46 - (0.15 if i % 2 == 1 and i < 12 else 0.0)
            outer_pts.append((x, y))
        for i in range(1, 8):
            x = 120 - (0.15 if i % 2 == 1 else 0.0)
            y = 46 - i * (36 / 8)
            outer_pts.append((x, y))
        make_poly_subpath(c6, page, outer_pts, closed=True)
        make_poly_subpath(c6, page, [(134, 20), (134, 36), (154, 36), (154, 20)], closed=True)
        s_dense = layer.CreateCurve(c6)
        s_dense.Name = "dense_hole"
        s_dense.Fill.ApplyUniformFill(app.CreateRGBColor(220, 180, 40))
        set_stroke(app, s_dense, 0.3, 30, 30, 30)

        # 7. Self-intersecting bowtie curve (1 subpath, 4 nodes) -> RemoveOverlaps splits at crossing into 2 subpaths
        c7 = app.CreateCurve(doc)
        make_poly_subpath(c7, page, [(120, 60), (160, 85), (160, 60), (120, 85)], closed=True)
        s_overlap = layer.CreateCurve(c7)
        s_overlap.Name = "overlap_curve"
        s_overlap.Fill.ApplyUniformFill(app.CreateRGBColor(100, 120, 210))
        set_stroke(app, s_overlap, 0.5, 200, 20, 20)

        # 8. Horizontal line + cubic Bezier curve for insert_curve_node and set_bezier_handles
        c8 = app.CreateCurve(doc)
        sp8_line = make_poly_subpath(c8, page, [(10, 95), (50, 95)], closed=False)
        sp8_bez = c8.CreateSubPath(*page_xy(page, 10, 115))
        # Cubic Bezier from (10,115) to (50,115) with handles at (12,95) and (18,95) -> non-uniform speed!
        sp8_bez.AppendCurveSegment2(
            *page_xy(page, 50, 115),
            *page_xy(page, 12, 95),
            *page_xy(page, 18, 95),
        )
        s_insert = layer.CreateCurve(c8)
        s_insert.Name = "insert_target"
        set_stroke(app, s_insert, 0.4, 0, 120, 120)

        # 9. Clean 3-segment polyline for set_bezier_handles (so middle nodes have both adjacent segments)
        c9 = app.CreateCurve(doc)
        make_poly_subpath(c9, page, [(60, 105), (90, 105), (120, 105), (150, 105)], closed=False)
        s_handles = layer.CreateCurve(c9)
        s_handles.Name = "handles_target"
        set_stroke(app, s_handles, 0.4, 140, 20, 140)

        # 10. Clean 40x30 rectangle curve for round_curve_corners (fillet, scallop, chamfer, multi-node)
        c10 = app.CreateCurve(doc)
        make_poly_subpath(c10, page, [(10, 130), (50, 130), (50, 160), (10, 160)], closed=True)
        s_round = layer.CreateCurve(c10)
        s_round.Name = "round_rect"
        set_stroke(app, s_round, 0.4, 40, 40, 40)

        # 11. Two overlapping shapes for create_boundary_copy
        b1 = layer.CreateRectangle2(page.LeftX + 70, page.TopY - 155, 30, 25)
        b1.Name = "bound_a"
        b1.Fill.ApplyUniformFill(app.CreateRGBColor(230, 100, 100))
        b2 = layer.CreateEllipse2(page.LeftX + 100, page.TopY - 142.5, 15, 12.5)
        b2.Name = "bound_b"
        b2.Fill.ApplyUniformFill(app.CreateRGBColor(100, 180, 230))

        doc.SaveAs(str(fixture_path), draw.cdr_options())
        assert fixture_path.is_file(), "Fixture CDR was not saved."
        return fixture_path
    finally:
        close_doc_quietly(doc)
        draw.lease.Close()


def run_checks():
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    fixture_path = OUT_DIR / "fixture.cdr"
    build_fixture(fixture_path)
    fixture_sha = sha256_file(fixture_path)

    report = {
        "fixture": str(fixture_path),
        "fixture_sha256": fixture_sha,
        "operations": {},
        "undo": {},
        "save_reopen": {},
        "ok": False,
    }

    svc = Service(write=True, activate=True, discard=True, root=OUT_DIR, cdr_file=fixture_path)
    try:
        health_before = svc.execute("health", {})
        initial_docs = health_before["documents"]
        report["health_before"] = health_before

        def open_fresh():
            res = svc.execute("open_template_copy", {"asset": "local-cdr"})
            state = {"doc_id": res["doc_id"], "revision": res["revision"]}
            tree = svc.execute("document_tree", state)
            ids = {s["name"]: s["shape_id"] for s in tree["pages"][0]["shapes"] if s.get("name")}
            rec = svc.documents[res["doc_id"]]
            return state, ids, rec

        def call_op(state, op, **kwargs):
            res = svc.execute(op, {**state, **kwargs})
            state["revision"] = res["revision"]
            return res

        def find_native(rec, sid):
            for s in items(rec.doc.ActivePage.Shapes):
                if s.StaticID == sid:
                    return s
            raise AssertionError(f"Native shape {sid} not found")

        def close_one(state):
            doc_id = state["doc_id"]
            rec = svc.documents.pop(doc_id)
            close_doc_quietly(rec.doc)

        # ------------------------------------------------------------------
        # 1. reverse_curve
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            # 1a. Closed curve
            sid_c = ids["closed_rect"]
            native_c = find_native(rec, sid_c)
            len_before = float(native_c.Curve.Length)
            bbox_before = list(bounds(page, native_c))
            cw_before = bool(native_c.Curve.SubPaths.Item(1).IsClockwise)
            nodes_before = node_coords_mm(page, native_c.Curve.SubPaths.Item(1))

            r_closed = call_op(state, "reverse_curve", shape_id=sid_c)
            cw_after = bool(native_c.Curve.SubPaths.Item(1).IsClockwise)
            len_after = float(native_c.Curve.Length)
            bbox_after = list(bounds(page, native_c))
            nodes_after = node_coords_mm(page, native_c.Curve.SubPaths.Item(1))

            assert cw_after != cw_before, (cw_before, cw_after)
            assert r_closed["clockwise_before"] == [cw_before]
            assert r_closed["clockwise_after"] == [cw_after]
            assert isclose(len_before, len_after, abs_tol=0.01), (len_before, len_after)
            assert all(isclose(a, b, abs_tol=0.02) for a, b in zip(bbox_before, bbox_after)), (bbox_before, bbox_after)
            # Reversed closed subpath keeps same start node or reverses intermediate order
            assert nodes_after != nodes_before, (nodes_before, nodes_after)

            # 1b. Open curve
            sid_o = ids["open_poly"]
            native_o = find_native(rec, sid_o)
            open_nodes_before = node_coords_mm(page, native_o.Curve.SubPaths.Item(1))
            open_len_before = float(native_o.Curve.Length)
            r_open = call_op(state, "reverse_curve", shape_id=sid_o)
            open_nodes_after = node_coords_mm(page, native_o.Curve.SubPaths.Item(1))
            assert r_open["clockwise_before"] == [None] and r_open["clockwise_after"] == [None]
            assert isclose(open_len_before, float(native_o.Curve.Length), abs_tol=0.01)
            for (x1, y1), (x2, y2) in zip(reversed(open_nodes_before), open_nodes_after):
                assert isclose(x1, x2, abs_tol=0.02) and isclose(y1, y2, abs_tol=0.02), (open_nodes_before, open_nodes_after)

            # 1c. Single subpath on compound curve with hole
            sid_h = ids["compound_hole"]
            native_h = find_native(rec, sid_h)
            sp1_cw_before = bool(native_h.Curve.SubPaths.Item(1).IsClockwise)
            sp2_cw_before = bool(native_h.Curve.SubPaths.Item(2).IsClockwise)
            r_sub = call_op(state, "reverse_curve", shape_id=sid_h, subpath_index=2)
            assert bool(native_h.Curve.SubPaths.Item(1).IsClockwise) == sp1_cw_before
            assert bool(native_h.Curve.SubPaths.Item(2).IsClockwise) != sp2_cw_before
            assert r_sub["clockwise_before"] == sp2_cw_before and r_sub["clockwise_after"] == (not sp2_cw_before)

            # Undo check on subpath reverse
            rec.doc.Undo()
            assert bool(native_h.Curve.SubPaths.Item(2).IsClockwise) == sp2_cw_before
            report["undo"]["reverse_curve"] = "PASS"
            report["operations"]["reverse_curve"] = {
                "status": "PASS",
                "closed_cw": [cw_before, cw_after],
                "open_reversed": True,
                "subpath_isolated": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 2. join_subpaths
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            # 2a. Gap 0.4 mm with tolerance 1.0 mm -> joins into 1 subpath
            sid_near = ids["join_near"]
            r_near = call_op(state, "join_subpaths", shape_id=sid_near, tolerance_mm=1.0, allow_reversals=True)
            assert r_near["subpaths_before"] == 2 and r_near["subpaths_after"] == 1, r_near

            # 2b. Gap 5.0 mm with tolerance 1.0 mm -> does NOT join (stays 2 subpaths)
            sid_far = ids["join_far"]
            r_far = call_op(state, "join_subpaths", shape_id=sid_far, tolerance_mm=1.0, allow_reversals=True)
            assert r_far["subpaths_before"] == 2 and r_far["subpaths_after"] == 2, r_far

            # Undo check on join_near (undo far first, then near)
            native_near = find_native(rec, sid_near)
            rec.doc.Undo()
            rec.doc.Undo()
            assert native_near.Curve.SubPaths.Count == 2
            report["undo"]["join_subpaths"] = "PASS"
            report["operations"]["join_subpaths"] = {
                "status": "PASS",
                "within_tol_subpaths": [r_near["subpaths_before"], r_near["subpaths_after"]],
                "beyond_tol_subpaths": [r_far["subpaths_before"], r_far["subpaths_after"]],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 3. reduce_nodes_copy
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_dense = ids["dense_hole"]
            native_src = find_native(rec, sid_dense)
            src_nodes_before = native_src.Curve.Nodes.Count
            shapes_before = page.Shapes.Count

            # 3a. Forced DEVIATION failure with very tight limit
            deviation_rejected = False
            try:
                call_op(state, "reduce_nodes_copy", shape_id=sid_dense, amount=100.0, max_deviation_mm=0.001)
            except Fault as exc:
                assert exc.code == "DEVIATION", f"Expected DEVIATION, got {exc.code}: {exc}"
                deviation_rejected = True
            assert deviation_rejected, "Expected DEVIATION fault on tight max_deviation_mm"
            assert page.Shapes.Count == shapes_before, (page.Shapes.Count, shapes_before)

            # 3b. Successful reduction on copy
            r_red = call_op(state, "reduce_nodes_copy", shape_id=sid_dense, amount=50.0, max_deviation_mm=2.0)
            assert r_red["shape_id"] != sid_dense
            assert r_red["nodes_after"] < r_red["nodes_before"], r_red
            assert native_src.Curve.Nodes.Count == src_nodes_before  # source intact
            native_copy = find_native(rec, r_red["shape_id"])
            assert native_copy.Curve.SubPaths.Count == 2, "Hole subpath was lost!"
            assert page.Shapes.Count == shapes_before + 1

            # Undo check
            rec.doc.Undo()
            assert page.Shapes.Count == shapes_before
            report["undo"]["reduce_nodes_copy"] = "PASS"
            report["operations"]["reduce_nodes_copy"] = {
                "status": "PASS",
                "nodes": [r_red["nodes_before"], r_red["nodes_after"]],
                "max_deviation_mm": round(r_red["max_deviation_mm"], 5),
                "hole_preserved": True,
                "deviation_fail_closed": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 4. remove_overlaps_copy
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            # 4a. Real overlap curve
            sid_ov = ids["overlap_curve"]
            native_ov = find_native(rec, sid_ov)
            ov_len_before = float(native_ov.Curve.Length)
            ov_fill_before = (
                native_ov.Fill.UniformColor.RGBRed,
                native_ov.Fill.UniformColor.RGBGreen,
                native_ov.Fill.UniformColor.RGBBlue,
            )
            ov_out_width_before = float(native_ov.Outline.Width)
            shapes_before = page.Shapes.Count

            r_ov = call_op(state, "remove_overlaps_copy", shape_id=sid_ov)
            assert r_ov["shape_id"] != sid_ov
            assert r_ov["subpaths_before"] == 1 and r_ov["subpaths_after"] == 2, r_ov
            assert r_ov["nodes_before"] == 4 and r_ov["nodes_after"] > 4, r_ov
            assert native_ov.Curve.SubPaths.Count == 1 and native_ov.Curve.Nodes.Count == 4  # source intact
            assert isclose(float(native_ov.Curve.Length), ov_len_before, abs_tol=0.01)  # source intact
            copy_ov = find_native(rec, r_ov["shape_id"])
            copy_fill = (
                copy_ov.Fill.UniformColor.RGBRed,
                copy_ov.Fill.UniformColor.RGBGreen,
                copy_ov.Fill.UniformColor.RGBBlue,
            )
            assert copy_fill == ov_fill_before, (copy_fill, ov_fill_before)
            assert isclose(float(copy_ov.Outline.Width), ov_out_width_before, abs_tol=0.01)

            # 4b. Compound curve with hole
            sid_hole = ids["compound_hole"]
            native_hole = find_native(rec, sid_hole)
            r_hole = call_op(state, "remove_overlaps_copy", shape_id=sid_hole)
            copy_hole = find_native(rec, r_hole["shape_id"])
            assert copy_hole.Curve.SubPaths.Count == 2, "Hole subpath lost in remove_overlaps_copy"
            assert native_hole.Curve.SubPaths.Count == 2

            # Undo check (undo 4b, then 4a)
            rec.doc.Undo()
            rec.doc.Undo()
            assert page.Shapes.Count == shapes_before
            report["undo"]["remove_overlaps_copy"] = "PASS"
            report["operations"]["remove_overlaps_copy"] = {
                "status": "PASS",
                "overlap_length_mm": [round(r_ov["length_before_mm"], 2), round(r_ov["length_after_mm"], 2)],
                "styles_preserved": True,
                "hole_preserved": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 5. insert_curve_node
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_ins = ids["insert_target"]
            native_ins = find_native(rec, sid_ins)
            nodes_init = native_ins.Curve.Nodes.Count

            # 5a. absolute (mm) on subpath 1 (line from (10,95) to (50,95), length 40 mm) -> offset 10 mm => (20, 95)
            r_abs = call_op(state, "insert_curve_node", shape_id=sid_ins, subpath_index=1, segment_index=1,
                            offset=10.0, offset_type="absolute")
            assert isclose(r_abs["node_x_mm"], 20.0, abs_tol=0.05) and isclose(r_abs["node_y_mm"], 95.0, abs_tol=0.05), r_abs

            # 5b. relative on subpath 1, segment 2 (now (20,95) to (50,95), length 30 mm) -> 0.5 => (35, 95)
            r_rel = call_op(state, "insert_curve_node", shape_id=sid_ins, subpath_index=1, segment_index=2,
                            offset=0.5, offset_type="relative")
            assert isclose(r_rel["node_x_mm"], 35.0, abs_tol=0.05) and isclose(r_rel["node_y_mm"], 95.0, abs_tol=0.05), r_rel

            # 5c. param on subpath 2, segment 1 (cubic Bezier P0=(10,115), P1=(12,95), P2=(18,95), P3=(50,115))
            # At t=0.5: x = 0.125*10 + 0.375*12 + 0.375*18 + 0.125*50 = 1.25 + 4.5 + 6.75 + 6.25 = 18.75
            #           y = 0.125*115 + 0.375*95 + 0.375*95 + 0.125*115 = 100.0
            r_par = call_op(state, "insert_curve_node", shape_id=sid_ins, subpath_index=2, segment_index=1,
                            offset=0.5, offset_type="param")
            assert isclose(r_par["node_x_mm"], 18.75, abs_tol=0.1) and isclose(r_par["node_y_mm"], 100.0, abs_tol=0.1), r_par

            # Undo check
            rec.doc.Undo()
            rec.doc.Undo()
            rec.doc.Undo()
            assert native_ins.Curve.Nodes.Count == nodes_init
            report["undo"]["insert_curve_node"] = "PASS"
            report["operations"]["insert_curve_node"] = {
                "status": "PASS",
                "absolute_xy": [round(r_abs["node_x_mm"], 3), round(r_abs["node_y_mm"], 3)],
                "relative_xy": [round(r_rel["node_x_mm"], 3), round(r_rel["node_y_mm"], 3)],
                "param_xy": [round(r_par["node_x_mm"], 3), round(r_par["node_y_mm"], 3)],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 6. set_bezier_handles
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_h = ids["handles_target"]
            native_h = find_native(rec, sid_h)
            seg2 = native_h.Curve.Segments.Item(2)
            assert seg2.Type == 0, "Expected linear segment initially"

            # Convert segment 2 (from (90,105) to (120,105)) to cubic Bezier with cusp handles
            r_cusp = call_op(
                state, "set_bezier_handles", shape_id=sid_h, segment_index=2,
                start_handle={"x_mm": 95.0, "y_mm": 90.0},
                end_handle={"x_mm": 115.0, "y_mm": 120.0},
                start_node_type="cusp",
                end_node_type="cusp",
            )
            assert r_cusp["segment_type"] == 1
            assert isclose(r_cusp["start_handle_mm"][0], 95.0, abs_tol=0.02)
            assert isclose(r_cusp["start_handle_mm"][1], 90.0, abs_tol=0.02)
            assert isclose(r_cusp["end_handle_mm"][0], 115.0, abs_tol=0.02)
            assert isclose(r_cusp["end_handle_mm"][1], 120.0, abs_tol=0.02)
            assert r_cusp["start_node_type"] == 0 and r_cusp["end_node_type"] == 0

            # Also convert segment 1 and segment 3 to curve so smooth/symmetrical on shared nodes work cleanly
            call_op(state, "set_bezier_handles", shape_id=sid_h, segment_index=1,
                    start_handle={"x_mm": 70.0, "y_mm": 100.0}, end_handle={"x_mm": 80.0, "y_mm": 110.0})
            call_op(state, "set_bezier_handles", shape_id=sid_h, segment_index=3,
                    start_handle={"x_mm": 130.0, "y_mm": 100.0}, end_handle={"x_mm": 140.0, "y_mm": 110.0})

            # Smooth & symmetrical node types on segment 2
            r_types = call_op(
                state, "set_bezier_handles", shape_id=sid_h, segment_index=2,
                start_node_type="smooth",
                end_node_type="symmetrical",
            )
            assert r_types["start_node_type"] == 1, r_types
            assert r_types["end_node_type"] == 2, r_types

            # Verify native Y-downward readback directly
            sx, sy = from_page_xy(page, seg2.StartingControlPointX, seg2.StartingControlPointY)
            ex, ey = from_page_xy(page, seg2.EndingControlPointX, seg2.EndingControlPointY)
            # Undo all 4 edits
            for _ in range(4):
                rec.doc.Undo()
            assert native_h.Curve.Segments.Item(2).Type == 0
            report["undo"]["set_bezier_handles"] = "PASS"
            report["operations"]["set_bezier_handles"] = {
                "status": "PASS",
                "cusp_start_mm": [round(v, 3) for v in r_cusp["start_handle_mm"]],
                "cusp_end_mm": [round(v, 3) for v in r_cusp["end_handle_mm"]],
                "smooth_symmetrical_types": [r_types["start_node_type"], r_types["end_node_type"]],
                "native_after_types_mm": [[round(sx, 3), round(sy, 3)], [round(ex, 3), round(ey, 3)]],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 7. round_curve_corners
        # ------------------------------------------------------------------
        # Test each mode + multi-node + invalid/too-large radius
        round_results = {}
        for mode_name, extra_args in [
            ("fillet", {"mode": "fillet", "radius_mm": 5.0}),
            ("scallop", {"mode": "scallop", "radius_mm": 5.0}),
            ("chamfer", {"mode": "chamfer", "distance_a_mm": 5.0, "distance_b_mm": 4.0}),
        ]:
            state, ids, rec = open_fresh()
            try:
                page = rec.doc.ActivePage
                sid_r = ids["round_rect"]
                native_r = find_native(rec, sid_r)
                orig_corners = node_coords_mm(page, native_r.Curve)
                # 7a. Whole curve rounding
                res_all = call_op(state, "round_curve_corners", shape_id=sid_r, **extra_args)
                assert res_all["nodes_after"] > res_all["nodes_before"], res_all
                # Undo whole-curve rounding -> back to 4 nodes
                rec.doc.Undo()
                assert native_r.Curve.Nodes.Count == 4
                round_results[mode_name] = {
                    "whole_nodes": [res_all["nodes_before"], res_all["nodes_after"]],
                    "undo": "PASS",
                }
            finally:
                close_one(state)

        # 7b. Multi-node rounding (node_indices=[1, 3]) - check for index shift!
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_r = ids["round_rect"]
            native_r = find_native(rec, sid_r)
            orig_nodes = node_coords_mm(page, native_r.Curve)
            # Corners 1 and 3 should be rounded (removed/replaced by 2 fillet endpoints each);
            # Corners 2 and 4 must remain sharp at their exact original coordinates!
            c1_orig, c2_orig, c3_orig, c4_orig = orig_nodes[0], orig_nodes[1], orig_nodes[2], orig_nodes[3]
            res_multi = call_op(state, "round_curve_corners", shape_id=sid_r, mode="fillet",
                                radius_mm=5.0, node_indices=[1, 3])
            after_nodes = node_coords_mm(page, native_r.Curve)

            def has_pt(pts, target_pt, tol=0.05):
                return any(hypot(x - target_pt[0], y - target_pt[1]) <= tol for x, y in pts)

            c1_gone = not has_pt(after_nodes, c1_orig)
            c3_gone = not has_pt(after_nodes, c3_orig)
            c2_kept = has_pt(after_nodes, c2_orig)
            c4_kept = has_pt(after_nodes, c4_orig)
            assert c1_gone and c3_gone and c2_kept and c4_kept, {
                "orig_nodes": orig_nodes,
                "after_nodes": after_nodes,
                "c1_gone": c1_gone,
                "c3_gone": c3_gone,
                "c2_kept": c2_kept,
                "c4_kept": c4_kept,
            }
            round_results["multi_node_1_3"] = {
                "nodes": [res_multi["nodes_before"], res_multi["nodes_after"]],
                "c1_rounded": c1_gone,
                "c3_rounded": c3_gone,
                "c2_preserved": c2_kept,
                "c4_preserved": c4_kept,
            }
        finally:
            close_one(state)

        # 7b2. Adjacent multi-node rounding (node_indices=[2, 3]) - strict index-shift regression check!
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_r = ids["round_rect"]
            native_r = find_native(rec, sid_r)
            orig_nodes = node_coords_mm(page, native_r.Curve)
            c1_orig, c2_orig, c3_orig, c4_orig = orig_nodes[0], orig_nodes[1], orig_nodes[2], orig_nodes[3]
            res_adj = call_op(state, "round_curve_corners", shape_id=sid_r, mode="fillet",
                              radius_mm=5.0, node_indices=[2, 3])
            after_nodes = node_coords_mm(page, native_r.Curve)

            def has_pt_adj(pts, target_pt, tol=0.05):
                return any(hypot(x - target_pt[0], y - target_pt[1]) <= tol for x, y in pts)

            c2_gone = not has_pt_adj(after_nodes, c2_orig)
            c3_gone = not has_pt_adj(after_nodes, c3_orig)
            c1_kept = has_pt_adj(after_nodes, c1_orig)
            c4_kept = has_pt_adj(after_nodes, c4_orig)
            assert c2_gone and c3_gone and c1_kept and c4_kept, {
                "orig_nodes": orig_nodes,
                "after_nodes": after_nodes,
                "c2_gone": c2_gone,
                "c3_gone": c3_gone,
                "c1_kept": c1_kept,
                "c4_kept": c4_kept,
            }
            round_results["multi_node_adjacent_2_3"] = {
                "nodes": [res_adj["nodes_before"], res_adj["nodes_after"]],
                "c2_rounded": c2_gone,
                "c3_rounded": c3_gone,
                "c1_preserved": c1_kept,
                "c4_preserved": c4_kept,
            }
        finally:
            close_one(state)

        # 7c. Too-large radius (500 mm on 40x30 mm rectangle) on node_indices=[1] and whole curve
        state, ids, rec = open_fresh()
        try:
            sid_r = ids["round_rect"]
            for label, extra in [("node_1", {"node_indices": [1]}), ("whole", {})]:
                too_large_rejected = False
                too_large_code = None
                try:
                    call_op(state, "round_curve_corners", shape_id=sid_r, mode="fillet",
                            radius_mm=500.0, **extra)
                except Fault as exc:
                    too_large_rejected = True
                    too_large_code = exc.code
                assert too_large_rejected and too_large_code == "GEOMETRY", (label, too_large_rejected, too_large_code)
            round_results["too_large_radius"] = {"node_1_rejected": "GEOMETRY", "whole_rejected": "GEOMETRY"}
        finally:
            close_one(state)

        report["undo"]["round_curve_corners"] = "PASS"
        report["operations"]["round_curve_corners"] = {"status": "PASS", **round_results}

        # ------------------------------------------------------------------
        # 8. create_boundary_copy
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_a = ids["bound_a"]
            sid_b = ids["bound_b"]
            native_a = find_native(rec, sid_a)
            native_b = find_native(rec, sid_b)
            a_bounds_before = list(bounds(page, native_a))
            b_bounds_before = list(bounds(page, native_b))
            shapes_before = page.Shapes.Count

            # 8a. Single shape, place_on_top=True, offset_x=5, offset_y=7 (Y downward!)
            r_single = call_op(state, "create_boundary_copy", shape_id=sid_a,
                               offset_x_mm=5.0, offset_y_mm=7.0, place_on_top=True)
            assert r_single["shape_id"] != sid_a
            assert isclose(r_single["bounds_mm"][0], a_bounds_before[0] + 5.0, abs_tol=0.05), (r_single["bounds_mm"], a_bounds_before)
            assert isclose(r_single["bounds_mm"][1], a_bounds_before[1] + 7.0, abs_tol=0.05), (r_single["bounds_mm"], a_bounds_before)
            assert isclose(r_single["bounds_mm"][2], a_bounds_before[2], abs_tol=0.05)
            assert isclose(r_single["bounds_mm"][3], a_bounds_before[3], abs_tol=0.05)

            # 8b. Multi-shape (ShapeRange), place_on_top=False, offset_x=-4, offset_y=-6
            union_x = min(a_bounds_before[0], b_bounds_before[0])
            union_y = min(a_bounds_before[1], b_bounds_before[1])
            union_r = max(a_bounds_before[0] + a_bounds_before[2], b_bounds_before[0] + b_bounds_before[2])
            union_b = max(a_bounds_before[1] + a_bounds_before[3], b_bounds_before[1] + b_bounds_before[3])
            r_multi = call_op(state, "create_boundary_copy", shape_ids=[sid_a, sid_b],
                              offset_x_mm=-4.0, offset_y_mm=-6.0, place_on_top=False)
            assert r_multi["shape_id"] not in {sid_a, sid_b}
            assert isclose(r_multi["bounds_mm"][0], union_x - 4.0, abs_tol=0.1), (r_multi["bounds_mm"], union_x)
            assert isclose(r_multi["bounds_mm"][1], union_y - 6.0, abs_tol=0.1), (r_multi["bounds_mm"], union_y)
            assert isclose(r_multi["bounds_mm"][2], union_r - union_x, abs_tol=0.1)
            assert isclose(r_multi["bounds_mm"][3], union_b - union_y, abs_tol=0.1)

            # Sources preserved untouched
            assert all(isclose(x, y, abs_tol=0.02) for x, y in zip(bounds(page, native_a), a_bounds_before))
            assert all(isclose(x, y, abs_tol=0.02) for x, y in zip(bounds(page, native_b), b_bounds_before))

            # Undo check
            rec.doc.Undo()
            rec.doc.Undo()
            assert page.Shapes.Count == shapes_before
            report["undo"]["create_boundary_copy"] = "PASS"
            report["operations"]["create_boundary_copy"] = {
                "status": "PASS",
                "single_offset_y_down": [round(r_single["bounds_mm"][0], 2), round(r_single["bounds_mm"][1], 2)],
                "multi_offset_y_up": [round(r_multi["bounds_mm"][0], 2), round(r_multi["bounds_mm"][1], 2)],
                "sources_preserved": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 9. Combined save_as + reopen verification
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            call_op(state, "reverse_curve", shape_id=ids["closed_rect"])
            call_op(state, "join_subpaths", shape_id=ids["join_near"], tolerance_mm=1.0)
            r_red_s = call_op(state, "reduce_nodes_copy", shape_id=ids["dense_hole"], amount=50.0, max_deviation_mm=2.0)
            r_ov_s = call_op(state, "remove_overlaps_copy", shape_id=ids["overlap_curve"])
            call_op(state, "insert_curve_node", shape_id=ids["insert_target"], subpath_index=1, segment_index=1,
                    offset=10.0, offset_type="absolute")
            call_op(state, "set_bezier_handles", shape_id=ids["handles_target"], segment_index=2,
                    start_handle={"x_mm": 95.0, "y_mm": 90.0}, end_handle={"x_mm": 115.0, "y_mm": 120.0},
                    start_node_type="cusp", end_node_type="cusp")
            call_op(state, "round_curve_corners", shape_id=ids["round_rect"], mode="fillet",
                    radius_mm=5.0, node_indices=[1, 3])
            r_bnd_s = call_op(state, "create_boundary_copy", shape_ids=[ids["bound_a"], ids["bound_b"]],
                              offset_x_mm=5.0, offset_y_mm=7.0, place_on_top=True)

            saved = call_op(state, "save_as", stem="v07-curves-combined")
            saved_path = Path(saved["path"])
            assert saved_path.is_file()
            saved_sha = saved["sha256"]
            template_key = saved["template_asset"]
            tree_before = svc.execute("document_tree", state)
            close_one(state)

            # Reopen saved CDR via Service.open_template_copy
            reopened = svc.execute("open_template_copy", {"asset": template_key})
            r_state = {"doc_id": reopened["doc_id"], "revision": reopened["revision"]}
            tree_after = svc.execute("document_tree", r_state)
            assert len(tree_after["pages"][0]["shapes"]) == len(tree_before["pages"][0]["shapes"])
            assert sha256_file(saved_path) == saved_sha
            close_one(r_state)

            report["save_reopen"] = {
                "status": "PASS",
                "saved_path": str(saved_path),
                "saved_sha256": saved_sha,
                "shapes_count": len(tree_after["pages"][0]["shapes"]),
                "new_ids": [r_red_s["shape_id"], r_ov_s["shape_id"], r_bnd_s["shape_id"]],
            }
        except Exception:
            if state["doc_id"] in svc.documents:
                close_one(state)
            raise

        # Final checks: source fixture SHA unchanged, document count == 0
        assert sha256_file(fixture_path) == fixture_sha, "Fixture CDR was modified!"
        health_after = svc.execute("health", {})
        report["health_after"] = health_after
        assert health_after["documents"] == 0, f"Expected 0 open documents, got {health_after['documents']}"
        report["ok"] = True
    finally:
        close_service(svc)

    report_path = OUT_DIR / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        run_checks()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
