"""Live MCP proof of bleed imposition and locked PowerClip preservation (CorelDRAW v26)."""
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp_check import session
from pypdf import PdfReader
from PIL import Image


def fixture(path):
    # Outside-trim artwork is deliberately authored with native COM because
    # CorelX's normal geometry tools forbid creating out-of-page artwork.
    # This process exits before opening the MCP server to release the COM lease.
    from corelx.draw import Draw
    import pythoncom
    pythoncom.CoInitialize()
    draw = Draw("activate")
    doc = None
    try:
        if draw.app.Documents.Count:
            raise RuntimeError("Expected zero open documents; do not touch user's files.")
        doc = draw.create(40, 30)
        app = draw.app

        def box(page, x, y, w, h, name, rgb):
            shape = page.ActiveLayer.CreateRectangle2(page.LeftX+x, page.TopY-y-h, w, h)
            shape.Name = name
            shape.Outline.SetNoOutline()
            shape.Fill.ApplyUniformFill(app.CreateRGBColor(*rgb))
            return shape

        page = doc.ActivePage
        page.Name = "Bleed case"
        box(page, -2, -2, 44, 34, "Full bleed background", (35, 90, 175))
        for locked, name in [(True, "Locked clip"), (False, "Unlocked clip")]:
            page = doc.AddPages(1)
            page.Activate()
            page.SetSize(40, 30)
            page.Name = name
            container = box(page, 7, 9, 20, 12, "Clip frame", (0, 0, 0))
            child = box(page, 4, 11, 14, 8, "Offset content", (255, 0, 0))
            child.AddToPowerClip(container, 0)
            clip = container.PowerClip
            clip.ContentsLocked = locked
            assert bool(clip.ContentsLocked) == locked
            assert clip.Shapes.Count == 1
        doc.Pages.Item(1).Activate()
        doc.SaveAs(str(path), draw.cdr_options())
        assert path.is_file()
    finally:
        if doc is not None:
            doc.Dirty = False
            doc.Close()
        if draw.app.Documents.Count:
            raise RuntimeError("Synthetic fixture did not close.")
        draw.lease.Close()
        pythoncom.CoUninitialize()


def target(doc):
    return {k: doc[k] for k in ("doc_id", "revision")}


