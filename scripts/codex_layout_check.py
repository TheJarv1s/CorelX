"""Real Codex turn over CorelX stdio; evidence and PNG stay on the local machine."""
import asyncio
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from codex_model_check import model_command

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from corelx.draw import bounds, items
from corelx.mcp_server import serve
from corelx.model import Fault
from corelx.service import Service
from corelx.storage import Storage
from corelx.worker import Worker


TOOLS = ("create_document", "create_rectangle", "create_text")
ALIAS = "1" * 32  # A fixture handle. The actual document capability never leaves the server.
CAPTION = "Тест CorelX"
FIXTURE = {
    "create_document": {"width_mm": 120, "height_mm": 80},
    "create_rectangle": {"x_mm": 12, "y_mm": 12, "width_mm": 48, "height_mm": 22},
    "create_text": {"x_mm": 12, "y_mm": 46, "text": CAPTION},
}
PROMPT = ("В CorelDRAW подготовь отдельный тестовый лист 120 × 80 мм. На нём размести прямоугольник "
          "48 × 22 мм, отступив 12 мм слева и 12 мм сверху. Ниже помести надпись «Тест CorelX»: "
          "её левый верхний угол должен быть в 12 мм от левого и 46 мм от верхнего края листа. "
          "Оставь готовый лист открытым.")

FULL_FIXTURE = {
    "create_document": {"width_mm": 140, "height_mm": 90},
    "create_rectangle": {"x_mm": 14, "y_mm": 12, "width_mm": 62, "height_mm": 26},
    "create_text": {"x_mm": 14, "y_mm": 54, "text": "Проба CorelX"},
    "save_as": {"stem": "proof-cycle"},
    "export_preview": {"stem": "proof-cycle", "dpi": 144},
    "export_pdf": {"stem": "proof-cycle", "preset": "synthetic-proof"},
}
FULL_PROMPT = ("Подготовь в CorelDRAW новый макет 140 × 90 мм. На расстоянии 14 мм слева и 12 мм "
               "сверху размести прямоугольник 62 × 26 мм. Ниже поставь надпись «Проба CorelX», "
               "отступив от левого края 14 мм, от верхнего — 54 мм. Когда оба объекта будут готовы, "
               "сохрани редактируемую копию CDR, сделай PNG с разрешением 144 DPI и одностраничный "
               "PDF с тестовой настройкой synthetic-proof. У всех трёх файлов основа имени proof-cycle.")


class LayoutProbe(Service):
    def __init__(self, directory, full=False):
        super().__init__(write=True, activate=True, discard=full, root=directory)
        self.full = full
        self.fixture = FULL_FIXTURE if full else FIXTURE
        self.outputs = {}
        self.directory = directory
        self.completed = set()
        self.key = None

    def execute(self, op, args):
        if op not in self.fixture or op in self.completed:
            raise Fault("PROBE_LIMIT", "Only one successful execution per requested action is allowed.")
        if op not in TOOLS and not self.completed.issuperset(TOOLS):
            raise Fault("INCOMPLETE", "Finish both shapes before publishing.")
        values = {k: v for k, v in args.items() if k not in {"doc_id", "revision"}}
        if values != self.fixture[op]:
            raise Fault("PROBE_INPUT", "Only the requested synthetic layout is authorized.")
        if op != "create_document":
            if self.key is None or args.get("doc_id") != ALIAS:
                raise Fault("NOT_OWNED", "Use the handle returned for the new sheet.")
            args = {**args, "doc_id": self.key}
        result = super().execute(op, args)
        self.completed.add(op)
        self.key = result["doc_id"]
        if "path" in result:
            self.outputs[op] = result["path"]
        if len(self.completed) == len(self.fixture):
            self.record_result(result["revision"])
            if self.full:
                self.close()
        # The model receives only a synthetic handle and the revision needed for its next call.
        return {"doc_id": ALIAS, "revision": result["revision"]}

    def record_result(self, revision):
        rec = self.documents[self.key]
        self.draw.guard(rec.doc, rec.state)
        page = rec.doc.ActivePage
        rows = []
        for shape in items(page.Shapes):
            row = {"type": shape.Type, "id": shape.StaticID, "bounds_mm": list(bounds(page, shape))}
            if shape.Type == 6:
                row["text"] = shape.Text.Story.Text
            rows.append(row)
        observed = {"document": rec.doc.Name, "pages": rec.doc.Pages.Count,
                    "size_mm": [page.SizeWidth, page.SizeHeight], "shapes": rows}
        if self.full:
            observed["model_outputs"] = self.outputs
        else:
            preview = super().execute("export_preview", {"doc_id": self.key, "revision": revision,
                                                         "stem": "model-layout", "dpi": 144})
            observed["preview"] = preview["path"]
        with (self.directory / "readback.json").open("x", encoding="utf-8") as f:
            json.dump(observed, f, ensure_ascii=False, indent=2)


