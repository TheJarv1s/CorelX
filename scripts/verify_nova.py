"""Verify the model's five files on disk and render a guide-free reference from a private CDR copy."""
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from PIL import Image, ImageChops
from pypdf import PdfReader

from codex_six_check import ROOT, Storage, write_json
from corelx.draw import Draw, check_size, items, same
from corelx.model import Preview, PDF
from corelx.worker import Apartment
from verify_codex_six import digest


def identical(a, b):
    with Image.open(a) as first, Image.open(b) as second:
        assert first.size == second.size
        assert ImageChops.difference(first.convert("RGB"), second.convert("RGB")).getbbox() is None
        return list(first.size)


def inspect_svg(path, mark):
    ns = "{http://www.w3.org/2000/svg}"
    svg = ET.parse(path).getroot()
    assert svg.tag == ns + "svg"
    dims = [float(svg.attrib[k].removesuffix("mm")) for k in ("width", "height")]
    assert all(svg.attrib[k].endswith("mm") for k in ("width", "height"))
    check_size(dims, [18, 18] if mark else [120, 80])
    css = " ".join(n.text or "" for n in svg.iter(ns + "style"))
    rules = dict(re.findall(r"\.([\w-]+)\s*\{([^}]+)\}", css))

    def style(n):
        return (";".join(rules.get(c, "") for c in n.get("class", "").split()) + ";" + n.get("style", "")).lower()

    circle, = svg.iter(ns + "circle")
    assert "#1478a0" in style(circle)
    view = list(map(float, svg.attrib["viewBox"].split()))
    check_size([float(circle.get("r"))*2*dims[i]/view[i+2] for i in (0, 1)], [18, 18])
    texts = sorted(svg.iter(ns + "text"), key=lambda n: float(n.get("x").split()[0]))
    assert not any(n.tag.rsplit("}", 1)[-1] in {"path", "line", "rect", "polyline", "polygon", "image", "use", "script"} for n in svg.iter())
    if mark:
        assert not texts
    else:
        runs = [("".join(n.itertext()), style(n)) for n in texts]
        assert " ".join("".join(t for t, _ in runs).split()) == "NOVA CLUB NOVA"
        assert runs[-1][0].strip() == "NOVA" and "font-weight:bold" in runs[-1][1] and "#1478a0" in runs[-1][1]
        assert all("font-weight:bold" not in st and "#1478a0" not in st for _, st in runs[:-1])
    return dims


def verify(root):
    root = root.resolve(strict=True)
    assert root.parent == ROOT / "test-output"
    calls = [json.loads(v) for v in (root / "calls.jsonl").read_text("utf-8").splitlines()]
    cdr, = root.glob("run-*/nova.cdr")
    svg, pdf, png = [cdr.with_suffix(ext) for ext in (".svg", ".pdf", ".png")]
    mark = cdr.with_name("nova-mark.svg")
    ok = [c["tool"] for c in calls if c["result"].get("ok")]
    assert ok.count("create_guide") == 2 and ok.count("format_word") >= 1 and ok.count("export_svg") == 2
    svg_mm, mark_mm = inspect_svg(svg, False), inspect_svg(mark, True)
    sheet, = PdfReader(pdf).pages
    check_size([float(v)*25.4/72 for v in (sheet.mediabox.width, sheet.mediabox.height)], [120, 80])
    assert "".join(sheet.extract_text().split()) == "NOVACLUBNOVA"
    with Apartment(), TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        private = folder / "verify.cdr"
        private.write_bytes(cdr.read_bytes())
        draw = Draw("activate")
        before = items(draw.app.Documents, limit=draw.app.Documents.Count)
        doc = draw.app.OpenDocumentAsCopy(str(private), draw.app.CreateStructOpenOptions())
        assert not doc.FullFileName and not any(same(doc, d) for d in before)
        try:
            doc.Unit = 3
            page, = items(doc.Pages)
            check_size([page.SizeWidth, page.SizeHeight], [120, 80])
            assert sorted(s.Type for s in items(page.Shapes)) == [2, 6, 9, 9]
            assert not page.GuidesLayer.Printable and not page.GuidesLayer.Master
            guides = items(page.GuidesLayer.Shapes)
            assert len(guides) == 2 and doc.MasterPage.GuidesLayer.Shapes.Count == 0
            for orient, pos in ((1, 12), (0, 16)):
                g, = [v.Guide for v in guides if v.Guide.Type == orient]
                coords = [g.Point1X-page.LeftX, g.Point2X-page.LeftX] if orient else [page.TopY-g.Point1Y, page.TopY-g.Point2Y]
                check_size(coords, [pos, pos])
            sign, = [s for s in items(page.Shapes) if s.Type == 2]
            label, = [s for s in items(page.Shapes) if s.Type == 6]
            check_size([sign.SizeWidth, sign.SizeHeight], [18, 18])
            assert label.LeftX > sign.RightX and sign.Outline.Type == 0
            assert label.Text.Story.Text.strip() == "NOVA CLUB NOVA"
            for start, end in [(0, 4), (5, 9), (10, 14)]:
                span = label.Text.Range(start, end)
                assert span.Font == "Arial" and abs(span.Size - 16) < .02 and bool(span.Bold) == (start == 10)
                col = span.Fill.UniformColor
                rgb = [col.RGBRed, col.RGBGreen, col.RGBBlue]
                assert rgb == ([20, 120, 160] if start == 10 else [0, 0, 0])
            # Only the disposable verification copy is edited.
            for g in guides:
                g.Delete()
            target = dict(doc_id="0"*32, revision=0, stem="no-guides")
            ref_png = draw.output(doc, Storage(tmp), "export_preview", Preview(**target, dpi=144))
            px = identical(png, ref_png["path"])
            check_size(px, [120*144/25.4, 80*144/25.4], 1)
            ref_pdf = draw.output(doc, Storage(tmp), "export_pdf", PDF(**target, preset="synthetic-proof"))
            for name, file in [("actual", pdf), ("reference", ref_pdf["path"])]:
                subprocess.run(["pdftoppm", "-singlefile", "-r", "144", "-png", str(file), str(folder/name)], check=True)
            identical(folder/"actual.png", folder/"reference.png")
        finally:
            doc.Dirty = False
            doc.Close()
        assert draw.app.Documents.Count == len(before)
    report = {"files": {p.name: {"path": str(p), "sha256": digest(p)} for p in (cdr, svg, mark, png, pdf)},
              "calls": [c["tool"] for c in calls], "local_guides_mm": {"vertical": 12, "horizontal": 16},
              "bold_teal_word": "second NOVA", "svg_page_mm": svg_mm, "svg_mark_mm": mark_mm,
              "png_px": px, "pdf_pages": 1, "png_and_pdf_identical_to_guideless_renders": True}
    out = root / "verified.json"
    if out.exists():
        assert json.loads(out.read_text("utf-8")) == report
    else:
        write_json(out, report)
    print("verified", out)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