def close_box(actual, expected):
    assert len(actual) == len(expected) and all(abs(a-b) <= .02 for a, b in zip(actual, expected)), (actual, expected)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def run(path):
    calls = {}
    report = {}
    before = digest(path)
    async with session(True, calls, extra=("--cdr-file", str(path))) as call:
        initial = await call("health", {})
        assert initial["documents"] == 0
        source = await call("open_template_copy", {"asset": "local-cdr"})
        state = target(source)
        tree = await call("document_tree", state)
        page1, page2, page3 = tree["pages"]
        assert len(page1["shapes"]) == 1 and len(page2["shapes"]) == 2 and len(page3["shapes"]) == 2
        close_box(page1["shapes"][0]["bounds_mm"], [-2, -2, 44, 34])
        grid = {**state, "width_mm": 108, "height_mm": 60,
                "rows": 1, "columns": 2, "margin_x_mm": 5, "margin_y_mm": 5, "gap_x_mm": 4}
        await call("impose_grid", {**grid, "slots": [{"page": 1}]}, "BOUNDS")
        await call("impose_grid", {**grid, "bleed_mm": 1, "slots": [{"page": 1}]}, "BOUNDS")
        await call("impose_grid", {**grid, "slots": [{"page": 2}]}, "IMPOSE_CONTENT")
        await call("impose_grid", {**grid, "allow_powerclips": True, "slots": [{"page": 3}]}, "IMPOSE_CONTENT")
        # A bad envelope must be rejected before creating a new sheet.
        await call("impose_grid", {**grid, "width_mm": 90, "bleed_mm": 3,
                                   "slots": [{"page": 1}]}, "BOUNDS")
        out = await call("impose_grid", {**grid, "allow_powerclips": True, "bleed_mm": 2,
                                        "slots": [{"page": 1}, {"page": 2, "rotation_deg": 90}]})
        assert out["doc_id"] != source["doc_id"] and out["source_revision"] == state["revision"]
        assert out["sheets"] == 1
        first, second = out["placements"]
        close_box(first["trim_mm"], [8.5, 15, 40, 30])
        close_box(first["bleed_envelope_mm"], [6.5, 13, 44, 34])
        close_box(second["trim_mm"], [64.5, 10, 30, 40])
        assert first["powerclip_count"] == 0 and second["powerclip_count"] == 1
        tree_out = await call("document_tree", target(out))
        objects = tree_out["pages"][0]["shapes"]
        assert len(objects) == 3, objects
        named = {o["name"]: o for o in objects}
        close_box(named["Full bleed background"]["bounds_mm"], [6.5, 13, 44, 34])
        close_box(named["Clip frame"]["bounds_mm"], [73.5, 23, 12, 20])
        assert named["Offset content"]["relation"] == "clip"
        assert named["Offset content"]["parent_id"] == named["Clip frame"]["shape_id"]
        # Use the actual source geometry returned by the independent tree query,
        # since Corel may recenter content when constructing the synthetic clip.
        member = next(o for o in page2["shapes"] if o["relation"] == "clip")
        x, y, w, h = member["bounds_mm"]
        close_box(named["Offset content"]["bounds_mm"], [64.5+y, 10+40-x-w, h, w])
        cdr = await call("save_as", {**target(out), "stem": "bleed-and-powerclip"})
        assert cdr["reopened"] and cdr["shapes"] == 3
        preview = await call("export_preview", {**target(cdr), "stem": "bleed-and-powerclip", "dpi": 96})
        # Independently confirm the rendered clipped area, not only the editable tree.
        frame = named["Clip frame"]["bounds_mm"]
        child = named["Offset content"]["bounds_mm"]
        intersection = (max(frame[0], child[0]), max(frame[1], child[1]),
                        min(frame[0]+frame[2], child[0]+child[2]),
                        min(frame[1]+frame[3], child[1]+child[3]))
        with Image.open(preview["path"]) as img:
            rgb = img.convert("RGB")
            red = Image.new("L", rgb.size)
            red.putdata([255 if r > 150 and r > 2*g and r > 2*b else 0 for r,g,b in rgb.get_flattened_data()])
            visible = red.getbbox()
            assert visible is not None, "No rendered red clipped content."
            actual_mm = (visible[0]*108/rgb.width, visible[1]*60/rgb.height,
                         visible[2]*108/rgb.width, visible[3]*60/rgb.height)
            assert all(abs(a-b) < .7 for a,b in zip(actual_mm, intersection)), (actual_mm, intersection)
        pdf = await call("export_pdf", {**target(preview), "stem": "bleed-and-powerclip", "preset": "synthetic-proof"})
        pages = PdfReader(pdf["path"]).pages
        assert len(pages) == 1
        for value, mm in zip((pages[0].mediabox.width, pages[0].mediabox.height), (108, 60)):
            assert abs(float(value)*25.4/72-mm) < .12
        source_copy = await call("open_template_copy", {"asset": "local-cdr"})
        original_tree = await call("document_tree", target(source_copy))
        assert [[(o["name"], o["type"], o["relation"], o["bounds_mm"]) for o in p["shapes"]] for p in tree["pages"]] == [
            [(o["name"], o["type"], o["relation"], o["bounds_mm"]) for o in p["shapes"]] for p in original_tree["pages"]]
        assert digest(path) == before
        report = {"corel": initial["version"], "source": str(path), "sha256": before,
                  "placements": out["placements"], "source_tree": tree, "output_tree": tree_out,
                  "cdr": cdr, "preview": preview, "visible_red_mm": actual_mm, "pdf": pdf, "calls": calls}
    # Reconnect on a read-only session after the write session closed all scratch docs.
    async with session(False, {}) as call:
        end = await call("health", {})
        assert end["documents"] == 0, end
        report["final_health"] = end
    return report


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--make-fixture":
        fixture(Path(sys.argv[2]))
    else:
        directory = ROOT / "test-output" / "roadmap-19"
        directory.mkdir(parents=True, exist_ok=True)
        proof = Path(tempfile.mkdtemp(prefix="imposition-", dir=directory))
        path = proof / "source.cdr"
        subprocess.run([sys.executable, "-B", __file__, "--make-fixture", str(path)], check=True)
        report = asyncio.run(run(path))
        (proof / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"result": "OK", "report": str(proof / "report.json"),
                          "corel": report["corel"], "calls": report["calls"]}, ensure_ascii=False, indent=2))
