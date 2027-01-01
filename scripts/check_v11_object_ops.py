"""Live CorelDRAW 2025 (v26.2) verification for all 19 v1.1.0 Block A operations and fast GDI fonts."""
import json
from math import isclose
from pathlib import Path
import tempfile
import time

from corelx.model import Fault
from corelx.service import Service

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test-output"
OUT.mkdir(exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="v11-live-", dir=OUT))


def call(svc, state, op, **args):
    payload = {**args}
    if state is not None and "doc_id" not in payload:
        payload["doc_id"] = state["doc_id"]
        payload["revision"] = state["revision"]
    res = svc.execute(op, payload)
    if state is not None and isinstance(res, dict) and "revision" in res:
        state["revision"] = res["revision"]
    return res


def run():
    svc = Service(write=True, activate=True, discard=True, root=WORK)
    try:
        health0 = svc.execute("health", {})
        initial_docs = health0["documents"]

        # 1. Fast GDI font enumeration
        t0 = time.perf_counter()
        fonts = svc.execute("list_fonts", {"query": "Arial", "offset": 0, "limit": 20})
        font_ms = (time.perf_counter() - t0) * 1000.0
        assert fonts["total"] >= 1 and any(f.casefold() == "arial" for f in fonts["fonts"]), fonts

        # 2. convert_colors (read-only, no doc_id)
        cc = svc.execute("convert_colors", {"values": ["#FF0000", "cmyk:100,0,0,0"], "target": "cmyk"})
        assert cc["count"] == 2 and cc["results"][0]["output"]["mode"] == "cmyk", cc
        cc_rgb = svc.execute("convert_colors", {"values": ["cmyk:0,100,100,0"], "target": "rgb"})
        assert cc_rgb["count"] == 1 and cc_rgb["results"][0]["output"]["mode"] == "rgb", cc_rgb

        # 3. list_arrowheads (read-only, no doc_id)
        ah_all = svc.execute("list_arrowheads", {"query": "", "offset": 0, "limit": 10})
        assert ah_all["total"] >= 10 and len(ah_all["arrowheads"]) == 10, ah_all
        ah_one = svc.execute("list_arrowheads", {"query": ah_all["arrowheads"][0]["name"], "offset": 0, "limit": 5})
        assert ah_one["total"] >= 1, ah_one

        # Create isolated scratch document
        created = svc.execute("create_document", {"width_mm": 200.0, "height_mm": 150.0})
        state = {"doc_id": created["doc_id"], "revision": created["revision"]}

        # 4. Shapes + diff_page snapshot/diff + delete_shape
        r1 = call(svc, state, "create_rectangle", x_mm=10, y_mm=10, width_mm=25, height_mm=15,
                  fill={"color": {"r": 220, "g": 40, "b": 40}}, outline={"color": {"r": 20, "g": 20, "b": 20}, "width_mm": 0.5})
        r2 = call(svc, state, "create_rectangle", x_mm=45, y_mm=10, width_mm=25, height_mm=15)
        t1 = call(svc, state, "create_text", x_mm=10, y_mm=35, text="Red World and World")

        snap = call(svc, state, "diff_page", action="snapshot")
        assert snap["shape_count"] == 3 and snap["baseline_saved"], snap

        # Format first word "Red" in pure red, then test replace_text preserves inline color!
        call(svc, state, "format_text_range", shape_id=t1["shape_id"], start=0, end=3, fill={"r": 255, "g": 0, "b": 0}, bold=True)
        rep = call(svc, state, "replace_text", find="World", replacement="CorelX", case_sensitive=True)
        assert rep["replacements"] == 2 and len(rep["shapes"]) == 1, rep
        # Verify inline red color survived on "Red" directly in COM
        rec = svc.documents[state["doc_id"]]
        txt_obj = next(s for s in rec.doc.ActivePage.Shapes if int(s.StaticID) == t1["shape_id"])
        assert txt_obj.Text.Story.Text == "Red CorelX and CorelX", repr(txt_obj.Text.Story.Text)
        c_red = txt_obj.Text.Story.Range(0, 3).Fill.UniformColor
        assert (int(c_red.RGBRed), int(c_red.RGBGreen), int(c_red.RGBBlue)) == (255, 0, 0), (c_red.RGBRed, c_red.RGBGreen, c_red.RGBBlue)

        # Move r1, add temp shape, check diff_page, then delete temp shape
        call(svc, state, "move_shape", shape_id=r1["shape_id"], x_mm=15, y_mm=12)
        r_tmp = call(svc, state, "create_rectangle", x_mm=150, y_mm=10, width_mm=15, height_mm=10)
        d1 = call(svc, state, "diff_page", action="diff", update_baseline=True)
        assert [x["shape_id"] for x in d1["added"]] == [r_tmp["shape_id"]], d1
        assert any(x["shape_id"] == r1["shape_id"] for x in d1["moved_or_resized"]), d1
        assert any(x["shape_id"] == t1["shape_id"] and x["after"] == "Red CorelX and CorelX" for x in d1["text_changed"]), d1

        del_s = call(svc, state, "delete_shape", shape_ids=[r_tmp["shape_id"]])
        assert del_s["deleted_ids"] == [r_tmp["shape_id"]] and del_s["count"] == 1, del_s
        d2 = call(svc, state, "diff_page", action="diff", update_baseline=True)
        assert [x["shape_id"] for x in d2["removed"]] == [r_tmp["shape_id"]], d2

        # 5. copy_properties (r1 -> r2)
        cp = call(svc, state, "copy_properties", source_id=r1["shape_id"], target_ids=[r2["shape_id"]], fill=True, outline=True, text=False)
        assert cp["mask"] == 7 and cp["target_ids"] == [r2["shape_id"]], cp
        r2_info = call(svc, state, "inspect_owned_shape", shape_id=r2["shape_id"])
        assert r2_info["fill"] == {"r": 220, "g": 40, "b": 40}, r2_info

        # 6. set_locked (lock -> delete refused -> unlock)
        lk = call(svc, state, "set_locked", shape_ids=[r2["shape_id"]], locked=True)
        assert lk["locked"] is True and lk["count"] == 1, lk
        try:
            call(svc, state, "delete_shape", shape_ids=[r2["shape_id"]])
            raise AssertionError("Expected CONTEXT fault on locked shape")
        except Fault as exc:
            assert exc.code == "CONTEXT", exc.code
        ulk = call(svc, state, "set_locked", shape_ids=[r2["shape_id"]], locked=False)
        assert ulk["locked"] is False and ulk["count"] == 1, ulk

        # 7. select_shapes + zoom_view
        sel_set = call(svc, state, "select_shapes", action="set", shape_ids=[r1["shape_id"], r2["shape_id"]])
        assert set(sel_set["shape_ids"]) == {r1["shape_id"], r2["shape_id"]}, sel_set
        z_sel = call(svc, state, "zoom_view", target="selection")
        assert z_sel["zoom_percent"] > 10.0, z_sel
        z_pct = call(svc, state, "zoom_view", target="percent", percent=150.0)
        assert isclose(z_pct["zoom_percent"], 150.0, abs_tol=1.0), z_pct
        z_pg = call(svc, state, "zoom_view", target="page")
        assert z_pg["zoom_percent"] > 1.0, z_pg
        sel_clr = call(svc, state, "select_shapes", action="clear")
        assert sel_clr["selected_count"] == 0, sel_clr
        sel_all = call(svc, state, "select_shapes", action="all")
        assert sel_all["selected_count"] >= 3, sel_all

        # 8. set_outline_arrow (apply & clear via ArrowHeads.Item(0))
        line = call(svc, state, "create_path", start={"x_mm": 10, "y_mm": 55},
                    segments=[{"end": {"x_mm": 70, "y_mm": 55}}], closed=False,
                    outline={"color": {"r": 0, "g": 0, "b": 0}, "width_mm": 0.8})
        arr_on = call(svc, state, "set_outline_arrow", shape_id=line["shape_id"], start_arrow=2, end_arrow="Arrowhead 1")
        assert arr_on["start_arrow_index"] == 2 and arr_on["end_arrow_index"] == 1, arr_on
        arr_off = call(svc, state, "set_outline_arrow", shape_id=line["shape_id"], start_arrow="none", end_arrow=0)
        assert arr_off["start_arrow_index"] == 0 and arr_off["end_arrow_index"] == 0, arr_off

        # 9. place_text_inside
        box = call(svc, state, "create_rectangle", x_mm=10, y_mm=65, width_mm=55, height_mm=30)
        tin = call(svc, state, "create_text", x_mm=15, y_mm=105, text="Paragraph placed inside container")
        pti = call(svc, state, "place_text_inside", text_id=tin["shape_id"], container_id=box["shape_id"])
        assert pti["placed"] is True and pti["container_id"] == box["shape_id"], pti

        # 10. clone_shape
        cl = call(svc, state, "clone_shape", shape_id=r1["shape_id"], offset_x_mm=70.0, offset_y_mm=0.0)
        assert cl["clone_id"] != r1["shape_id"], cl
        assert isclose(cl["bounds_mm"][0], 85.0, abs_tol=0.1) and isclose(cl["bounds_mm"][1], 12.0, abs_tol=0.1), cl

        # 11. extrude_shape + save_as/open_template_copy round-trip (kind=11) + clear_effect(separate=True)
        r_ext = call(svc, state, "create_rectangle", x_mm=80, y_mm=65, width_mm=25, height_mm=18,
                     fill={"color": {"r": 40, "g": 120, "b": 200}})
        ext = call(svc, state, "extrude_shape", shape_id=r_ext["shape_id"], extrude_type="small_back", depth=12.0, vp_x_mm=125.0, vp_y_mm=55.0)
        assert ext["applied"] is True, ext

        # Save and reopen template containing extrude group (kind=11)
        saved = call(svc, state, "save_as", stem="v11_extrude")
        reopened = svc.execute("open_template_copy", {"asset": saved["template_asset"]})
        assert reopened["doc_id"] != state["doc_id"], reopened

        # Separate extrude on original doc
        sep = call(svc, state, "clear_effect", shape_id=r_ext["shape_id"], effect="extrude", separate=True)
        assert sep["cleared_count"] == 1 and sep["remaining_effects"] == 0, sep

        # 12. distort_shape (push_pull, twister, zipper) + clear_effect(clear)
        for idx, (dtype, x0) in enumerate([("push_pull", 120), ("twister", 148), ("zipper", 174)]):
            rd = call(svc, state, "create_rectangle", x_mm=x0, y_mm=65, width_mm=20, height_mm=18)
            dr = call(svc, state, "distort_shape", shape_id=rd["shape_id"], distort_type=dtype, amplitude=15, angle_deg=45.0, frequency=4)
            assert dr["applied"] is True and dr["distort_type"] == dtype, dr
            if idx == 0:
                clr = call(svc, state, "clear_effect", shape_id=rd["shape_id"], effect="distortion", separate=False)
                assert clr["cleared_count"] == 1 and clr["remaining_effects"] == 0, clr

        # 13. delete_guides (H=0, V=1, Slanted=2)
        call(svc, state, "create_guide", orientation="horizontal", position_mm=25.0)
        call(svc, state, "create_guide", orientation="vertical", position_mm=40.0)
        call(svc, state, "create_angled_guide", x_mm=50.0, y_mm=50.0, angle_deg=45.0)
        dg_h = call(svc, state, "delete_guides", scope="horizontal")
        assert dg_h == {"scope": "horizontal", "removed": 1, "remaining": 2, "doc_id": state["doc_id"], "revision": state["revision"]}, dg_h
        dg_v = call(svc, state, "delete_guides", scope="vertical")
        assert dg_v["removed"] == 1 and dg_v["remaining"] == 1, dg_v
        dg_s = call(svc, state, "delete_guides", scope="slanted")
        assert dg_s["removed"] == 1 and dg_s["remaining"] == 0, dg_s

        # 14. delete_layer (active fallback + refuse last layer)
        call(svc, state, "create_layer", name="TempLayer")
        dl = call(svc, state, "delete_layer", name="TempLayer")
        assert dl["deleted_layer"] == "TempLayer" and dl["active_layer"] != "TempLayer", dl
        try:
            call(svc, state, "delete_layer", name=dl["active_layer"])
            raise AssertionError("Expected INVALID on last editable layer")
        except Fault as exc:
            assert exc.code == "INVALID", exc.code

        # 15. copy_to_page + delete_page
        call(svc, state, "add_page", width_mm=200.0, height_mm=150.0, name="Page 2")
        ctp = call(svc, state, "copy_to_page", shape_ids=[r1["shape_id"]], from_page=1, to_page=2)
        assert len(ctp["copied"]) == 1 and isclose(ctp["copied"][0]["bounds_mm"][0], 15.0, abs_tol=0.1), ctp
        dp = call(svc, state, "delete_page", page_index=2)
        assert dp["deleted_page"] == 2 and dp["remaining_pages"] == 1, dp
        try:
            call(svc, state, "delete_page", page_index=1)
            raise AssertionError("Expected INVALID on last page")
        except Fault as exc:
            assert exc.code == "INVALID", exc.code

        report = {
            "ok": True,
            "corel_version": health0["version"],
            "gdi_list_fonts_ms": round(font_ms, 2),
            "arrowheads_total": ah_all["total"],
            "ops_verified": 19,
            "workspace": str(WORK),
        }
        (WORK / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
    finally:
        svc.close()

    # Verify zero leaked documents
    check = Service(write=False, activate=True, root=WORK)
    try:
        after_docs = check.execute("health", {})["documents"]
        assert after_docs == initial_docs, (initial_docs, after_docs)
    finally:
        check.close()


if __name__ == "__main__":
    run()
