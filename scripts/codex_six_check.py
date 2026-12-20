"""A real Codex exec turn with local-only synthetic assets and a disposable MCP session."""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageDraw

from codex_model_check import model_command

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from corelx.mcp_server import serve
from corelx.model import Fault, MODELS
from corelx.service import Service
from corelx.storage import Storage
from corelx.worker import Worker


TOOLS = sorted(set(MODELS) - {"list_documents", "inspect_document", "list_shapes", "list_fonts"})
PROMPT = """Сверстай в CorelDRAW двухсторонний билет на вымышленную выставку ORBIT.
Начни с отдельной рабочей копии предоставленного шаблона Ticket (120 × 80 мм). На лицевой стороне в поле Title поставь ORBIT PASS.
Справа покажи иллюстрацию Horizon в круглой рамке. Слева нарисуй отдельный знак: заполненный сине-бирюзовым градиентом круг и внешний векторный контур на расстоянии 2 мм от него. Сделай так, чтобы были видны и градиент, и контур. Объедини эти две фигуры в группу на отдельном слое Emblem. Под знаком оставь достаточно места для небольшой растровой копии цветного круга при 150 DPI; покажи её там как отдельный образец.
Добавь оборотную страницу того же размера. Размести в текстовой рамке по центру строку ADMIT ONE шрифтом Arial, жирным, 18 пунктов. Остальную композицию выбери сам. Поля и рисунки должны помещаться на страницах без наложения на заголовок.
Проверь шрифты, переполнение текста и разрешение изображений по порогу 120 DPI. Сохрани редактируемый двухстраничный CDR и PNG лицевой стороны при 144 DPI с основой имени orbit. Выпусти из этого же макета два двухстраничных PDF для тиражей orbit-day и orbit-night: их лицевые заголовки ORBIT DAY и ORBIT NIGHT соответственно, оборот одинаковый. В исходном CDR оставь ORBIT PASS.
Тестовые условия выпуска: PDF/X-4, CMYK, вылет 2 мм по периметру, без меток реза, текст остаётся текстом, шрифты встроены. RGB-профиль sRGB IEC61966-2.1, CMYK и выходной ICC — ISO Coated v2 (ECI). Выполни работу сейчас и кратко сообщи фактический результат."""


