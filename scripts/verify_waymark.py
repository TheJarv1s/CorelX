"""Reopen the model-produced CDR, measure its geometry, and compare the PDF and PNG locally."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops
from pypdf import PdfReader

from codex_six_check import ROOT, Storage, write_json
from corelx.draw import Draw, bounds, check_size, items, same
from corelx.model import Preview
from corelx.worker import Apartment
from verify_codex_six import digest


def points(s):
    return [(n.PositionX - s.LeftX, s.TopY - n.PositionY) for n in items(s.Curve.Nodes, limit=4096)]


def verify(root):
    root = root.resolve(strict=True)
    if root.parent != ROOT / "test-output":
        raise ValueError("Expected a test run directory.")
    calls = [json.loads(v) for v in (root / "calls.jsonl").read_text("utf-8").splitlines()]
    successful = {c["tool"] for c in calls if c["result"].get("ok")}
    assert {"mirror_shape", "convert_to_curves_copy", "set_rectangle_corners"} <= successful
    cdr, = root.glob("run-*/waymark.cdr")
    png, pdf = cdr.with_suffix(".png"), cdr.with_suffix(".pdf")
    page, = PdfReader(pdf).pages
    check_size([float(v)*25.4/72 for v in (page.mediabox.width, page.mediabox.height)], [120, 80])
    assert page.extract_text().strip() == "WAYMARK"
    with Apartment(), TemporaryDirectory(dir=root) as tmp:
        draw = Draw("activate")
        before = items(draw.app.Documents, limit=draw.app.Documents.Count)
        private = Path(tmp) / "check.cdr"
        private.write_bytes(cdr.read_bytes())
        doc = draw.app.OpenDocumentAsCopy(str(private), draw.app.CreateStructOpenOptions())
        assert not doc.FullFileName and not any(same(doc, d) for d in before)
        try:
            doc.Unit = 3
            p, = items(doc.Pages)
            check_size((p.SizeWidth, p.SizeHeight), (120, 80))
            shapes = items(p.Shapes)
            assert sorted(s.Type for s in shapes) == [1, 3, 3, 3, 6]
            rect, = [s for s in shapes if s.Type == 1]
            check_size(bounds(p, rect), [4, 4, 112, 72])
            rect.CreateSelection()
            r = rect.Rectangle
            radii = [r.RadiusUpperLeft, r.RadiusUpperRight, r.RadiusLowerRight, r.RadiusLowerLeft]
            assert r.CornerType == 0
            check_size(radii, [6] * 4)
            doc.ClearSelection()
            actual = sorted((round(n.PositionX-rect.LeftX, 2), round(rect.TopY-n.PositionY, 2))
                            for n in items(rect.DisplayCurve.Nodes))
            assert actual == sorted([(6, 0), (106, 0), (112, 6), (112, 66), (106, 72), (6, 72), (0, 66), (0, 6)])
            arrows = [s for s in shapes if s.Type == 3 and s.Curve.Nodes.Count == 3]
            left, right = sorted(arrows, key=lambda s: s.LeftX)
            check_size((left.SizeWidth, left.SizeHeight), (right.SizeWidth, right.SizeHeight))
            assert left.RightX < right.LeftX and all(s.Curve.Closed for s in arrows)
            reflected = sorted((left.SizeWidth - x, y) for x, y in points(left))
            for a, b in zip(reflected, sorted(points(right))):
                check_size(a, b)
            text, = [s for s in shapes if s.Type == 6]
            outline, = [s for s in shapes if s.Type == 3 and s.Curve.Nodes.Count > 3]
            assert text.Text.IsArtisticText and text.Text.Story.Text == "WAYMARK"
            assert min(s.BottomY for s in arrows) > text.TopY and text.BottomY > outline.TopY
            render = draw.output(doc, Storage(tmp), "export_preview",
                                 Preview(doc_id="0"*32, revision=0, stem="reopened", dpi=144))
            with Image.open(render["path"]) as a, Image.open(png) as b:
                check_size(b.size, [120*144/25.4, 80*144/25.4], 1)
                assert a.size == b.size and not ImageChops.difference(a.convert("RGB"), b.convert("RGB")).getbbox()
                pixels = b.size
            # Compare editable lettering to the independent outlined copy after rendering.
            reference = text.Duplicate(0, 0)
            reference.ConvertToCurves()
            nodes = points(outline)
            assert len(nodes) == reference.Curve.Nodes.Count and outline.Curve.SubPaths.Count == reference.Curve.SubPaths.Count
            for a, b in zip(points(reference), nodes):
                check_size(a, b)
        finally:
            doc.Dirty = False
            doc.Close()
        assert draw.app.Documents.Count == len(before)
    report = {"files": {p.name: {"path": str(p), "sha256": digest(p)} for p in (cdr, png, pdf)},
              "operations": [c["tool"] for c in calls], "objects": 5, "corner_radii_mm": radii,
              "arrow_nodes_reflected": len(reflected), "editable_text": "WAYMARK", "matching_outline_nodes": len(nodes),
              "preview_pixels": list(pixels), "identical_rerender": True, "pdf_pages": 1, "pdf_text": "WAYMARK"}
    evidence = root / "verified.json"
    if evidence.exists():
        assert json.loads(evidence.read_text("utf-8")) == report, "Measurements differ from the recorded verification."
    else:
        write_json(evidence, report)
    print("Verified", root / "verified.json")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
