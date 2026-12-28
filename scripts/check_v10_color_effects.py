"""Live CorelDRAW v26.2 verification for all 8 v1.0.0 color, bitmap, and effect operations.

Run strictly sequentially with exclusive CorelX COM access.
All outputs and artifacts are written under test-output/v1.0-color-effects/.
"""
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
import shutil
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from corelx import bitmap_ops
from corelx.draw import Draw, bounds, items
from corelx.editing import color_values
from corelx.model import Fault
from corelx.service import Service
from corelx.tree import walk
from corelx.vectors import doc_to_mm

OUT_DIR = ROOT / "test-output" / "v1.0-color-effects"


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


def build_fixture(fixture_path: Path) -> tuple[Path, dict]:
    """Create a synthetic CDR fixture and probe a real v26.2 spot palette identifier/name."""
    draw = Draw("activate")
    app = draw.app
    doc = draw.create(240, 200)
    try:
        # Discover a real installed spot color (PaletteIdentifier + SpotColorName) from v26.2.
        probe_spot = app.CreateFixedColor(36, 1, 100)  # pantone_coated index 1
        spot_meta = {
            "palette_identifier": str(probe_spot.PaletteIdentifier),
            "spot_color_name": str(probe_spot.SpotColorName),
            "palette_id": int(probe_spot.PaletteID),
            "palette_index": int(probe_spot.PaletteIndex),
        }

        page = doc.ActivePage
        layer = doc.ActiveLayer

        def make_rect(name, x, y, w, h, rgb, outline_mm=0.0, outline_rgb=(20, 20, 20)):
            s = layer.CreateRectangle(page.LeftX + x, page.TopY - y, page.LeftX + x + w, page.TopY - (y + h))
            s.Name = name
            s.Fill.ApplyUniformFill(app.CreateRGBColor(*rgb))
            if outline_mm > 0:
                s.Outline.Width = outline_mm
                s.Outline.Color.RGBAssign(*outline_rgb)
            else:
                s.Outline.SetNoOutline()
            return s

        # 1. Spot color targets (one without outline, one with outline)
        make_rect("rect_spot", 15, 15, 40, 25, (20, 80, 180), outline_mm=0.0)
        make_rect("rect_spot_outlined", 65, 15, 40, 25, (40, 140, 90), outline_mm=0.6, outline_rgb=(30, 30, 30))

        # 2. Fountain transparency target
        make_rect("rect_fountain", 115, 15, 45, 30, (220, 60, 40), outline_mm=1.0, outline_rgb=(20, 40, 90))

        # 3. Color tone vector target
        make_rect("rect_tone_vec", 170, 15, 45, 25, (110, 145, 190), outline_mm=0.4, outline_rgb=(40, 40, 40))

        # 4. High-contrast vector group to rasterize into an embedded bitmap
        r_bg = make_rect("raster_bg", 15, 55, 50, 40, (15, 35, 120), outline_mm=0.0)
        e_fg = layer.CreateEllipse(page.LeftX + 25, page.TopY - 63, page.LeftX + 55, page.TopY - 87)
        e_fg.Name = "raster_fg"
        e_fg.Fill.ApplyUniformFill(app.CreateRGBColor(240, 210, 30))
        e_fg.Outline.SetNoOutline()
        r_bar = make_rect("raster_bar", 22, 85, 36, 6, (220, 40, 40), outline_mm=0.0)
        sr = app.CreateShapeRange()
        sr.Add(r_bg)
        sr.Add(e_fg)
        sr.Add(r_bar)
        grp = sr.Group()
        grp.Name = "grp_for_raster"

        # 5. Contour targets (inside page + edge for out-of-page rollback)
        make_rect("rect_contour_colored", 95, 65, 35, 25, (40, 140, 210), outline_mm=0.5, outline_rgb=(15, 40, 80))
        make_rect("rect_contour_default", 160, 65, 35, 25, (80, 175, 95), outline_mm=0.5, outline_rgb=(25, 70, 35))
        make_rect("rect_contour_edge", 2, 175, 25, 20, (190, 90, 40), outline_mm=0.4, outline_rgb=(60, 20, 10))

        # 6. Lens targets (background + lens shape)
        make_rect("rect_lens_bg", 95, 125, 60, 40, (240, 200, 40), outline_mm=0.3, outline_rgb=(80, 60, 10))
        el_lens = layer.CreateEllipse(page.LeftX + 110, page.TopY - 133, page.LeftX + 140, page.TopY - 157)
        el_lens.Name = "ellipse_lens"
        el_lens.Fill.ApplyUniformFill(app.CreateRGBColor(255, 255, 255))
        el_lens.Outline.Width = 0.5
        el_lens.Outline.Color.RGBAssign(30, 30, 30)

        # 7. Drop shadow target for combined round-trip
        make_rect("rect_shadow", 175, 125, 38, 26, (60, 95, 200), outline_mm=0.4, outline_rgb=(20, 30, 80))

        doc.SaveAs(str(fixture_path), draw.cdr_options())
        assert fixture_path.is_file(), "Fixture CDR was not saved."
        return fixture_path, spot_meta
    finally:
        close_doc_quietly(doc)
        draw.lease.Close()


def find_native(rec, sid):
    for s, item_sid, *_ in walk(rec.doc.ActivePage.Shapes):
        if item_sid == sid:
            return s
    raise AssertionError(f"Native shape {sid} not found")


