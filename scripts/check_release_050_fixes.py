"""Reproduce the four 0.5.0 regression fixes on newly generated CDR fixtures.
Run in an interactive Windows session with no user CDRs open.
"""
import asyncio
import hashlib
import tempfile
import json
import math
import shutil
import sys
import time
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = ROOT / "test-output"
sys.path.insert(0, str(ROOT))


def build_fixtures(out):
    """Generate only synthetic artwork, using the normal exclusive COM lease."""
    import pythoncom
    from corelx.draw import Draw

    fixture_dir = out / "fixtures"
    (fixture_dir / "extensions").mkdir(parents=True)
    (out / "exports_extensions").mkdir()
    pythoncom.CoInitialize()
    draw = None
    doc = None
    try:
        draw = Draw("activate")
        app = draw.app
        if app.Documents.Count:
            raise RuntimeError("Close user documents before running this synthetic proof.")

        def rect(layer, page, x, y, w, h, name, rgb=None):
            shape = layer.CreateRectangle2(page.LeftX+x, page.TopY-y-h, w, h)
            shape.Name = name
            shape.Outline.SetNoOutline()
            if rgb is not None:
                shape.Fill.ApplyUniformFill(app.CreateRGBColor(*rgb))
            return shape

        def next_page(name, w, h):
            page = doc.AddPages(1)
            page.Activate()
            page.Name = name
            page.SetSize(w, h)
            return page

        def save(path):
            nonlocal doc
            doc.Pages.Item(1).Activate()
            doc.SaveAs(str(path), draw.cdr_options())
            assert path.is_file()
            doc.Dirty = False
            doc.Close()
            doc = None

        # Hidden but printable layer and invisible object should not affect
        # default extents, while the opt-in reports all local artwork.
        doc = draw.create(100, 80)
        doc.MasterPage.Bleed = 3.0
        page = doc.ActivePage
        page.Name = "BleedTestP1"
        layer = page.ActiveLayer
        rect(layer, page, -2, 10, 10, 10, "Left2mm")
        rect(layer, page, 95, 10, 10, 10, "Right5mm")
        rect(layer, page, -30, 10, 10, 10, "HiddenObjFar").Visible = False
        hidden = page.CreateLayer("HiddenButPrintable")
        rect(hidden, page, 140, 10, 10, 10, "OnHiddenPrintableLayer")
        hidden.Visible = False
        hidden.Printable = True
        nonprint = page.CreateLayer("VisibleNonPrintable")
        rect(nonprint, page, 10, 110, 10, 10, "OnNonPrintableLayer")
        nonprint.Visible = True
        nonprint.Printable = False
        layer.Activate()
        next_page("TrulyEmpty", 100, 80)
        page = next_page("NormalP3", 120, 90)
        rect(page.ActiveLayer, page, 20, 20, 30, 20, "P3Box")
        save(fixture_dir / "diag_empty_and_bleed.cdr")

        # A local empty page must have no local bounds even with master art.
        doc = draw.create(200, 150)
        page = doc.ActivePage
        page.Name = "MainDiag"
        rect(page.ActiveLayer, page, 10, 10, 40, 30, "Local")
        master = doc.MasterPage.CreateLayer("MasterArt")
        rect(master, page, 5, 5, 8, 8, "MasterMark", (128, 128, 128))
        next_page("EmptyPage", 100, 80)
        save(fixture_dir / "diag_master.cdr")

        # Overlap marker and bleed background on the same layer on page 1
        # and across separate layers on page 2.
        doc = draw.create(60, 40)
        page = doc.ActivePage
        page.Name = "Card2mm"
        rect(page.ActiveLayer, page, -2, -2, 64, 44, "BleedBg2mm", (235,235,210))
        rect(page.ActiveLayer, page, 4, 4, 10, 10, "RedMarkerP1", (230,20,20))
        page = next_page("Tag3mm", 50, 30)
        rect(page.ActiveLayer, page, -3, -3, 56, 36, "BleedBg3mm", (210,235,235))
        marker_layer = page.CreateLayer("Marker overlay")
        marker_layer.Activate()
        rect(marker_layer, page, 4, 4, 8, 8, "BlueMarkerP2", (20,50,230))
        page = next_page("TrimOnly", 60, 40)
        rect(page.ActiveLayer, page, 4, 4, 52, 32, "TrimBox", (40,180,70))
        save(fixture_dir / "extensions" / "src_impose_bleed.cdr")
        assert app.Documents.Count == 0
    finally:
        if doc is not None:
            doc.Dirty = False
            doc.Close()
        if draw is not None:
            draw.lease.Close()
        pythoncom.CoUninitialize()


