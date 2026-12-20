"""Real model acceptance turn with a blank synthetic page and no operator assets."""
import asyncio
import json
from pathlib import Path
import sys

from codex_six_check import Probe, ROOT, Storage, Worker, model_turn, serve, write_json


TOOLS = ["create_document", "create_text", "edit_text", "format_text", "create_rectangle",
         "create_path", "set_fill", "set_outline", "duplicate_shape", "move_shape", "order_shape",
         "set_rectangle_corners", "mirror_shape", "convert_to_curves_copy", "inspect_nodes",
         "name_shape", "inspect_owned_shape", "document_tree", "save_as", "export_preview", "export_pdf"]
PROMPT = """Сделай новый одностраничный указатель WAYMARK, 120 × 80 мм. Используй ровно пять объектов.
Фон — светлый прямоугольник с полями 4 мм, все четыре угла плавно скруглены радиусом 6 мм.
В верхней половине поставь две контрастные треугольные стрелки одного размера, тёмным цветом.
Нарисуй одну стрелку вправо и зеркально отрази её копию по горизонтали в другом месте, чтобы она указывала влево.
В нижней половине помести редактируемую фигурную надпись WAYMARK. Ниже сделай отдельную точную
векторную копию этой надписи в кривых. Обе должны читаться, без пересечений и в пределах фона.
Сохрани макет waymark в CDR, сделай предпросмотр PNG при 144 DPI и одностраничную пробу PDF с тем же именем.
Выполни работу и сообщи, что получилось."""


class BlankProbe(Probe):
    allowed_tools = TOOLS

    def prepare(self):
        self.fixture = {"doc_id": "no-template"}

    def execute(self, op, args):
        from corelx.model import Fault
        if op not in self.allowed_tools:
            raise Fault("PROBE_SCOPE", "Only the new synthetic sign is available.")
        data = super().execute(op, args)
        if op == "create_document":
            doc = self.documents[data["doc_id"]].doc
            with (self.directory / "windows.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"doc_id": data["doc_id"], "window": doc.Name}) + "\n")
        return data


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        w = Worker(lambda: BlankProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(w))
        finally:
            w.close(wait=True)
    else:
        root = Storage(ROOT / "test-output").directory()
        write_json(root / "assets.json", {})
        print("evidence", root, flush=True)
        sys.exit(model_turn(root, Path(__file__).resolve(), TOOLS, PROMPT))