def main(full=False):
    directory = Storage(ROOT / "test-output").directory()
    print("Local evidence:", directory, flush=True)
    fixture = FULL_FIXTURE if full else FIXTURE
    tools = tuple(fixture)
    prompt = FULL_PROMPT if full else PROMPT
    server_args = [str(Path(__file__).resolve()), "--server", str(directory)]
    if full:
        server_args.append("--full")
    command = model_command(server_args, tools, prompt)
    for tool in tools:
        command[-1:-1] = ["-c", f'mcp_servers.corelx.tools.{tool}.approval_mode="approve"']
    with tempfile.TemporaryDirectory(prefix="corelx-model-") as cwd:
        run = subprocess.run(command, cwd=cwd, capture_output=True, timeout=180)
    calls = []
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") or {}
        if (event.get("type") == "item.completed" and item.get("type") == "mcp_tool_call"
                and item.get("server") == "corelx" and item.get("tool") in tools):
            out = item.get("result") or {}
            content = next((p["text"] for p in out.get("content", []) if p.get("type") == "text"), "{}")
            try:
                body = json.loads(content)
            except ValueError:
                body = {}
            ok = body.get("ok") is True and not item.get("error")
            args = item.get("arguments") or {}
            if isinstance(args, str):
                args = json.loads(args)
            row = {"tool": item["tool"], "args": {k: v for k, v in args.items() if k != "doc_id"}, "ok": ok}
            if not ok:
                row["error"] = body.get("error") or item.get("error") or content[:300]
            calls.append(row)
    trace = {"prompt": prompt, "calls": calls, "codex_exit": run.returncode}
    with (directory / "calls.json").open("x", encoding="utf-8") as f:
        json.dump(trace, f, ensure_ascii=False, indent=2)
    print(json.dumps(trace, ensure_ascii=True))
    readback = directory / "readback.json"
    if not readback.exists():
        return 1
    result = json.loads(readback.read_text(encoding="utf-8"))
    print(json.dumps(result, ensure_ascii=True))
    shapes = {s["type"]: s for s in result["shapes"]}
    sheet, rect, caption = (fixture[k] for k in TOOLS)
    verified = (result["pages"] == 1 and result["size_mm"] == [sheet["width_mm"], sheet["height_mm"]]
                and len(result["shapes"]) == 2
                and shapes.get(1, {}).get("bounds_mm") == [rect[k] for k in ("x_mm", "y_mm", "width_mm", "height_mm")]
                and shapes.get(6, {}).get("text") == caption["text"]
                and shapes[6]["bounds_mm"][:2] == [caption["x_mm"], caption["y_mm"]])
    return 0 if (run.returncode == 0 and verified and
                 Counter(c["tool"] for c in calls if c["ok"]) == Counter(tools)) else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        worker = Worker(lambda: LayoutProbe(Path(sys.argv[2]), "--full" in sys.argv[3:]))
        try:
            asyncio.run(serve(worker))
        finally:
            worker.close(wait=True)
    else:
        sys.exit(main(full=sys.argv[1:] == ["--full"]))
