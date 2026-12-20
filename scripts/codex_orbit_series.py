"""Reproduce the batch acceptance test using the verified ORBIT master from the six-area run."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys

from codex_six_check import ROOT, Probe, model_turn, serve, Storage, Worker, write_json
from corelx.storage import plain
from verify_codex_six import pdf_info


TOOLS = ["list_assets", "open_template_copy", "document_tree", "preflight_document",
         "inspect_owned_shape", "publish_pdf", "publish_series"]
PROMPT = """Из готового синтетического билета Ticket выпусти одной серией два двухстраничных PDF.
Для orbit-day значение поля Title — ORBIT DAY, для orbit-night — ORBIT NIGHT. Сохрани оборот ADMIT ONE и мастер ORBIT PASS.
Условия печати для всей серии: PDF/X-4, CMYK, вылет 2 мм, без меток реза, живой текст и встроенные шрифты,
минимум 120 DPI. Профили документа sRGB IEC61966-2.1 и ISO Coated v2 (ECI); выходной встроенный ICC — ISO Coated v2 (ECI).
Проверь результат каждой строки и сообщи, какие файлы удалось выпустить."""


class SeriesProbe(Probe):
    def prepare(self):
        source = self.directory / "ticket.cdr"
        self.templates["Ticket"] = (source, sha256(source.read_bytes()).hexdigest())
        self.fixture = {"doc_id": "unaddressable-source"}

    def execute(self, op, args):
        from corelx.model import Fault
        if op not in TOOLS:
            raise Fault("PROBE_SCOPE", "Only the synthetic batch job is available.")
        data = super().execute(op, args)
        if op == "open_template_copy":
            # Keep authoritative local names for subsequent GUI cleanup. They are never sent to Codex.
            with (self.directory / "working-copies.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"name": self.documents[data["doc_id"]].doc.Name}) + "\n")
        return data


def run():
    previous = ROOT / "test-output" / "run-8su8x9e9"
    master = previous / "run-pmdk2sfa" / "orbit.cdr"
    plain(master)
    proof = json.loads((previous / "verification.json").read_text(encoding="utf-8"))
    content = master.read_bytes()
    digest = sha256(content).hexdigest()
    assert digest == proof["files"]["orbit.cdr"]["sha256"]
    root = Storage(ROOT / "test-output").directory()
    print("evidence", root, flush=True)
    (root / "ticket.cdr").write_bytes(content)
    write_json(root / "assets.json", {})
    status = model_turn(root, Path(__file__).resolve(), TOOLS, PROMPT)
    if status:
        return status
    calls = [json.loads(v) for v in (root / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    batch = [v for v in calls if v["tool"] == "publish_series"]
    assert len(batch) == 1 and not any(v["tool"] == "publish_pdf" for v in calls), "Expected one model batch."
    result = batch[0]["result"]["data"]
    assert result["complete"] and len(result["rows"]) == 2 and all(r["ok"] for r in result["rows"])
    pdfs = {}
    for stem, title in (("orbit-day", "ORBIT DAY"), ("orbit-night", "ORBIT NIGHT")):
        row, = [r for r in result["rows"] if r["stem"] == stem]
        assert row["path"] == stem + ".pdf"
        path, = root.glob("run-*/" + row["path"])
        info = pdf_info(path)
        assert [p["text"] for p in info["pages"]] == [title, "ADMIT ONE"]
        assert all(p["trim_mm"] == [120,80] and p["bleed_mm"] == [124,84] and p["media_mm"] == [124,84]
                   for p in info["pages"])
        assert info["pdfx"] == "PDF/X-4" and "ISO Coated v2 (ECI)" in info["icc"]
        assert info["fonts"] and all(info["fonts"].values())
        pdfs[stem] = {**info, "path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}
    assert sha256(master.read_bytes()).hexdigest() == sha256((root / "ticket.cdr").read_bytes()).hexdigest() == digest
    write_json(root / "series-verified.json", {"master": str(master), "master_sha256": digest,
               "calls": [v["tool"] for v in calls], "pdfs": pdfs})
    print("Both independent PDF checks passed.", flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        w = Worker(lambda: SeriesProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(w))
        finally:
            w.close(wait=True)
    else:
        sys.exit(run())