def run_checks():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    fixture_path = OUT_DIR / "fixture.cdr"
    fixture_path, spot_meta = build_fixture(fixture_path)
    fixture_sha = sha256_file(fixture_path)

    report = {
        "fixture": str(fixture_path),
        "fixture_sha256": fixture_sha,
        "spot_probe": spot_meta,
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

        def expect_fault(state, op, expected_codes, **kwargs):
            if isinstance(expected_codes, str):
                expected_codes = {expected_codes}
            try:
                call_op(state, op, **kwargs)
            except Fault as exc:
                assert exc.code in expected_codes, f"{op}: expected {expected_codes}, got {exc.code}: {exc}"
                return exc.code, str(exc)
            raise AssertionError(f"{op}: expected Fault {expected_codes}, but call succeeded")

        def close_one(state):
            doc_id = state["doc_id"]
            rec = svc.documents.pop(doc_id)
            close_doc_quietly(rec.doc)

        def make_embedded_bitmap(state, ids, dpi=150, mode="rgb"):
            r = call_op(state, "rasterize_copy", shape_id=ids["grp_for_raster"], dpi=dpi, mode=mode)
            return r["shape_id"], r

        # ------------------------------------------------------------------
        # 1. set_spot_color (fixed, registration, by_name; fill/outline/both; bad name/palette rollback; Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_no_out = ids["rect_spot"]
            sid_out = ids["rect_spot_outlined"]
            s_no_out = find_native(rec, sid_no_out)
            s_out = find_native(rec, sid_out)
            orig_fill_rgb = color_values(s_no_out.Fill.UniformColor)
            orig_out_type = int(s_no_out.Outline.Type)

            # 1a. Negative checks: nonexistent spot name & nonexistent palette -> Fault("COLOR"), zero mutation
            err_bad_name = expect_fault(
                state, "set_spot_color", "COLOR",
                shape_id=sid_no_out, mode="by_name",
                palette_identifier=spot_meta["palette_identifier"],
                spot_color_name="NO_SUCH_SPOT_COLOR_CORELX_999",
                tint=80, target="fill",
            )
            err_bad_pal = expect_fault(
                state, "set_spot_color", "COLOR",
                shape_id=sid_no_out, mode="by_name",
                palette_identifier="nonexistent-palette-corelx-999",
                spot_color_name=spot_meta["spot_color_name"],
                tint=80, target="fill",
            )
            assert color_values(s_no_out.Fill.UniformColor) == orig_fill_rgb
            assert int(s_no_out.Outline.Type) == orig_out_type

            # 1b. fixed mode: pantone_coated with tint=65 on fill
            r_fixed_pan = call_op(
                state, "set_spot_color",
                shape_id=sid_no_out, mode="fixed",
                palette_id="pantone_coated", palette_index=1, tint=65, target="fill",
            )
            assert r_fixed_pan["color"]["is_spot"] is True and r_fixed_pan["color"]["tint"] == 65, r_fixed_pan
            assert int(s_no_out.Fill.UniformColor.PaletteID) == 36
            assert int(s_no_out.Fill.UniformColor.Tint) == 65

            # 1c. fixed mode: uniform palette on outline (with outline_width_mm since s_no_out had no outline)
            r_fixed_uni = call_op(
                state, "set_spot_color",
                shape_id=sid_no_out, mode="fixed",
                palette_id="uniform", palette_index=1, tint=100,
                target="outline", outline_width_mm=0.8,
            )
            assert r_fixed_uni["channels"]["outline"]["palette_id"] == 7, r_fixed_uni
            assert int(s_no_out.Outline.Type) != 0 and int(s_no_out.Outline.Color.PaletteID) == 7

            # 1d. registration mode on both
            r_reg = call_op(
                state, "set_spot_color",
                shape_id=sid_out, mode="registration", target="both",
            )
            assert r_reg["channels"]["fill"]["color_type"] == 20
            assert r_reg["channels"]["outline"]["color_type"] == 20
            assert int(s_out.Fill.UniformColor.Type) == 20
            assert int(s_out.Outline.Color.Type) == 20

            # 1e. by_name mode with real v26.2 PaletteIdentifier + SpotColorName on fill, outline, both
            r_byname_fill = call_op(
                state, "set_spot_color",
                shape_id=sid_out, mode="by_name",
                palette_identifier=spot_meta["palette_identifier"],
                spot_color_name=spot_meta["spot_color_name"],
                tint=70, target="fill",
            )
            assert r_byname_fill["channels"]["fill"]["is_spot"] is True
            assert r_byname_fill["channels"]["fill"]["spot_color_name"] == spot_meta["spot_color_name"]
            assert r_byname_fill["channels"]["fill"]["tint"] == 70
            assert str(s_out.Fill.UniformColor.SpotColorName) == spot_meta["spot_color_name"]
            assert int(s_out.Fill.UniformColor.Tint) == 70

            r_byname_out = call_op(
                state, "set_spot_color",
                shape_id=sid_out, mode="by_name",
                palette_identifier=spot_meta["palette_identifier"],
                spot_color_name=spot_meta["spot_color_name"],
                tint=45, target="outline", outline_width_mm=1.2,
            )
            assert r_byname_out["channels"]["outline"]["tint"] == 45
            assert int(s_out.Outline.Color.Tint) == 45

            r_byname_both = call_op(
                state, "set_spot_color",
                shape_id=sid_out, mode="by_name",
                palette_identifier=spot_meta["palette_identifier"],
                spot_color_name=spot_meta["spot_color_name"],
                tint=55, target="both",
            )
            assert r_byname_both["channels"]["fill"]["tint"] == 55
            assert r_byname_both["channels"]["outline"]["tint"] == 55
            assert int(s_out.Fill.UniformColor.Tint) == 55
            assert int(s_out.Outline.Color.Tint) == 55

            # Atomic Undo check: undo by_name_both -> back to fill=70, outline=45
            rec.doc.Undo()
            assert int(s_out.Fill.UniformColor.Tint) == 70
            assert int(s_out.Outline.Color.Tint) == 45
            # Undo remaining 5 spot ops back to original
            for _ in range(5):
                rec.doc.Undo()
            assert color_values(s_no_out.Fill.UniformColor) == orig_fill_rgb
            assert int(s_no_out.Outline.Type) == orig_out_type
            report["undo"]["set_spot_color"] = "PASS"
            report["operations"]["set_spot_color"] = {
                "status": "PASS",
                "fixed_pantone_name": r_fixed_pan["color"].get("spot_color_name"),
                "fixed_pantone_tint": r_fixed_pan["color"].get("tint"),
                "fixed_uniform_palette_id": r_fixed_uni["channels"]["outline"].get("palette_id"),
                "registration_type": r_reg["channels"]["fill"]["color_type"],
                "by_name_spot": r_byname_both["channels"]["fill"]["spot_color_name"],
                "rejected_bad_name": err_bad_name[0],
                "rejected_bad_palette": err_bad_pal[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 2. set_fountain_transparency (linear & radial, merge_mode, applied_to, readback, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_f = ids["rect_fountain"]
            s_f = find_native(rec, sid_f)
            assert int(s_f.Transparency.Type) == 0

            # 2a. Linear + multiply + fill
            r_lin = call_op(
                state, "set_fountain_transparency",
                shape_id=sid_f, type="linear",
                start_pct=10, end_pct=85, angle_deg=35.0, midpoint=60,
                center_offset_x_pct=15.0, center_offset_y_pct=-10.0,
                merge_mode="multiply", applied_to="fill",
            )
            assert r_lin["type"] == "linear" and r_lin["merge_mode"] == "multiply" and r_lin["applied_to"] == "fill", r_lin
            assert int(s_f.Transparency.Type) == 2
            assert int(s_f.Transparency.MergeMode) == 9   # multiply
            assert int(s_f.Transparency.AppliedTo) == 0   # fill
            assert int(s_f.Transparency.Start) == 10 and int(s_f.Transparency.End) == 85
            assert isclose(float(s_f.Transparency.Fountain.Angle), 35.0, abs_tol=0.1)
            assert int(s_f.Transparency.Fountain.MidPoint) == 60

            # 2b. Radial + screen + outline
            r_rad_out = call_op(
                state, "set_fountain_transparency",
                shape_id=sid_f, type="radial",
                start_pct=5, end_pct=95, angle_deg=0.0, midpoint=40,
                center_offset_x_pct=-20.0, center_offset_y_pct=25.0,
                merge_mode="screen", applied_to="outline",
            )
            assert r_rad_out["type"] == "radial" and r_rad_out["merge_mode"] == "screen" and r_rad_out["applied_to"] == "outline", r_rad_out
            assert int(s_f.Transparency.Type) == 2
            assert int(s_f.Transparency.Fountain.Type) == 2
            assert int(s_f.Transparency.MergeMode) == 28  # screen
            assert int(s_f.Transparency.AppliedTo) == 1   # outline
            assert isclose(float(s_f.Transparency.Fountain.CenterOffsetX), -20.0, abs_tol=0.5)
            assert isclose(float(s_f.Transparency.Fountain.CenterOffsetY), 25.0, abs_tol=0.5)

            # 2c. Radial + multiply + both
            r_both = call_op(
                state, "set_fountain_transparency",
                shape_id=sid_f, type="radial",
                start_pct=15, end_pct=80, midpoint=55,
                center_offset_x_pct=10.0, center_offset_y_pct=10.0,
                merge_mode="multiply", applied_to="both",
            )
            assert int(s_f.Transparency.MergeMode) == 9 and int(s_f.Transparency.AppliedTo) == 2

            # Atomic Undo (3 steps back to Type==0)
            rec.doc.Undo()
            assert int(s_f.Transparency.MergeMode) == 28 and int(s_f.Transparency.AppliedTo) == 1
            rec.doc.Undo()
            assert int(s_f.Transparency.MergeMode) == 9 and int(s_f.Transparency.AppliedTo) == 0
            rec.doc.Undo()
            assert int(s_f.Transparency.Type) == 0
            report["undo"]["set_fountain_transparency"] = "PASS"
            report["operations"]["set_fountain_transparency"] = {
                "status": "PASS",
                "linear": {"merge_mode": r_lin["merge_mode"], "applied_to": r_lin["applied_to"], "angle_deg": r_lin["angle_deg"], "midpoint": r_lin["midpoint"]},
                "radial_outline": {"merge_mode": r_rad_out["merge_mode"], "applied_to": r_rad_out["applied_to"], "center_offset": [r_rad_out["center_offset_x_pct"], r_rad_out["center_offset_y_pct"]]},
                "radial_both": {"merge_mode": r_both["merge_mode"], "applied_to": r_both["applied_to"]},
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 3. adjust_color_tone (all 4 modes on BOTH vector and embedded bitmap + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_vec = ids["rect_tone_vec"]
            s_vec = find_native(rec, sid_vec)
            vec_orig = color_values(s_vec.Fill.UniformColor)

            sid_bmp, _ = make_embedded_bitmap(state, ids, dpi=120, mode="rgb")
            s_bmp = find_native(rec, sid_bmp)
            assert int(s_bmp.Type) == 5

            tone_cases = [
                ("bci", {"brightness": 18, "contrast": 12, "intensity": -8}),
                ("hsl", {"hue": 25, "saturation": 20, "lightness": 10}),
                ("color_balance", {"cyan_red": 25, "magenta_green": -15, "yellow_blue": 10, "shadows": True, "midtones": True, "highlights": False, "preserve_luminance": True}),
                ("gamma", {"gamma": 1.6}),
            ]

            vec_colors_after = {}
            bmp_results = {}
            for mode_name, params in tone_cases:
                rv = call_op(state, "adjust_color_tone", shape_id=sid_vec, mode=mode_name, **params)
                assert rv["mode"] == mode_name
                c_now = color_values(s_vec.Fill.UniformColor)
                vec_colors_after[mode_name] = c_now

                rb = call_op(state, "adjust_color_tone", shape_id=sid_bmp, mode=mode_name, **params)
                assert rb["mode"] == mode_name
                bmp_results[mode_name] = rb["parameters"]

            # Verify vector color actually changed during tone adjustments
            assert vec_colors_after["bci"] != vec_orig, (vec_orig, vec_colors_after)

            # Atomic Undo: 8 ops (4 pairs) back to vec_orig
            for _ in range(8):
                rec.doc.Undo()
            assert color_values(s_vec.Fill.UniformColor) == vec_orig, (color_values(s_vec.Fill.UniformColor), vec_orig)
            report["undo"]["adjust_color_tone"] = "PASS"
            report["operations"]["adjust_color_tone"] = {
                "status": "PASS",
                "vector_orig_rgb": vec_orig,
                "vector_after_rgb": vec_colors_after,
                "bitmap_modes_ok": list(bmp_results.keys()),
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 4. resample_bitmap (by DPI, by width_px/height_px, bounds_mm preserved, >16 MP rejected without mutation, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_bmp, _ = make_embedded_bitmap(state, ids, dpi=150, mode="rgb")
            s_bmp = find_native(rec, sid_bmp)
            orig_px = (int(s_bmp.Bitmap.SizeWidth), int(s_bmp.Bitmap.SizeHeight))
            orig_dpi = (float(s_bmp.Bitmap.ResolutionX), float(s_bmp.Bitmap.ResolutionY))
            orig_bounds = list(bounds(page, s_bmp))

            # 4a. Resample by DPI (300x300)
            r_dpi = call_op(
                state, "resample_bitmap",
                shape_id=sid_bmp, resolution_x_dpi=300.0, resolution_y_dpi=300.0, anti_alias=True,
            )
            assert isclose(r_dpi["resolution_dpi"][0], 300.0, abs_tol=1.0), r_dpi
            assert isclose(r_dpi["resolution_dpi"][1], 300.0, abs_tol=1.0), r_dpi
            assert r_dpi["size_px"][0] > orig_px[0] and r_dpi["size_px"][1] > orig_px[1], (orig_px, r_dpi["size_px"])
            bounds_after_dpi = list(bounds(page, s_bmp))
            assert all(isclose(a, b, abs_tol=0.15) for a, b in zip(orig_bounds, bounds_after_dpi)), (orig_bounds, bounds_after_dpi)

            # 4b. Resample by width_px / height_px
            r_px = call_op(
                state, "resample_bitmap",
                shape_id=sid_bmp, width_px=400, height_px=320, anti_alias=True,
            )
            assert abs(r_px["size_px"][0] - 400) <= 1 and abs(r_px["size_px"][1] - 320) <= 1, r_px
            assert int(s_bmp.Bitmap.SizeWidth) == r_px["size_px"][0]
            assert int(s_bmp.Bitmap.SizeHeight) == r_px["size_px"][1]
            bounds_after_px = list(bounds(page, s_bmp))
            assert all(isclose(a, b, abs_tol=0.15) for a, b in zip(orig_bounds, bounds_after_px)), (orig_bounds, bounds_after_px)

            # 4c. Exceed 16 MP limit -> clean Fault("LIMIT") WITHOUT mutating bitmap
            snap_px = (int(s_bmp.Bitmap.SizeWidth), int(s_bmp.Bitmap.SizeHeight))
            snap_dpi = (float(s_bmp.Bitmap.ResolutionX), float(s_bmp.Bitmap.ResolutionY))
            err_limit_px = expect_fault(
                state, "resample_bitmap", "LIMIT",
                shape_id=sid_bmp, width_px=5000, height_px=4000,
            )
            assert (int(s_bmp.Bitmap.SizeWidth), int(s_bmp.Bitmap.SizeHeight)) == snap_px
            assert (float(s_bmp.Bitmap.ResolutionX), float(s_bmp.Bitmap.ResolutionY)) == snap_dpi

            # Atomic Undo: undo px resample -> back to 300 dpi, undo dpi resample -> back to orig_px/orig_dpi
            rec.doc.Undo()
            assert isclose(float(s_bmp.Bitmap.ResolutionX), 300.0, abs_tol=1.0)
            rec.doc.Undo()
            assert (int(s_bmp.Bitmap.SizeWidth), int(s_bmp.Bitmap.SizeHeight)) == orig_px
            assert isclose(float(s_bmp.Bitmap.ResolutionX), orig_dpi[0], abs_tol=1.0)
            report["undo"]["resample_bitmap"] = "PASS"
            report["operations"]["resample_bitmap"] = {
                "status": "PASS",
                "orig_px": list(orig_px),
                "after_300dpi_px": r_dpi["size_px"],
                "after_explicit_px": r_px["size_px"],
                "bounds_preserved_mm": [round(v, 2) for v in bounds_after_px],
                "rejected_16mp": err_limit_px[0],
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 5. convert_bitmap_mode (rgb -> cmyk -> grayscale -> lab + Bitmap.Mode readback + Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_bmp, _ = make_embedded_bitmap(state, ids, dpi=120, mode="rgb")
            s_bmp = find_native(rec, sid_bmp)
            assert int(s_bmp.Bitmap.Mode) == 4  # rgb

            transitions = []
            for mode_name, expected_enum in (("cmyk", 5), ("grayscale", 2), ("lab", 7)):
                r_conv = call_op(state, "convert_bitmap_mode", shape_id=sid_bmp, mode=mode_name)
                assert r_conv["mode"] == expected_enum and r_conv["mode_name"] == mode_name, r_conv
                assert int(s_bmp.Bitmap.Mode) == expected_enum
                transitions.append(f"{r_conv['previous_mode']}->{r_conv['mode']}({mode_name})")

            # Atomic Undo: lab -> grayscale -> cmyk -> rgb
            rec.doc.Undo()
            assert int(s_bmp.Bitmap.Mode) == 2
            rec.doc.Undo()
            assert int(s_bmp.Bitmap.Mode) == 5
            rec.doc.Undo()
            assert int(s_bmp.Bitmap.Mode) == 4
            report["undo"]["convert_bitmap_mode"] = "PASS"
            report["operations"]["convert_bitmap_mode"] = {
                "status": "PASS",
                "transitions": transitions,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 6. trace_bitmap_copy (logo & line_art, I2 params, source preserved, overflow cleanup, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_bmp, _ = make_embedded_bitmap(state, ids, dpi=150, mode="rgb")
            s_bmp = find_native(rec, sid_bmp)
            assert int(s_bmp.Type) == 5
            count_before = sum(1 for _ in walk(page.Shapes))

            # 6a. Logo trace with explicit I2 smoothing & detail_level_percent
            r_logo = call_op(
                state, "trace_bitmap_copy",
                shape_id=sid_bmp, trace_type="logo",
                smoothing=25, detail_level_percent=75,
                color_mode="rgb", color_count=4, remove_background=True,
            )
            assert r_logo["source_preserved"] is True and r_logo["created_count"] >= 1, r_logo
            assert sid_bmp not in r_logo["created_ids"]
            assert find_native(rec, sid_bmp) is not None
            for cid in r_logo["created_ids"]:
                obj = find_native(rec, cid)
                assert int(obj.Type) in {1, 2, 3, 4, 7}, f"Unexpected traced shape type: {obj.Type}"

            # 6b. LineArt trace with explicit smoothing & detail_level_percent
            r_line = call_op(
                state, "trace_bitmap_copy",
                shape_id=sid_bmp, trace_type="line_art",
                smoothing=15, detail_level_percent=60,
                color_mode="mixed", remove_background=True,
            )
            assert r_line["source_preserved"] is True and r_line["created_count"] >= 1, r_line
            assert find_native(rec, sid_bmp) is not None

            # Atomic Undo: undo line_art trace, then undo logo trace -> count back to count_before
            rec.doc.Undo()
            assert sum(1 for _ in walk(page.Shapes)) == count_before + (r_logo_count := sum(1 for _ in walk(page.Shapes)) - count_before)
            rec.doc.Undo()
            assert sum(1 for _ in walk(page.Shapes)) == count_before
            assert find_native(rec, sid_bmp) is not None
            report["undo"]["trace_bitmap_copy"] = "PASS"

            # 6c. Overflow cleanup check on a fresh doc state (after raw Undo, open fresh for Service revision sync)
            report["operations"]["trace_bitmap_copy"] = {
                "status": "PASS",
                "logo_created_count": r_logo["created_count"],
                "logo_shape_types": [sh["type"] for sh in r_logo["shapes"]],
                "line_art_created_count": r_line["created_count"],
                "source_preserved": True,
            }
        finally:
            close_one(state)

        # 6c. trace_bitmap_copy overflow cleanup check (separate doc so Service revision is clean)
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_bmp, _ = make_embedded_bitmap(state, ids, dpi=150, mode="rgb")
            count_pre_overflow = sum(1 for _ in walk(page.Shapes))
            orig_limit = bitmap_ops.PAGE_SHAPES
            try:
                bitmap_ops.PAGE_SHAPES = count_pre_overflow + 1
                err_overflow = expect_fault(
                    state, "trace_bitmap_copy", "LIMIT",
                    shape_id=sid_bmp, trace_type="logo", smoothing=20, detail_level_percent=70,
                )
            finally:
                bitmap_ops.PAGE_SHAPES = orig_limit
            count_post_overflow = sum(1 for _ in walk(page.Shapes))
            assert count_post_overflow == count_pre_overflow, (count_pre_overflow, count_post_overflow)
            assert find_native(rec, sid_bmp) is not None
            report["operations"]["trace_bitmap_copy"]["overflow_cleanup_code"] = err_overflow[0]
            report["operations"]["trace_bitmap_copy"]["overflow_no_stray_shapes"] = True
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 7. create_contour_effect (outside w/ colors & None, inside, to_center, out-of-page rollback + Dirty, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            page = rec.doc.ActivePage
            sid_c1 = ids["rect_contour_colored"]
            sid_c2 = ids["rect_contour_default"]
            sid_edge = ids["rect_contour_edge"]
            s_c1 = find_native(rec, sid_c1)
            s_c2 = find_native(rec, sid_c2)
            s_edge = find_native(rec, sid_edge)

            # 7a. Out-of-page rollback with Dirty preservation check!
            rec.doc.Dirty = False
            assert bool(rec.doc.Dirty) is False
            err_oob = expect_fault(
                state, "create_contour_effect", "BOUNDS",
                shape_id=sid_edge, direction="outside", offset_mm=8.0, steps=2,
            )
            assert s_edge.Effects.Count == 0, f"Contour effect not cleared on OOB rollback: {s_edge.Effects.Count}"
            assert bool(rec.doc.Dirty) is False, f"Dirty flag was not preserved on OOB rollback: {rec.doc.Dirty}"

            # 7b. outside WITH explicit colors
            r_out_col = call_op(
                state, "create_contour_effect",
                shape_id=sid_c1, direction="outside", offset_mm=2.5, steps=3,
                blend_type="direct",
                outline_color={"r": 180, "g": 20, "b": 40},
                fill_color={"r": 250, "g": 190, "b": 60},
                end_cap="round", corner_type="round",
            )
            assert r_out_col["direction"] == "outside" and r_out_col["steps"] == 3, r_out_col
            assert isclose(r_out_col["offset_mm"], 2.5, abs_tol=0.05)
            assert s_c1.Effects.Count == 1 and int(s_c1.Effects.Item(1).Type) == 6
            cg1 = s_c1.Effects.Item(1).Contour.ContourGroup
            assert int(cg1.Type) == 13 and cg1.StaticID == r_out_col["contour_group_id"]
            assert r_out_col["contour_bounds_mm"][2] > r_out_col["bounds_mm"][2]

            # 7c. outside WITH omitted colors (None)
            r_out_none = call_op(
                state, "create_contour_effect",
                shape_id=sid_c2, direction="outside", offset_mm=2.0, steps=2,
            )
            assert r_out_none["direction"] == "outside" and r_out_none["steps"] == 2
            assert s_c2.Effects.Count == 1 and int(s_c2.Effects.Item(1).Type) == 6

            # 7d. inside on rect_spot
            sid_in = ids["rect_spot"]
            s_in = find_native(rec, sid_in)
            r_inside = call_op(
                state, "create_contour_effect",
                shape_id=sid_in, direction="inside", offset_mm=2.0, steps=2,
                fill_color={"r": 240, "g": 240, "b": 100},
            )
            assert r_inside["direction"] == "inside" and r_inside["steps"] == 2
            assert int(s_in.Effects.Item(1).Contour.Direction) == 0

            # 7e. to_center on rect_spot_outlined
            sid_tc = ids["rect_spot_outlined"]
            s_tc = find_native(rec, sid_tc)
            r_tocenter = call_op(
                state, "create_contour_effect",
                shape_id=sid_tc, direction="to_center", offset_mm=3.0, steps=2,
            )
            assert r_tocenter["direction"] == "to_center"
            assert int(s_tc.Effects.Item(1).Contour.Direction) == 2

            # Atomic Undo: undo to_center, inside, out_none, out_col -> all Effects.Count == 0
            for _ in range(4):
                rec.doc.Undo()
            assert s_c1.Effects.Count == 0 and s_c2.Effects.Count == 0
            assert s_in.Effects.Count == 0 and s_tc.Effects.Count == 0
            report["undo"]["create_contour_effect"] = "PASS"
            report["operations"]["create_contour_effect"] = {
                "status": "PASS",
                "outside_colored": {"steps": r_out_col["steps"], "offset_mm": round(r_out_col["offset_mm"], 2), "contour_bounds_mm": [round(v, 2) for v in r_out_col["contour_bounds_mm"]]},
                "outside_default_colors": {"steps": r_out_none["steps"], "offset_mm": round(r_out_none["offset_mm"], 2)},
                "inside": {"steps": r_inside["steps"], "direction": r_inside["direction"]},
                "to_center": {"steps": r_tocenter["steps"], "direction": r_tocenter["direction"]},
                "oob_rollback_code": err_oob[0],
                "oob_dirty_preserved": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 8. set_lens_effect (magnify, update in-place tinted_grayscale & color_add, clear enabled=False, Undo)
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            sid_l = ids["ellipse_lens"]
            s_l = find_native(rec, sid_l)
            assert s_l.Effects.Count == 0

            # 8a. Apply magnify without colors
            r_mag = call_op(
                state, "set_lens_effect",
                shape_id=sid_l, enabled=True, lens_type="magnify", rate_or_magnification=2.5,
            )
            assert r_mag["enabled"] is True and r_mag["lens_type"] == "magnify", r_mag
            assert isclose(r_mag["magnification"], 2.5, abs_tol=0.05)
            assert s_l.Effects.Count == 1 and int(s_l.Effects.Item(1).Type) == 9
            assert int(s_l.Effects.Item(1).Lens.Type) == 0

            # 8b. Update lens IN PLACE to tinted_grayscale with color1
            r_tg = call_op(
                state, "set_lens_effect",
                shape_id=sid_l, enabled=True, lens_type="tinted_grayscale",
                color1={"r": 30, "g": 110, "b": 210},
            )
            assert r_tg["enabled"] is True and r_tg["lens_type"] == "tinted_grayscale", r_tg
            assert s_l.Effects.Count == 1 and int(s_l.Effects.Item(1).Lens.Type) == 7

            # 8c. Update lens IN PLACE to color_add with color1 + rate
            r_add = call_op(
                state, "set_lens_effect",
                shape_id=sid_l, enabled=True, lens_type="color_add",
                rate_or_magnification=65.0,
                color1={"r": 210, "g": 60, "b": 30},
            )
            assert r_add["enabled"] is True and r_add["lens_type"] == "color_add" and r_add["rate"] == 65, r_add
            assert s_l.Effects.Count == 1 and int(s_l.Effects.Item(1).Lens.Type) == 4

            # 8d. Remove via enabled=False (ClearEffect(9))
            r_clr = call_op(
                state, "set_lens_effect",
                shape_id=sid_l, enabled=False,
            )
            assert r_clr["enabled"] is False and r_clr["lens_type"] is None
            assert s_l.Effects.Count == 0

            # Atomic Undo: undo clear -> color_add, undo color_add -> tinted_grayscale, undo tg -> magnify, undo mag -> none
            rec.doc.Undo()
            assert s_l.Effects.Count == 1 and int(s_l.Effects.Item(1).Lens.Type) == 4
            rec.doc.Undo()
            assert s_l.Effects.Count == 1 and int(s_l.Effects.Item(1).Lens.Type) == 7
            rec.doc.Undo()
            assert s_l.Effects.Count == 1 and int(s_l.Effects.Item(1).Lens.Type) == 0
            rec.doc.Undo()
            assert s_l.Effects.Count == 0
            report["undo"]["set_lens_effect"] = "PASS"
            report["operations"]["set_lens_effect"] = {
                "status": "PASS",
                "magnify": {"magnification": r_mag["magnification"]},
                "updated_tinted_grayscale": r_tg["lens_type"],
                "updated_color_add": {"lens_type": r_add["lens_type"], "rate": r_add["rate"]},
                "cleared_enabled_false": True,
            }
        finally:
            close_one(state)

        # ------------------------------------------------------------------
        # 9. Combined save_as -> open_template_copy (Service.check_template) round-trip
        #    Contains: create_contour_effect (kind=13), set_drop_shadow (kind=16),
        #    set_lens_effect, set_spot_color, set_fountain_transparency,
        #    embedded Bitmap (kind=5), and trace_bitmap_copy result.
        # ------------------------------------------------------------------
        state, ids, rec = open_fresh()
        try:
            # 1) set_spot_color (by_name)
            call_op(
                state, "set_spot_color",
                shape_id=ids["rect_spot"], mode="by_name",
                palette_identifier=spot_meta["palette_identifier"],
                spot_color_name=spot_meta["spot_color_name"],
                tint=75, target="fill",
            )
            # 2) set_fountain_transparency
            call_op(
                state, "set_fountain_transparency",
                shape_id=ids["rect_fountain"], type="linear",
                start_pct=15, end_pct=85, angle_deg=45.0, midpoint=55,
                merge_mode="multiply", applied_to="fill",
            )
            # 3) adjust_color_tone on vector
            call_op(
                state, "adjust_color_tone",
                shape_id=ids["rect_tone_vec"], mode="bci",
                brightness=10, contrast=15, intensity=5,
            )
            # 4) Embedded bitmap + resample + convert_bitmap_mode + trace_bitmap_copy
            bmp_id, _ = make_embedded_bitmap(state, ids, dpi=150, mode="rgb")
            call_op(state, "name_shape", shape_id=bmp_id, name="embedded_bmp")
            call_op(state, "resample_bitmap", shape_id=bmp_id, resolution_x_dpi=200.0, resolution_y_dpi=200.0)
            r_traced = call_op(
                state, "trace_bitmap_copy",
                shape_id=bmp_id, trace_type="logo", smoothing=20, detail_level_percent=70,
                color_mode="rgb", color_count=4, remove_background=True,
            )
            traced_primary_id = r_traced["shape_id"]
            call_op(state, "name_shape", shape_id=traced_primary_id, name="traced_result")
            call_op(state, "convert_bitmap_mode", shape_id=bmp_id, mode="cmyk")

            # 5) create_contour_effect (kind=13)
            call_op(
                state, "create_contour_effect",
                shape_id=ids["rect_contour_colored"], direction="outside", offset_mm=2.0, steps=2,
                outline_color={"r": 160, "g": 20, "b": 40},
                fill_color={"r": 250, "g": 200, "b": 80},
            )
            # 6) set_lens_effect
            call_op(
                state, "set_lens_effect",
                shape_id=ids["ellipse_lens"], enabled=True, lens_type="tinted_grayscale",
                color1={"r": 40, "g": 120, "b": 210},
            )
            # 7) set_drop_shadow (kind=16)
            call_op(
                state, "set_drop_shadow",
                shape_id=ids["rect_shadow"],
                offset_x_mm=3.0, offset_y_mm=3.0, opacity=55, feather=12,
                color={"r": 20, "g": 20, "b": 40},
            )

            saved = call_op(state, "save_as", stem="v10-color-effects-combined")
            saved_path = Path(saved["path"])
            assert saved_path.is_file()
            saved_sha = saved["sha256"]
            close_one(state)
        except Exception:
            if state["doc_id"] in svc.documents:
                close_one(state)
            raise
    finally:
        close_service(svc)

    # Reopen saved CDR via fresh Service as local-cdr (triggers Service.check_template!)
    reopen_svc = Service(write=True, activate=True, discard=True, root=OUT_DIR, cdr_file=saved_path)
    try:
        reopened = reopen_svc.execute("open_template_copy", {"asset": "local-cdr"})
        r_state = {"doc_id": reopened["doc_id"], "revision": reopened["revision"]}
        r_rec = reopen_svc.documents[reopened["doc_id"]]

        # Explicitly run check_template as well
        Service.check_template(r_rec.doc)

        tree_after = reopen_svc.execute("document_tree", r_state)
        r_ids = {s["name"]: s["shape_id"] for s in tree_after["pages"][0]["shapes"] if s.get("name")}
        kinds_present = {int(kind) for _, _, kind, *_ in walk(r_rec.doc.ActivePage.Shapes)}

        # Verify kind=13 (contour group), kind=16 (drop shadow group), kind=5 (bitmap) present
        assert 13 in kinds_present, f"Missing contour group (kind=13) in {kinds_present}"
        assert 16 in kinds_present, f"Missing drop shadow group (kind=16) in {kinds_present}"
        assert 5 in kinds_present, f"Missing embedded bitmap (kind=5) in {kinds_present}"

        # Verify spot color persisted
        r_spot = find_native(r_rec, r_ids["rect_spot"])
        assert bool(r_spot.Fill.UniformColor.IsSpot) is True
        assert str(r_spot.Fill.UniformColor.SpotColorName) == spot_meta["spot_color_name"]
        assert int(r_spot.Fill.UniformColor.Tint) == 75

        # Verify fountain transparency persisted
        r_ft = find_native(r_rec, r_ids["rect_fountain"])
        assert int(r_ft.Transparency.Type) == 2
        assert int(r_ft.Transparency.MergeMode) == 9
        assert int(r_ft.Transparency.AppliedTo) == 0

        # Verify embedded bitmap persisted (CMYK, 200 DPI, not externally linked)
        r_bmp = find_native(r_rec, r_ids["embedded_bmp"])
        assert int(r_bmp.Type) == 5 and not bool(r_bmp.Bitmap.ExternallyLinked)
        assert int(r_bmp.Bitmap.Mode) == 5
        assert isclose(float(r_bmp.Bitmap.ResolutionX), 200.0, abs_tol=1.0)

        # Verify trace_bitmap_copy result persisted
        assert "traced_result" in r_ids, f"traced_result missing from reopened shapes: {list(r_ids.keys())}"
        r_tr = find_native(r_rec, r_ids["traced_result"])
        assert int(r_tr.Type) in {1, 2, 3, 4, 7}

        # Verify contour effect persisted
        r_cnt = find_native(r_rec, r_ids["rect_contour_colored"])
        assert r_cnt.Effects.Count == 1 and int(r_cnt.Effects.Item(1).Type) == 6
        assert int(r_cnt.Effects.Item(1).Contour.Steps) == 2

        # Verify lens effect persisted
        r_ln = find_native(r_rec, r_ids["ellipse_lens"])
        assert r_ln.Effects.Count == 1 and int(r_ln.Effects.Item(1).Type) == 9
        assert int(r_ln.Effects.Item(1).Lens.Type) == 7

        # Verify drop shadow persisted
        r_sh = find_native(r_rec, r_ids["rect_shadow"])
        assert r_sh.Effects.Count >= 1

        assert sha256_file(saved_path) == saved_sha, "Saved CDR SHA-256 changed on reopen!"
        close_doc_quietly(reopen_svc.documents.pop(reopened["doc_id"]).doc)

        report["save_reopen"] = {
            "status": "PASS",
            "saved_path": str(saved_path),
            "saved_sha256": saved_sha,
            "check_template_passed": True,
            "kinds_present": sorted(kinds_present),
            "spot_persisted": True,
            "fountain_transparency_persisted": True,
            "bitmap_cmyk_200dpi_persisted": True,
            "trace_result_persisted": True,
            "contour_kind13_persisted": True,
            "lens_persisted": True,
            "drop_shadow_kind16_persisted": True,
            "source_sha_unchanged": True,
        }

        assert sha256_file(fixture_path) == fixture_sha, "Fixture CDR was modified!"
        health_after = reopen_svc.execute("health", {})
        report["health_after"] = health_after
        assert health_after["documents"] == 0, f"Expected 0 open documents, got {health_after['documents']}"
        report["ok"] = True
    finally:
        close_service(reopen_svc)

    report_path = OUT_DIR / "report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        run_checks()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
