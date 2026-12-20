"""Verify the model's actual files on disk, independently of its final message."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile

from PIL import Image, ImageChops, ImageCms, ImageStat
from pypdf import PdfReader

from codex_six_check import ROOT, write_json
from corelx.draw import Draw, items, same
from corelx.editing import describe, color_values
from corelx.model import Preview
from corelx.publication import pdf_fonts
from corelx.storage import Storage, plain
from corelx.tree import walk
from corelx.worker import Apartment


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def pdf_info(path):
    pdf = PdfReader(path)
    pages = []
    for p in pdf.pages:
        def mm(box):
            return [round(float(v) * 25.4 / 72, 3) for v in (box.width, box.height)]
        pages.append({"text": p.extract_text().strip(), "trim_mm": mm(p.trimbox),
                      "bleed_mm": mm(p.bleedbox), "media_mm": mm(p.mediabox)})
    profiles = []
    for ref in pdf.trailer["/Root"].get("/OutputIntents", []):
        icc = ref.get_object().get("/DestOutputProfile")
        if icc:
            profile = ImageCms.ImageCmsProfile(BytesIO(icc.get_object().get_data()))
            profiles.append(ImageCms.getProfileDescription(profile).strip())
    return {"pages": pages, "pdfx": pdf.metadata.get("/GTS_PDFXVersion"), "icc": profiles,
            "fonts": pdf_fonts(pdf.pages)}


def cdr_info(path, png):
    draw = Draw("activate")
    docs = draw.app.Documents
    before = items(docs, limit=docs.Count)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        private = Path(tmp) / "inspect.cdr"
        private.write_bytes(path.read_bytes())
        doc = draw.app.OpenDocumentAsCopy(str(private), draw.app.CreateStructOpenOptions())
        if doc.FullFileName or any(same(doc, d) for d in before):
            raise RuntimeError("Could not isolate verification copy.")
        pages = []
        try:
            doc.Unit = 3
            for p in items(doc.Pages):
                shapes = []
                for s, _, kind, parent, rel in walk(p.Shapes):
                    r = {**describe(p, s), "name": s.Name, "parent": parent, "relation": rel}
                    if kind == 6:
                        r.update(bold=bool(s.Text.Story.Bold), alignment=s.Text.Story.Alignment)
                    if r.get("fill_type") == 2:
                        fill = s.Fill.Fountain
                        r.update(start=color_values(fill.StartColor), end=color_values(fill.EndColor))
                    if kind == 5:
                        r["linked"] = bool(s.Bitmap.ExternallyLinked)
                    shapes.append(r)
                pages.append({"size_mm": [p.SizeWidth, p.SizeHeight], "shapes": shapes})
            doc.Pages.Item(1).Activate()
            render = draw.output(doc, Storage(Path(tmp)), "export_preview",
                                 Preview(doc_id="0"*32, revision=0, stem="again", dpi=144))
            with Image.open(render["path"]) as a, Image.open(png) as b:
                a.load()
                b.load()
                comparison = {"file_format": b.format, "png_px": list(b.size),
                              "reopened_px": list(a.size), "mean_rgb_difference": None}
                if a.size == b.size:
                    diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
                    comparison["mean_rgb_difference"] = ImageStat.Stat(diff).mean
        finally:
            doc.Dirty = False
            doc.Close()
    return {"pages": pages, "preview": comparison, "before": len(before), "after": docs.Count}


def verify(directory):
    root = directory.resolve(strict=True)
    if root.parent != (ROOT / "test-output").resolve() or not (root / "brief.json").exists():
        raise ValueError("Expected a model test evidence directory.")
    plain(root)
    fixture = json.loads((root / "fixture.json").read_text(encoding="utf-8"))
    calls = [json.loads(v) for v in (root / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    published = {}
    for name in ("orbit.cdr", "orbit.png", "orbit-day.pdf", "orbit-night.pdf"):
        matches = list(root.glob("run-*/" + name))
        if len(matches) != 1:
            raise RuntimeError(f"Expected one published {name}, found {len(matches)}")
        published[name] = matches[0]
    with Apartment():
        cdr = cdr_info(published["orbit.cdr"], published["orbit.png"])
    pdfs = {name: pdf_info(path) for name, path in published.items() if path.suffix == ".pdf"}
    first = cdr["pages"][0]["shapes"]
    second = cdr["pages"][1]["shapes"] if len(cdr["pages"]) >= 2 else []
    groups = {r["shape_id"] for r in first if r["type"] == 7 and r["layer"] == "Emblem"}
    circles = [r for r in first if r["parent"] in groups and r["type"] == 2 and r.get("fill_type") == 2]
    outlines = [r for r in first if r["parent"] in groups and r["type"] == 3 and r.get("closed")]
    frames = {r["shape_id"] for r in first if r["type"] == 2}
    checks = {
        "model_used_template_and_granted_png": any(c["tool"] == "open_template_copy" and
            c["args"].get("asset") == "Ticket" and c["result"].get("ok") for c in calls) and any(
            c["tool"] == "import_asset" and c["args"].get("asset") == "Horizon" and c["result"].get("ok")
            for c in calls),
        "source_template_unchanged": digest(Path(fixture["cdr"])) == fixture["cdr_sha256"],
        "source_image_unchanged": digest(root / "horizon.png") == fixture["png_sha256"],
        "pages": [p["size_mm"] for p in cdr["pages"]] == [[120, 80], [120, 80]],
        "group_on_layer": bool(groups and circles and outlines),
        "contour_two_mm": any(all(abs(o["bounds_mm"][i]-s["bounds_mm"][i]-delta)<.06
                             for i, delta in enumerate([-2,-2,4,4])) for o in outlines for s in circles),
        "embedded_image_in_circle": any(r["type"] == 5 and not r["linked"] and r["relation"] == "clip"
                                        and r["parent"] in frames for r in first),
        "separate_raster": any(c["tool"] == "rasterize_copy" and c["args"].get("dpi") == 150
                               and c["result"].get("ok") for c in calls) and any(r["type"] == 5 and r["parent"] is None and
                                                        min(r["dpi"]) >= 120 for r in first),
        "base_title": any(r.get("name") == "Title" and r.get("text", "").strip() == "ORBIT PASS" for r in first),
        "back_typography": any(r.get("text", "").strip() == "ADMIT ONE" and r.get("font") == "Arial"
                             and abs(r["size_pt"]-18)<.02 and r["bold"] and r["alignment"] == 3
                             and not r["overflow"] for r in second),
        "model_preflight": any(c["tool"] == "preflight_document" and c["args"].get("minimum_dpi") == 120
                               and c["result"].get("ok") and c["result"]["data"].get("issues") == [] for c in calls),
        "png_matches_reopened_cdr": all(abs(px - mm*144/25.4) <= 1 for px,mm in
                                              zip(cdr["preview"]["png_px"], (120, 80))) and
            cdr["preview"]["mean_rgb_difference"] is not None and max(cdr["preview"]["mean_rgb_difference"]) < 1,
        "verification_document_released": cdr["before"] == cdr["after"],
    }
    for name, pdf in pdfs.items():
        title = Path(name).stem.replace("-", " ").upper()
        checks[name] = (len(pdf["pages"]) == 2 and title in pdf["pages"][0]["text"] and
                        "ADMIT ONE" in pdf["pages"][1]["text"] and pdf["pdfx"] == "PDF/X-4" and
                        "ISO Coated v2 (ECI)" in pdf["icc"] and bool(pdf["fonts"]) and all(pdf["fonts"].values())
                        and all(p["trim_mm"] == [120,80] and p["bleed_mm"] == [124,84] and
                                p["media_mm"] == [124,84] for p in pdf["pages"]))
    data = {"checks": checks, "cdr": cdr, "pdf": pdfs, "files": {name: {"path": str(path),
            "bytes": path.stat().st_size, "sha256": digest(path)} for name,path in published.items()}}
    write_json(root / "verification.json", data)
    brief = json.loads((root / "brief.json").read_text(encoding="utf-8"))
    turn = json.loads((root / "turn.json").read_text(encoding="utf-8"))
    lines = ["# Билет ORBIT. Проверка моделью Codex", "", "## Задание модели", "",
             brief["prompt"], "", "## Фактические вызовы модели", "",
             f"{brief['codex_cli']}. Вызовов MCP — {len(calls)}. Код завершения — {turn['codex_exit']}.",
             "В таблице опущен повторяющийся идентификатор документа. Время подготовки исходного шаблона и локальная проверка файлов в последовательность вызовов модели не входят.",
             "", "| № | Инструмент | Аргументы | Ответ |", "|---|---|---|---|"]
    for i, call in enumerate(calls, 1):
        args = {k:v for k,v in call["args"].items() if k != "doc_id"}
        args_text = json.dumps(args, ensure_ascii=False).replace("|", "\\|")
        status = "OK" if call["result"].get("ok") else call["result"].get("error", {}).get("code", "Ошибка")
        payload = call["result"].get("data", {})
        if payload.get("complete") is False:
            status = ", ".join(f"{r['stem']} {r.get('code', 'OK')}" for r in payload["rows"])
        lines.append(f"| {i} | `{call['tool']}` | `{args_text}` | {status} |")
    lines.extend(["", "## Ответ модели", "", *turn["answer"], "", "## Независимая проверка", "",
                  "| Проверка | Результат |", "|---|---|"])
    lines.extend(f"| {name} | {'Пройдена' if outcome else 'Расхождение'} |" for name,outcome in checks.items())
    lines.extend(["", "## Локальные файлы", ""])
    for name,p in published.items():
        lines.append(f"- [{name}]({p.relative_to(root).as_posix()}) — {p.stat().st_size:,} байт")
    lines.extend(["- [Полное чтение объектов CDR и метаданных файлов](verification.json)",
                  "- [Журнал ответов MCP](calls.jsonl)", ""])
    with (root / "report.md").open("x", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(json.dumps(checks))
    return all(checks.values())


if __name__ == "__main__":
    sys.exit(0 if verify(Path(sys.argv[1])) else 1)