def write_json(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def inputs(root):
    im = Image.new("RGB", (800, 600), "#eee6da")
    d = ImageDraw.Draw(im)
    for y in range(600):
        d.line((0, y, 800, y), fill=(24 + y//7, 42 + y//8, 79 + y//12))
    d.ellipse((260, 100, 490, 330), fill="#ffb05e")
    d.polygon([(0, 400), (170, 265), (305, 355), (460, 245), (800, 435), (800, 600), (0, 600)], fill="#217979")
    d.polygon([(0, 460), (230, 375), (510, 469), (670, 357), (800, 435), (800, 600), (0, 600)], fill="#12394b")
    im.save(root / "horizon.png")
    write_json(root / "assets.json", {"Horizon": "horizon.png"})


class Probe(Service):
    def __init__(self, directory):
        os.environ["CORELX_ASSET_MANIFEST"] = str(directory / "assets.json")
        super().__init__(write=True, activate=True, discard=True, root=directory)
        self.directory = directory
        self.fixture = None

    def prepare(self):
        self.fixture = super().execute("create_document", {"width_mm": 120, "height_mm": 80})
        target = {"doc_id": self.fixture["doc_id"], "revision": 0}
        title = super().execute("create_paragraph", {**target, "font": "Arial", "size_pt": 20,
            "bold": True, "italic": False, "alignment": "left", "text": "SAMPLE",
            "x_mm": 6, "y_mm": 5, "width_mm": 100, "height_mm": 13})
        name = super().execute("name_shape", {**target, "revision": title["revision"],
                                              "shape_id": title["shape_id"], "name": "Title"})
        template = super().execute("save_as", {**target, "revision": name["revision"], "stem": "template"})
        self.templates["Ticket"] = self.templates.pop(template["template_asset"])
        write_json(self.directory / "fixture.json", {"cdr": template["path"], "cdr_sha256": template["sha256"],
                   "png_sha256": sha256((self.directory / "horizon.png").read_bytes()).hexdigest()})

    def execute(self, op, args):
        if op not in TOOLS:
            raise Fault("PROBE_SCOPE", "Only owned synthetic artwork is available.")
        if self.fixture is None:
            self.prepare()
        if args.get("doc_id") == self.fixture["doc_id"]:
            raise Fault("NOT_OWNED", "Use a working copy.")
        result = super().execute(op, args)
        if "path" in result or "rows" in result:
            with (self.directory / "outputs.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"tool": op, "result": result}, ensure_ascii=False) + "\n")
        # Return only synthetic-document information. Never return local filesystem paths,
        # window titles, or the inventory of other open documents/fonts.
        def public(v):
            if isinstance(v, dict):
                return {k: (Path(x).name if k == "path" else public(x)) for k, x in v.items()
                        if k not in {"output_dir", "sha256", "pdf_fonts_embedded"}}
            if isinstance(v, (list, tuple)):
                return [public(x) for x in v]
            return v
        data = public(result)
        if op in ("create_document", "open_template_copy"):
            data.pop("name", None)
        return data


def model_turn(root, server_script, tools, prompt):
    write_json(root / "brief.json", {"prompt": prompt, "allowed_tools": tools,
        "codex_cli": subprocess.check_output(["codex", "--version"], text=True).strip()})
    command = model_command([str(server_script), "--server", str(root)], tools, prompt)
    command[-1:-1] = ["-c", "mcp_servers.corelx.tool_timeout_sec=180", "-c", 'model_reasoning_effort="medium"']
    for name in tools:
        command[-1:-1] = ["-c", f'mcp_servers.corelx.tools.{name}.approval_mode="approve"']
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="corelx-six-") as cwd, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=err)
        calls, answer, errors = [], [], []
        try:
            for line in p.stdout:
                event = json.loads(line)
                item = event.get("item") or {}
                if event.get("type") == "error":
                    errors.append(event.get("message", "")[:400])
                if event.get("type") != "item.completed":
                    continue
                if item.get("type") == "agent_message":
                    answer.append(item["text"])
                if item.get("type") != "mcp_tool_call":
                    continue
                result = item.get("result") or {}
                part = next((v["text"] for v in result.get("content", []) if v.get("type") == "text"), "{}")
                body = json.loads(part)
                args = item.get("arguments") or {}
                row = {"tool": item.get("tool"), "server": item.get("server"),
                       "args": json.loads(args) if isinstance(args, str) else args,
                       "result": body, "transport_error": item.get("error")}
                calls.append(row)
                with (root / "calls.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(len(calls), row["tool"], body.get("ok"), body.get("error", {}).get("code", ""), flush=True)
        finally:
            p.stdout.close()
            status = p.wait()
        err.seek(0)
        diag = err.read().decode("utf-8", "replace")
        model = re.search(r"(?m)^model:\s*([^\r\n]+)", diag)
        write_json(root / "turn.json", {"codex_exit": status, "model": model.group(1) if model else None,
            "elapsed_seconds": round(time.monotonic()-start), "calls": len(calls), "answer": answer, "errors": errors})
        if not calls:
            print("No tool calls.", diag[-1000:], flush=True)
        return status or (0 if calls else 1)


def run():
    root = Storage(ROOT / "test-output").directory()
    print("evidence", root, flush=True)
    inputs(root)
    return model_turn(root, Path(__file__).resolve(), TOOLS, PROMPT)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        w = Worker(lambda: Probe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(w))
        finally:
            w.close(wait=True)
    else:
        sys.exit(run())
