"""Read already-published model artifacts locally, without another model turn or export."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageChops, ImageFilter
from pypdf import PdfReader

from codex_layout_check import FULL_FIXTURE, ROOT
from corelx.draw import Draw, MM, bounds, check_size, items, same
from corelx.storage import plain
from corelx.worker import Apartment


def read_cdr(path):
    draw = Draw("activate")
    collection = draw.app.Documents
    before = items(collection, limit=collection.Count)
    if any(d.FullFileName and Path(d.FullFileName) == path for d in before):
        raise RuntimeError("The published CDR is already open.")
    doc = draw.app.OpenDocument(str(path))
    if any(same(doc, d) for d in before) or Path(doc.FullFileName) != path:
        raise RuntimeError("Unexpected verification document.")
    try:
        page = doc.ActivePage
        def mm(value):
            return draw.app.ConvertUnits(value, doc.Unit, MM)
        rows = []
        for shape in items(page.Shapes):
            row = {"type": shape.Type, "bounds_mm": [mm(v) for v in bounds(page, shape)]}
            if shape.Type == 6:
                row["text"] = shape.Text.Story.Text
            rows.append(row)
        data = {"pages": doc.Pages.Count, "size_mm": [mm(page.SizeWidth), mm(page.SizeHeight)], "objects": rows}
    finally:
        doc.Close()
    if collection.Count != len(before):
        raise RuntimeError("Unexpected document count after readback.")
    return data


def reopen_in_sta(path):
    with Apartment():
        return read_cdr(path)


def mask(path):
    with Image.open(path) as im:
        im.load()
        assert im.format == "PNG"
        return im.convert("L").point(lambda x: 255 if x < 170 else 0)


def verify(directory):
    plain(directory)
    if directory.parent != ROOT / "test-output" or not directory.name.startswith("run-"):
        raise ValueError("Expected the dedicated model run directory.")
    observed = json.loads((directory / "readback.json").read_text(encoding="utf-8"))
    output = {op: Path(p) for op, p in observed["model_outputs"].items()}
    assert set(output) == {"save_as", "export_preview", "export_pdf"}
    for op, ext in [("save_as", ".cdr"), ("export_preview", ".png"), ("export_pdf", ".pdf")]:
        p = output[op]
        plain(p)
        assert p.parent.parent == directory and p.name == "proof-cycle" + ext
        assert p.is_file() and p.stat().st_size > 0
    with ThreadPoolExecutor(1) as pool:
        cdr = pool.submit(reopen_in_sta, output["save_as"]).result()
    assert cdr["pages"] == 1 and len(cdr["objects"]) == len(observed["shapes"]) == 2
    check_size(cdr["size_mm"], [140, 90])
    by_type = {s["type"]: s for s in cdr["objects"]}
    for shape in observed["shapes"]:
        check_size(by_type[shape["type"]]["bounds_mm"], shape["bounds_mm"])
    check_size(by_type[1]["bounds_mm"], [14, 12, 62, 26])
    check_size(by_type[6]["bounds_mm"][:2], [14, 54])
    caption = FULL_FIXTURE["create_text"]["text"]
    assert by_type[6]["text"] == caption

    pages = PdfReader(output["export_pdf"]).pages
    assert len(pages) == 1
    box = pages[0].mediabox
    pdf_mm = [float(v) * 25.4 / 72 for v in (box.width, box.height)]
    check_size(pdf_mm, [140, 90])
    png = mask(output["export_preview"])
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        prefix = Path(tmp) / "render"
        subprocess.run(["pdftoppm", "-singlefile", "-r", "144", "-png", str(output["export_pdf"]), str(prefix)],
                       check=True, timeout=30)
        pdf = mask(prefix.with_suffix(".png"))
    for m in (png, pdf):
        check_size(m.size, [140 * 144 / 25.4, 90 * 144 / 25.4], 1)
    # Both renderers cover the full page. Permit a one-pixel difference at the outer edge.
    common = (0, 0, min(png.width, pdf.width), min(png.height, pdf.height))
    coverage = {}
    split = round(45 * 144 / 25.4)
    for name, region, shape_type in [("rectangle", (0, 0, common[2], split), 1),
                                     ("text", (0, split, common[2], common[3]), 6)]:
        a, b = png.crop(region), pdf.crop(region)
        x, y, w, h = by_type[shape_type]["bounds_mm"]
        for ink in (a, b):
            bbox = ink.getbbox()
            assert bbox is not None, name
            expected = [n * 144 / 25.4 for n in (x, y, x + w, y + h)]
            absolute = [bbox[0], bbox[1] + region[1], bbox[2], bbox[3] + region[1]]
            check_size(absolute, expected, 3)
        scores = []
        for first, second in [(a, b), (b, a)]:
            overlap = ImageChops.darker(first, second.filter(ImageFilter.MaxFilter(5)))
            scores.append(overlap.histogram()[255] / first.histogram()[255])
        coverage[name] = min(scores)
        assert coverage[name] >= 0.95, (name, scores)
    return {"cdr": cdr, "png_px": png.size, "pdf_pages": len(pages), "pdf_mm": pdf_mm,
            "pdf_render_px": pdf.size, "caption_extractable_from_pdf": caption in (pages[0].extract_text() or ""),
            "raster_ink_agreement_with_2px_tolerance": coverage,
            "files": {p.name: p.stat().st_size for p in output.values()}}


if __name__ == "__main__":
    directory = Path(sys.argv[1]).absolute()
    report = verify(directory)
    evidence = directory / "artifacts-verified.json"
    try:
        with evidence.open("x", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    except FileExistsError:
        if json.loads(evidence.read_text(encoding="utf-8")) != json.loads(json.dumps(report)):
            raise RuntimeError("Published artifacts differ from previous verification.")
    print(json.dumps(report, ensure_ascii=True))
