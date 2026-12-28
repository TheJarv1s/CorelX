"""Live CorelDRAW v26 verification for the 8 v0.8.0 geometry & layout operations.

Run strictly sequentially with exclusive CorelX COM access.
All outputs and artifacts are written under test-output/v0.8-geometry/.
"""
from hashlib import sha256
import json
from math import cos, hypot, isclose, radians, sin
from pathlib import Path
import shutil
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from corelx.draw import Draw, bounds, items
from corelx.model import Fault
from corelx.service import Service

OUT_DIR = ROOT / "test-output" / "v0.8-geometry"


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


def build_fixture(fixture_path: Path) -> Path:
    """Create a synthetic CDR fixture with base shapes for v0.8.0 live checks."""
    draw = Draw("activate")
    app = draw.app
    doc = draw.create(240, 180)
    try:
        page = doc.ActivePage
        layer = doc.ActiveLayer

        # Two rectangles for connector attachment
        r_a = layer.CreateRectangle2(page.LeftX + 20, page.TopY - 60, 30, 20)
        r_a.Name = "box_a"
        r_a.Fill.ApplyUniformFill(app.CreateRGBColor(60, 130, 220))

        r_b = layer.CreateRectangle2(page.LeftX + 100, page.TopY - 90, 30, 20)
        r_b.Name = "box_b"
        r_b.Fill.ApplyUniformFill(app.CreateRGBColor(220, 110, 60))

        # Shapes for repeat_shapes (single and multi)
        rep1 = layer.CreateRectangle2(page.LeftX + 20, page.TopY - 110, 15, 10)
        rep1.Name = "rep_single"
        rep1.Fill.ApplyUniformFill(app.CreateRGBColor(80, 180, 90))

        rep2 = layer.CreateEllipse2(page.LeftX + 50, page.TopY - 105, 5, 5)
        rep2.Name = "rep_pair_b"
        rep2.Fill.ApplyUniformFill(app.CreateRGBColor(180, 90, 180))

        # Shape for set_rotation_center (center at x=170, y=90, size 20x10)
        rot = layer.CreateRectangle2(page.LeftX + 160, page.TopY - 95, 20, 10)
        rot.Name = "rot_target"
        rot.Fill.ApplyUniformFill(app.CreateRGBColor(210, 180, 40))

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
        # 1. create_polygon (regular 6-sided + star with inner_radius_mm / sharpness)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            shapes_before = page.Shapes.Count

            r_hex = call_op(
                state, "create_polygon",
                center_x_mm=40.0, center_y_mm=30.0, radius_mm=15.0, sides=6,
                angle_deg=0.0, star=False,
                fill={"color": {"r": 40, "g": 120, "b": 210}},
            )
            native_hex = find_native(rec, r_hex["shape_id"])
            assert native_hex.Type == 4 and r_hex["type"] == 4, r_hex
            assert native_hex.Polygon.Sides == 6 and r_hex["sides"] == 6, r_hex
            hx, hy, hw, hh = bounds(page, native_hex)
            assert isclose(hx + hw / 2.0, 40.0, abs_tol=0.2), (hx, hw)
            assert isclose(hy + hh / 2.0, 30.0, abs_tol=0.2), (hy, hh)
            assert hw > 20.0 and hh > 20.0, (hw, hh)

            r_star = call_op(
                state, "create_polygon",
                center_x_mm=90.0, center_y_mm=30.0, radius_mm=18.0, sides=7,
                angle_deg=15.0, inner_radius_mm=8.0, star=True, sharpness=2,
                fill={"color": {"r": 230, "g": 170, "b": 30}},
            )
            native_star = find_native(rec, r_star["shape_id"])
            assert native_star.Type == 4 and r_star["type"] == 4, r_star
            assert native_star.Polygon.Sides == 7 and r_star["sides"] == 7, r_star
            sx, sy, sw, sh = bounds(page, native_star)
            assert isclose(sx + sw / 2.0, 90.0, abs_tol=1.5), (sx, sw)
            assert isclose(sy + sh / 2.0, 30.0, abs_tol=1.5), (sy, sh)

            rec.doc.Undo()
            rec.doc.Undo()
            assert page.Shapes.Count == shapes_before, (page.Shapes.Count, shapes_before)
            report["undo"]["create_polygon"] = "PASS"
            report["operations"]["create_polygon"] = {
                "status": "PASS",
                "hex_sides": r_hex["sides"],
                "hex_polygon_type": r_hex["polygon_type"],
                "hex_bounds_mm": [round(v, 2) for v in r_hex["bounds_mm"]],
                "star_sides": r_star["sides"],
                "star_polygon_type": r_star["polygon_type"],
                "star_sharpness": r_star["sharpness"],
                "star_bounds_mm": [round(v, 2) for v in r_star["bounds_mm"]],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 2. create_spiral (symmetric + logarithmic, type=3, bounds_mm, Y-downward)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            shapes_before = page.Shapes.Count

            r_sym = call_op(
                state, "create_spiral",
                x_mm=15.0, y_mm=15.0, width_mm=30.0, height_mm=24.0,
                revolutions=4, spiral_type="symmetric",
            )
            native_sym = find_native(rec, r_sym["shape_id"])
            assert native_sym.Type == 3 and r_sym["type"] == 3, r_sym
            assert r_sym["nodes"] >= 8, r_sym
            sb = list(bounds(page, native_sym))
            assert isclose(sb[0], 15.0, abs_tol=0.5) and isclose(sb[1], 15.0, abs_tol=0.5), sb
            assert isclose(sb[2], 30.0, abs_tol=0.5) and isclose(sb[3], 24.0, abs_tol=0.5), sb

            r_log = call_op(
                state, "create_spiral",
                x_mm=15.0, y_mm=120.0, width_mm=36.0, height_mm=30.0,
                revolutions=3, spiral_type="logarithmic", growth_rate=60,
            )
            native_log = find_native(rec, r_log["shape_id"])
            assert native_log.Type == 3 and r_log["type"] == 3, r_log
            lb = list(bounds(page, native_log))
            assert isclose(lb[0], 15.0, abs_tol=0.5) and isclose(lb[1], 120.0, abs_tol=0.5), lb
            assert isclose(lb[2], 36.0, abs_tol=0.5) and isclose(lb[3], 30.0, abs_tol=0.5), lb
            # Y-downward check: logarithmic spiral at y=120 is physically below symmetric spiral at y=15
            assert lb[1] > sb[1] and native_log.TopY < native_sym.TopY, (lb, sb, native_log.TopY, native_sym.TopY)

            rec.doc.Undo()
            rec.doc.Undo()
            assert page.Shapes.Count == shapes_before
            report["undo"]["create_spiral"] = "PASS"
            report["operations"]["create_spiral"] = {
                "status": "PASS",
                "symmetric_nodes": r_sym["nodes"],
                "symmetric_bounds_mm": [round(v, 2) for v in sb],
                "logarithmic_nodes": r_log["nodes"],
                "logarithmic_bounds_mm": [round(v, 2) for v in lb],
                "y_downward_verified": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 3. create_grid_boxes (3x2, Type=7, 6 children, bounds_mm)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            shapes_before = page.Shapes.Count

            r_grid = call_op(
                state, "create_grid_boxes",
                x_mm=140.0, y_mm=15.0, width_mm=60.0, height_mm=40.0,
                columns=3, rows=2,
            )
            native_grid = find_native(rec, r_grid["shape_id"])
            assert native_grid.Type == 7 and r_grid["type"] == 7, r_grid
            assert native_grid.Shapes.Count == 6 and r_grid["cell_count"] == 6, r_grid
            gb = list(bounds(page, native_grid))
            for actual, expected in zip(gb, (140.0, 15.0, 60.0, 40.0)):
                assert isclose(actual, expected, abs_tol=0.05), (gb, expected)

            rec.doc.Undo()
            assert page.Shapes.Count == shapes_before
            report["undo"]["create_grid_boxes"] = "PASS"
            report["operations"]["create_grid_boxes"] = {
                "status": "PASS",
                "type": r_grid["type"],
                "cell_count": r_grid["cell_count"],
                "bounds_mm": [round(v, 2) for v in gb],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 4. create_dimension (horizontal, vertical, slanted with prefix/suffix, angular)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            shapes_before = page.Shapes.Count

            r_h = call_op(
                state, "create_dimension",
                mode="horizontal",
                point1={"x_mm": 20.0, "y_mm": 40.0},
                point2={"x_mm": 50.0, "y_mm": 40.0},
                text_position={"x_mm": 35.0, "y_mm": 28.0},
                precision=1, show_units=True,
            )
            nh = find_native(rec, r_h["shape_id"])
            assert nh.Type == 14 and r_h["type"] == 14, r_h
            assert nh.Dimension.Type == 0 and r_h["dimension_type"] == 0, r_h
            assert "30" in r_h["text"], r_h

            r_v = call_op(
                state, "create_dimension",
                mode="vertical",
                point1={"x_mm": 20.0, "y_mm": 40.0},
                point2={"x_mm": 20.0, "y_mm": 60.0},
                text_position={"x_mm": 10.0, "y_mm": 50.0},
                precision=1, show_units=True,
            )
            nv = find_native(rec, r_v["shape_id"])
            assert nv.Type == 14 and nv.Dimension.Type == 0, r_v
            assert "20" in r_v["text"], r_v

            r_s = call_op(
                state, "create_dimension",
                mode="slanted",
                point1={"x_mm": 20.0, "y_mm": 40.0},
                point2={"x_mm": 50.0, "y_mm": 80.0},
                text_position={"x_mm": 42.0, "y_mm": 55.0},
                precision=1, show_units=True, prefix="L=", suffix=" (nom)",
            )
            ns = find_native(rec, r_s["shape_id"])
            assert ns.Type == 14 and ns.Dimension.Type == 0, r_s
            assert ns.Dimension.Linear.Type == 2, ns.Dimension.Linear.Type
            assert "50" in r_s["text"], r_s

            r_a = call_op(
                state, "create_dimension",
                mode="angular",
                center={"x_mm": 150.0, "y_mm": 140.0},
                point1={"x_mm": 190.0, "y_mm": 140.0},
                point2={"x_mm": 150.0, "y_mm": 100.0},
                precision=1, show_units=True,
            )
            na = find_native(rec, r_a["shape_id"])
            assert na.Type == 14 and na.Dimension.Type == 1 and r_a["dimension_type"] == 1, r_a
            assert "90" in r_a["text"], r_a

            for _ in range(4):
                rec.doc.Undo()
            assert page.Shapes.Count == shapes_before, (page.Shapes.Count, shapes_before)
            report["undo"]["create_dimension"] = "PASS"
            report["operations"]["create_dimension"] = {
                "status": "PASS",
                "horizontal": {"type": r_h["type"], "dim_type": r_h["dimension_type"], "text": r_h["text"]},
                "vertical": {"type": r_v["type"], "dim_type": r_v["dimension_type"], "text": r_v["text"]},
                "slanted": {"type": r_s["type"], "dim_type": r_s["dimension_type"], "text": r_s["text"]},
                "angular": {"type": r_a["type"], "dim_type": r_a["dimension_type"], "text": r_a["text"]},
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 5. create_connector (straight, right_angle+radius, bezier, bspline, anchors + free points)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            shapes_before = page.Shapes.Count
            sid_a = ids["box_a"]  # x=20..50, y=40..60 -> middle_right=(50, 50)
            sid_b = ids["box_b"]  # x=100..130, y=70..90 -> middle_left=(100, 80)

            r_str = call_op(
                state, "create_connector",
                start={"shape_id": sid_a, "anchor": "middle_right"},
                end={"shape_id": sid_b, "anchor": "middle_left"},
                style="straight",
            )
            n_str = find_native(rec, r_str["shape_id"])
            assert n_str.Type == 19 and n_str.Connector.Type == 0, r_str
            assert isclose(r_str["start_mm"][0], 50.0, abs_tol=0.1) and isclose(r_str["start_mm"][1], 50.0, abs_tol=0.1), r_str
            assert isclose(r_str["end_mm"][0], 100.0, abs_tol=0.1) and isclose(r_str["end_mm"][1], 80.0, abs_tol=0.1), r_str

            r_ra = call_op(
                state, "create_connector",
                start={"shape_id": sid_a, "anchor": "bottom_middle"},
                end={"shape_id": sid_b, "anchor": "top_middle"},
                style="right_angle",
                corner_radius_mm=3.0,
            )
            n_ra = find_native(rec, r_ra["shape_id"])
            assert n_ra.Type == 19 and n_ra.Connector.Type == 1, r_ra
            assert isclose(r_ra["start_mm"][0], 35.0, abs_tol=0.1) and isclose(r_ra["start_mm"][1], 60.0, abs_tol=0.1), r_ra
            assert isclose(r_ra["end_mm"][0], 115.0, abs_tol=0.1) and isclose(r_ra["end_mm"][1], 70.0, abs_tol=0.1), r_ra

            r_bez = call_op(
                state, "create_connector",
                start={"point_mm": {"x_mm": 20.0, "y_mm": 130.0}},
                end={"point_mm": {"x_mm": 90.0, "y_mm": 150.0}},
                style="bezier",
            )
            n_bez = find_native(rec, r_bez["shape_id"])
            assert n_bez.Type == 19 and n_bez.Connector.Type == 3, r_bez

            r_bsp = call_op(
                state, "create_connector",
                start={"shape_id": sid_a, "anchor": "top_right"},
                end={"point_mm": {"x_mm": 110.0, "y_mm": 25.0}},
                style="bspline",
            )
            n_bsp = find_native(rec, r_bsp["shape_id"])
            assert n_bsp.Type == 19 and n_bsp.Connector.Type == 2, r_bsp

            # Verify live attachment: moving box_a shifts straight connector's start_mm!
            call_op(state, "move_shape", shape_id=sid_a, x_mm=25.0, y_mm=40.0)
            moved_start_x = float(n_str.Connector.StartPoint.PositionX - page.LeftX)
            assert isclose(moved_start_x, 55.0, abs_tol=0.2), f"Expected attached connector to move to x=55, got {moved_start_x}"

            # Undo move + 4 connectors
            for _ in range(5):
                rec.doc.Undo()
            assert page.Shapes.Count == shapes_before, (page.Shapes.Count, shapes_before)
            report["undo"]["create_connector"] = "PASS"
            report["operations"]["create_connector"] = {
                "status": "PASS",
                "straight_attached_after_move_x": round(moved_start_x, 2),
                "right_angle_type": r_ra["connector_type"],
                "bezier_type": r_bez["connector_type"],
                "bspline_type": r_bsp["connector_type"],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 6. repeat_shapes (single, multi, offset/spacing, step_y >0 DOWN / <0 UP, keep_within_page rollback + Dirty)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_r1 = ids["rep_single"]  # x=20, y=100, w=15, h=10
            sid_r2 = ids["rep_pair_b"]  # x=45, y=100, w=10, h=10
            shapes_before = page.Shapes.Count

            # 6a. keep_within_page failure while Dirty=False -> must reject BOUNDS and leave Dirty=False & no extra shapes
            rec.doc.Dirty = False
            rejected = False
            try:
                call_op(
                    state, "repeat_shapes",
                    shape_id=sid_r1, copies=5, step_x_mm=60.0, step_y_mm=0.0,
                    mode="offset", keep_within_page=True,
                )
            except Fault as exc:
                assert exc.code == "BOUNDS", f"Expected BOUNDS, got {exc.code}: {exc}"
                rejected = True
            assert rejected, "Expected BOUNDS fault on keep_within_page overflow"
            assert page.Shapes.Count == shapes_before, (page.Shapes.Count, shapes_before)
            assert not bool(rec.doc.Dirty), "Dirty flag was not preserved on keep_within_page rejection!"

            # 6b. Single shape, offset mode, step_x=+20, step_y=+15 (DOWN)
            r_down = call_op(
                state, "repeat_shapes",
                shape_id=sid_r1, copies=2, step_x_mm=20.0, step_y_mm=15.0,
                mode="offset", keep_within_page=True,
            )
            assert len(r_down["created"]) == 2, r_down
            down_boxes = sorted((item["bounds_mm"] for item in r_down["created"]), key=lambda b: b[0])
            b1, b2 = down_boxes[0], down_boxes[1]
            assert isclose(b1[0], 40.0, abs_tol=0.1) and isclose(b1[1], 115.0, abs_tol=0.1), down_boxes
            assert isclose(b2[0], 60.0, abs_tol=0.1) and isclose(b2[1], 130.0, abs_tol=0.1), down_boxes

            # 6b2. Single shape, offset mode, step_x=-10, step_y=-15 (LEFT & UP)
            r_off_up = call_op(
                state, "repeat_shapes",
                shape_id=sid_r1, copies=1, step_x_mm=-10.0, step_y_mm=-15.0,
                mode="offset", keep_within_page=True,
            )
            assert len(r_off_up["created"]) == 1, r_off_up
            ou1 = r_off_up["created"][0]["bounds_mm"]
            assert isclose(ou1[0], 10.0, abs_tol=0.1) and isclose(ou1[1], 85.0, abs_tol=0.1), ou1

            # 6c. Single shape, spacing mode, step_y=-5 (UP: gap=5mm above 10mm tall shape -> step=-15mm)
            r_up = call_op(
                state, "repeat_shapes",
                shape_id=sid_r1, copies=2, step_x_mm=0.0, step_y_mm=-5.0,
                mode="spacing", keep_within_page=True,
            )
            assert len(r_up["created"]) == 2, r_up
            up_boxes = sorted((item["bounds_mm"] for item in r_up["created"]), key=lambda b: b[1], reverse=True)
            u1, u2 = up_boxes[0], up_boxes[1]
            assert isclose(u1[1], 85.0, abs_tol=0.1), up_boxes
            assert isclose(u2[1], 70.0, abs_tol=0.1), up_boxes

            # 6d. Multi-shape (shape_ids), spacing mode, step_x=+5
            # Union of rep_single (x=20..35) and rep_pair_b (x=45..55) has width 35 mm -> step = 35+5 = 40 mm
            r_multi = call_op(
                state, "repeat_shapes",
                shape_ids=[sid_r1, sid_r2], copies=2, step_x_mm=5.0, step_y_mm=0.0,
                mode="spacing", keep_within_page=True,
            )
            assert len(r_multi["created"]) == 4, r_multi
            xs = sorted(item["bounds_mm"][0] for item in r_multi["created"])
            assert isclose(xs[0], 60.0, abs_tol=0.2) and isclose(xs[-1], 125.0, abs_tol=0.2), xs

            # Undo all 4 successful repeat operations
            for _ in range(4):
                rec.doc.Undo()
            assert page.Shapes.Count == shapes_before, (page.Shapes.Count, shapes_before)
            report["undo"]["repeat_shapes"] = "PASS"
            report["operations"]["repeat_shapes"] = {
                "status": "PASS",
                "offset_down_y": [round(b1[1], 2), round(b2[1], 2)],
                "spacing_up_y": [round(u1[1], 2), round(u2[1], 2)],
                "multi_count": len(r_multi["created"]),
                "keep_within_page_rejected_and_clean": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 7. set_rotation_center (offset pivot + RotateEx, verify real orbital rotation)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_rot = ids["rot_target"]  # x=160..180, y=85..95 -> center=(170, 90)
            native_rot = find_native(rec, sid_rot)
            before_box = list(bounds(page, native_rot))

            # Set pivot at (150, 90) (20 mm left of shape center) and rotate +90 deg CCW.
            # In page Y-down coords, rotating (170, 90) around (150, 90) by +90 deg CCW moves center to (150, 70)!
            pivot_x, pivot_y, angle = 150.0, 90.0, 90.0
            r_rot = call_op(
                state, "set_rotation_center",
                shape_id=sid_rot, center_x_mm=pivot_x, center_y_mm=pivot_y, angle_deg=angle,
            )
            assert isclose(r_rot["rotation_center_mm"][0], pivot_x, abs_tol=0.05), r_rot
            assert isclose(r_rot["rotation_center_mm"][1], pivot_y, abs_tol=0.05), r_rot
            assert isclose(r_rot["rotation_angle_deg"], 90.0, abs_tol=0.1), r_rot

            ax, ay, aw, ah = r_rot["bounds_mm"]
            cx_after = ax + aw / 2.0
            cy_after = ay + ah / 2.0
            # Expected center: (150, 70), NOT (170, 90)!
            assert isclose(cx_after, 150.0, abs_tol=0.2) and isclose(cy_after, 70.0, abs_tol=0.2), (
                f"Shape did not orbit pivot (150,90): center=({cx_after}, {cy_after}), bounds={r_rot['bounds_mm']}"
            )
            assert isclose(aw, 10.0, abs_tol=0.2) and isclose(ah, 20.0, abs_tol=0.2), (aw, ah)

            rec.doc.Undo()
            restored_box = list(bounds(page, native_rot))
            assert all(isclose(a, b, abs_tol=0.1) for a, b in zip(before_box, restored_box)), (before_box, restored_box)
            report["undo"]["set_rotation_center"] = "PASS"
            report["operations"]["set_rotation_center"] = {
                "status": "PASS",
                "rotation_center_mm": [round(v, 3) for v in r_rot["rotation_center_mm"]],
                "rotation_angle_deg": round(r_rot["rotation_angle_deg"], 3),
                "orbited_center_mm": [round(cx_after, 2), round(cy_after, 2)],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 8. create_angled_guide (page-local GuidesLayer, not MasterPage, angle & point readback, active layer restored)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            active_before = rec.doc.ActiveLayer.Name
            guides_before = page.GuidesLayer.Shapes.Count
            master_guides_before = rec.doc.MasterPage.GuidesLayer.Shapes.Count

            r_g = call_op(
                state, "create_angled_guide",
                x_mm=120.0, y_mm=90.0, angle_deg=30.0,
            )
            assert rec.doc.ActiveLayer.Name == active_before, (rec.doc.ActiveLayer.Name, active_before)
            assert page.GuidesLayer.Shapes.Count == guides_before + 1
            assert rec.doc.MasterPage.GuidesLayer.Shapes.Count == master_guides_before
            assert isclose(r_g["angle_deg"], 30.0, abs_tol=0.05), r_g
            assert r_g["printable"] is False, r_g
            # Verify (120, 90) lies on the line through point1_mm and point2_mm
            x1, y1 = r_g["point1_mm"]
            x2, y2 = r_g["point2_mm"]
            seg_len = hypot(x2 - x1, y2 - y1)
            assert seg_len > 1e-3, r_g
            dist_to_line = abs((x2 - x1) * (y1 - 90.0) - (x1 - 120.0) * (y2 - y1)) / seg_len
            assert dist_to_line < 0.1, f"Point (120,90) not on guide line: dist={dist_to_line}, {r_g}"

            rec.doc.Undo()
            assert page.GuidesLayer.Shapes.Count == guides_before
            report["undo"]["create_angled_guide"] = "PASS"
            report["operations"]["create_angled_guide"] = {
                "status": "PASS",
                "guide_type": r_g["guide_type"],
                "angle_deg": round(r_g["angle_deg"], 3),
                "dist_from_anchor_mm": round(dist_to_line, 5),
                "active_layer_restored": active_before,
                "master_guides_unchanged": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 9. Combined save_as + open_template_copy (reopen) including Dimension (14) & Connector (19)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            call_op(state, "create_polygon", center_x_mm=40.0, center_y_mm=20.0, radius_mm=12.0, sides=6)
            call_op(state, "create_spiral", x_mm=65.0, y_mm=10.0, width_mm=25.0, height_mm=20.0, revolutions=3)
            call_op(state, "create_grid_boxes", x_mm=140.0, y_mm=10.0, width_mm=45.0, height_mm=30.0, columns=3, rows=2)
            r_dim_h = call_op(
                state, "create_dimension", mode="horizontal",
                point1={"x_mm": 20.0, "y_mm": 40.0}, point2={"x_mm": 50.0, "y_mm": 40.0},
                text_position={"x_mm": 35.0, "y_mm": 32.0}, precision=1,
            )
            r_dim_a = call_op(
                state, "create_dimension", mode="angular",
                center={"x_mm": 150.0, "y_mm": 140.0},
                point1={"x_mm": 190.0, "y_mm": 140.0},
                point2={"x_mm": 150.0, "y_mm": 100.0},
                precision=1,
            )
            r_conn = call_op(
                state, "create_connector",
                start={"shape_id": ids["box_a"], "anchor": "middle_right"},
                end={"shape_id": ids["box_b"], "anchor": "middle_left"},
                style="right_angle", corner_radius_mm=2.5,
            )
            call_op(state, "repeat_shapes", shape_id=ids["rep_single"], copies=2, step_x_mm=18.0, step_y_mm=0.0, mode="offset")
            call_op(state, "set_rotation_center", shape_id=ids["rot_target"], center_x_mm=150.0, center_y_mm=90.0, angle_deg=45.0)
            call_op(state, "create_angled_guide", x_mm=120.0, y_mm=90.0, angle_deg=30.0)

            saved = call_op(state, "save_as", stem="v08-geometry-combined")
            saved_path = Path(saved["path"])
            assert saved_path.is_file()
            saved_sha = saved["sha256"]
            template_key = saved["template_asset"]
            tree_before = svc.execute("document_tree", state)
            types_before = sorted(s["type"] for s in tree_before["pages"][0]["shapes"])
            assert 14 in types_before and 19 in types_before, types_before
            close_one(state)

            reopened = svc.execute("open_template_copy", {"asset": template_key})
            r_state = {"doc_id": reopened["doc_id"], "revision": reopened["revision"]}
            tree_after = svc.execute("document_tree", r_state)
            types_after = sorted(s["type"] for s in tree_after["pages"][0]["shapes"])
            assert types_after == types_before, (types_before, types_after)
            assert sha256_file(saved_path) == saved_sha
            close_one(r_state)

            report["save_reopen"] = {
                "status": "PASS",
                "saved_path": str(saved_path),
                "saved_sha256": saved_sha,
                "shapes_count": len(tree_after["pages"][0]["shapes"]),
                "has_dimension_14": 14 in types_after,
                "has_connector_19": 19 in types_after,
                "ids": {"dim_h": r_dim_h["shape_id"], "dim_a": r_dim_a["shape_id"], "conn": r_conn["shape_id"]},
            }
        except Exception:
            if state["doc_id"] in svc.documents:
                close_one(state)
            raise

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