async def run_mcp(args_extra, fn):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "corelx.mcp_server", "--activate", "--allow-test-write", "--discard-tests", *args_extra],
        cwd=str(ROOT),
    )
    with patch("mcp.client.stdio.PROCESS_TERMINATION_TIMEOUT", 60):
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            async def call(op, args):
                r = await client.call_tool(op, args)
                payload = json.loads(r.content[0].text)
                assert payload == r.structuredContent
                return payload
            return await fn(call)


def dump_zorder(path: Path):
    import pythoncom
    from win32com.client import dynamic
    pythoncom.CoInitialize()
    try:
        app = dynamic.Dispatch("CorelDRAW.Application")
        doc = app.OpenDocument(str(path))
        try:
            doc.Unit = 3
            p = doc.Pages.Item(1)
            return [(p.Shapes.Item(i).Name, p.Shapes.Item(i).ZOrder) for i in range(1, p.Shapes.Count + 1)]
        finally:
            doc.Dirty = False
            doc.Close()
    finally:
        pythoncom.CoUninitialize()


async def main():
    global AUDIT_DIR, OUT_JSON
    OUTPUT_ROOT.mkdir(exist_ok=True)
    AUDIT_DIR = Path(tempfile.mkdtemp(prefix="release-050-regression-", dir=OUTPUT_ROOT))
    OUT_JSON = AUDIT_DIR / "verify_4_fixes.json"
    build_fixtures(AUDIT_DIR)
    hashes_before = {str(f): hashlib.sha256(f.read_bytes()).hexdigest()
                     for f in (AUDIT_DIR / "fixtures").rglob("*.cdr")}
    report = {}

    # 1. Verify BUG-02: move_page on default auto-named "Page 1" + round-trip back!
    async def test_bug02(call):
        d = await call("create_document", {"width_mm": 100, "height_mm": 80})
        st = {"doc_id": d["data"]["doc_id"], "revision": d["data"]["revision"]}
        r = await call("create_rectangle", {**st, "x_mm": 10, "y_mm": 10, "width_mm": 20, "height_mm": 15})
        st["revision"] = r["data"]["revision"]
        p2 = await call("add_page", {**st, "width_mm": 90, "height_mm": 70, "name": "NamedP2"})
        st["revision"] = p2["data"]["revision"]
        # Move NamedP2 (2) -> 1; default "Page 1" shifts to index 2 and Corel auto-renames it to "Page 2"
        m1 = await call("move_page", {**st, "page": 2, "target_page": 1})
        assert m1["ok"], m1
        st["revision"] = m1["data"]["revision"]
        # Confirm handle is NOT blocked: read layers AND move NamedP2 back 1 -> 2!
        ly = await call("inspect_layers", st)
        assert ly["ok"], ly
        m2 = await call("move_page", {**st, "page": 1, "target_page": 2})
        assert m2["ok"], m2
        st["revision"] = m2["data"]["revision"]
        sv = await call("save_as", {**st, "stem": "bug02-repro"})
        assert sv["ok"], sv
        return {
            "status": "PASS",
            "after_move_2_to_1": m1["data"],
            "after_move_1_to_2": m2["data"],
            "reopened_saved_ok": sv["data"]["reopened"],
        }
    report["BUG-02_move_page_default_names"] = await run_mcp([], test_bug02)
    time.sleep(1.5)

    # 2. Verify BUG-03: inspect_page_extents on diag_empty_and_bleed.cdr and diag_master.cdr
    diag2 = AUDIT_DIR / "fixtures" / "diag_empty_and_bleed.cdr"
    diag1 = AUDIT_DIR / "fixtures" / "diag_master.cdr"

    async def test_bug03_bleed(call):
        op = await call("open_template_copy", {"asset": "local-cdr"})
        st = {"doc_id": op["data"]["doc_id"], "revision": op["data"]["revision"]}
        ep = await call("inspect_page_extents", {**st, "include_nonprintable": False})
        ea = await call("inspect_page_extents", {**st, "include_nonprintable": True})
        pf = await call("preflight_document", {**st, "minimum_dpi": 150, "detailed": True})
        p1p = ep["data"]["items"][0]
        p2p = ep["data"]["items"][1]
        p1a = ea["data"]["items"][0]
        ok = (
            all(math.isclose(a, b, abs_tol=0.05) for a, b in zip(p1p["bounds_mm"], [-2.0, 10.0, 107.0, 10.0]))
            and math.isclose(p1p["outside_trim_mm"]["right"], 5.0, abs_tol=0.05)
            and math.isclose(p1p["outside_bleed_mm"]["right"], 2.0, abs_tol=0.05)
            and p2p["bounds_mm"] is None
            and math.isclose(p1a["outside_trim_mm"]["right"], 50.0, abs_tol=0.05)
            and math.isclose(p1a["outside_trim_mm"]["bottom"], 40.0, abs_tol=0.05)
            and pf["data"]["details"]["outside_trim_total"] == 2
        )
        return {"status": "PASS" if ok else "FAIL", "p1_printable": p1p, "p2_printable": p2p, "p1_all": p1a}

    report["BUG-03a_hidden_printable_layer"] = await run_mcp(["--cdr-file", str(diag2)], test_bug03_bleed)
    time.sleep(1.5)

    async def test_bug03_master(call):
        op = await call("open_template_copy", {"asset": "local-cdr"})
        st = {"doc_id": op["data"]["doc_id"], "revision": op["data"]["revision"]}
        e_p1_active = await call("inspect_page_extents", {**st})
        act = await call("activate_page", {**st, "page": 2})
        st["revision"] = act["data"]["revision"]
        e_p2_active = await call("inspect_page_extents", {**st})
        # Page 2 has zero local shapes (only MasterPage art) -> bounds_mm must be None and identical regardless of active page!
        p2_a = e_p1_active["data"]["items"][1]
        p2_b = e_p2_active["data"]["items"][1]
        same_regardless_of_active = (e_p1_active["data"]["items"] == e_p2_active["data"]["items"])
        ok = same_regardless_of_active and p2_a["bounds_mm"] is None
        return {"status": "PASS" if ok else "FAIL", "same_regardless_of_active": same_regardless_of_active, "p2": p2_a}

    report["BUG-03b_master_inactive_page_invariance"] = await run_mcp(["--cdr-file", str(diag1)], test_bug03_master)
    time.sleep(1.5)

    # 3. Verify BUG-01 + BUG-04: impose_grid Z-order (same-layer AND multi-layer) + source_doc_id reuse!
    bleed_src = AUDIT_DIR / "fixtures" / "extensions" / "src_impose_bleed.cdr"
    async def test_bug01_and_04(call):
        op = await call("open_template_copy", {"asset": "local-cdr"})
        src_st = {"doc_id": op["data"]["doc_id"], "revision": op["data"]["revision"]}

        # First impose_grid (bleed=3, mixed pages, 0/90/180/270)
        imp = await call("impose_grid", {
            **src_st, "width_mm": 180, "height_mm": 180, "rows": 2, "columns": 2,
            "margin_x_mm": 10, "margin_y_mm": 10, "gap_x_mm": 12, "gap_y_mm": 12,
            "slots": [
                {"page": 1, "rotation_deg": 0},
                {"page": 1, "rotation_deg": 90},
                {"page": 2, "rotation_deg": 180},
                {"page": 2, "rotation_deg": 270},
            ],
            "bleed_mm": 3.0,
        })
        assert imp["ok"], imp
        sh_st = {"doc_id": imp["data"]["doc_id"], "revision": imp["data"]["revision"]}
        cdr = await call("save_as", {**sh_st, "stem": "fixed-impose-bleed3"})
        assert cdr["ok"], cdr
        sh_st["revision"] = cdr["data"]["revision"]
        png = await call("export_preview", {**sh_st, "stem": "fixed-impose-bleed3", "dpi": 150})
        assert png["ok"], png
        sh_st["revision"] = png["data"]["revision"]

        # BUG-04 check: immediately reuse source_doc_id for BOTH read (document_tree) AND a second impose_grid,
        # THEN switch back to sh_st (imposed sheet) for a read!
        src_tree = await call("document_tree", src_st)
        assert src_tree["ok"], src_tree
        imp2 = await call("impose_grid", {
            **src_st, "width_mm": 160, "height_mm": 160, "rows": 1, "columns": 2,
            "margin_x_mm": 10, "margin_y_mm": 10, "gap_x_mm": 10, "gap_y_mm": 10,
            "slots": [{"page": 3, "rotation_deg": 0}, {"page": 3, "rotation_deg": 90}],
            "bleed_mm": 0,
        })
        assert imp2["ok"], imp2
        sh_back = await call("inspect_layers", sh_st)
        assert sh_back["ok"], sh_back

        fixed_cdr = AUDIT_DIR / "exports_extensions" / "impose_bleed3_fixed.cdr"
        fixed_png = AUDIT_DIR / "exports_extensions" / "impose_bleed3_fixed.png"
        shutil.copy2(cdr["data"]["path"], fixed_cdr)
        shutil.copy2(png["data"]["path"], fixed_png)

        return {
            "placements": imp["data"]["placements"],
            "source_reuse_tree_ok": src_tree["ok"],
            "source_reuse_second_impose_ok": imp2["ok"],
            "switch_back_to_sheet_ok": sh_back["ok"],
            "fixed_cdr": str(fixed_cdr),
            "fixed_png": str(fixed_png),
        }

    r01 = await run_mcp(["--cdr-file", str(bleed_src)], test_bug01_and_04)
    time.sleep(1.5)
    z_fixed = dump_zorder(Path(r01["fixed_cdr"]))

    # Sample pixels on fixed PNG: markers MUST be red and blue ON TOP of backgrounds!
    def rot(x, y, w, h, fw, fh, ang):
        return {0: (x, y, w, h), 90: (y, fw - x - w, h, w), 180: (fw - x - w, fh - y - h, w, h), 270: (fh - y - h, x, h, w)}[ang]

    pls = r01["placements"]
    pts = {"gap_white": (90.0, 90.0)}
    for idx, (px, py, pw, ph, fw, fh, ang, name) in enumerate([
        (4, 4, 10, 10, 60, 40, 0, "slot1_red_0deg"),
        (4, 4, 10, 10, 60, 40, 90, "slot2_red_90deg"),
        (4, 4, 8, 8, 50, 30, 180, "slot3_blue_180deg"),
        (4, 4, 8, 8, 50, 30, 270, "slot4_blue_270deg"),
    ]):
        tm = pls[idx]["trim_mm"]
        rx, ry, rw, rh = rot(px, py, pw, ph, fw, fh, ang)
        pts[name] = (tm[0] + rx + rw / 2, tm[1] + ry + rh / 2)

    with Image.open(r01["fixed_png"]) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        samples = {k: list(rgb.getpixel((round(x * w / 180.0), round(y * h / 180.0)))) for k, (x, y) in pts.items()}

    pixels_ok = (
        samples["gap_white"][0] > 245 and samples["gap_white"][1] > 245 and samples["gap_white"][2] > 245
        and samples["slot1_red_0deg"][0] > 200 and samples["slot1_red_0deg"][1] < 60
        and samples["slot2_red_90deg"][0] > 200 and samples["slot2_red_90deg"][1] < 60
        and samples["slot3_blue_180deg"][2] > 200 and samples["slot3_blue_180deg"][0] < 60
        and samples["slot4_blue_270deg"][2] > 200 and samples["slot4_blue_270deg"][0] < 60
    )
    # In Z-order, every marker must precede its matching background (smaller ZOrder = front!)
    z_names = [n for n, _ in z_fixed]
    z_ok = (z_names == ["BlueMarkerP2", "BleedBg3mm", "BlueMarkerP2", "BleedBg3mm",
                        "RedMarkerP1", "BleedBg2mm", "RedMarkerP1", "BleedBg2mm"])

    report["BUG-01_impose_grid_zorder"] = {
        "status": "PASS" if (pixels_ok and z_ok) else "FAIL",
        "pixels_ok": pixels_ok, "zorder_ok": z_ok,
        "samples_rgb": samples, "com_zorder": z_fixed,
        "fixed_png": r01["fixed_png"], "fixed_cdr": r01["fixed_cdr"],
    }
    report["BUG-04_source_handle_reuse"] = {
        "status": "PASS" if (r01["source_reuse_tree_ok"] and r01["source_reuse_second_impose_ok"] and r01["switch_back_to_sheet_ok"]) else "FAIL",
        "source_reuse_tree_ok": r01["source_reuse_tree_ok"],
        "source_reuse_second_impose_ok": r01["source_reuse_second_impose_ok"],
        "switch_back_to_sheet_ok": r01["switch_back_to_sheet_ok"],
    }

    # Check final open docs = 0
    import pythoncom
    from win32com.client import dynamic
    pythoncom.CoInitialize()
    try:
        app = dynamic.Dispatch("CorelDRAW.Application")
        report["final_open_docs"] = app.Documents.Count
    finally:
        pythoncom.CoUninitialize()

    hashes_after = {str(f): hashlib.sha256(f.read_bytes()).hexdigest()
                    for f in (AUDIT_DIR / "fixtures").rglob("*.cdr")}
    report["source_sha256_unchanged"] = hashes_before == hashes_after
    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    for k, v in report.items():
        if isinstance(v, dict) and "status" in v:
            print(f"{k}: {v['status']}")
    print("samples_rgb:", samples)
    print("com_zorder:", z_fixed)
    print("final_open_docs:", report["final_open_docs"])
    print("source_sha256_unchanged:", report["source_sha256_unchanged"])
    print("evidence:", OUT_JSON)
    assert report["source_sha256_unchanged"] and report["final_open_docs"] == 0
    assert all(v["status"] == "PASS" for v in report.values()
               if isinstance(v, dict) and "status" in v), report


if __name__ == "__main__":
    asyncio.run(main())
