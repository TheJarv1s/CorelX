"""Real Codex acceptance turn on a new, operator-asset-free vector specimen."""
import asyncio
from pathlib import Path
import sys

from codex_waymark import BlankProbe, ROOT, Storage, Worker, model_turn, serve, write_json


TOOLS = ["create_document", "create_ellipse", "create_rectangle", "create_path", "create_text",
         "set_fill", "set_outline", "format_text", "name_shape", "duplicate_shape", "move_shape",
         "group_shapes", "boolean_shapes", "convert_to_curves_copy", "outline_to_object_copy",
         "break_apart_curve_copy", "define_symbol", "place_symbol", "set_symbol_fill", "inspect_nodes",
         "inspect_owned_shape", "document_tree", "save_as", "export_preview", "export_pdf", "export_svg"]
BRIEF = """Сверстай на новом белом листе 150 × 90 мм пробник RELAY для мастерской вывесок.
В верхнем ряду слева оставь исходную окружность диаметром 18 мм, без заливки, с синей обводкой 2 мм (RGB 30,70,110).
Рядом покажи именно геометрию этой обводки как отдельное залитое векторное кольцо без пера с прозрачным отверстием.
Раздели копию получившегося составного кольца на самостоятельные наружный и внутренний контуры.
Поставь их дальше в том же ряду как два разнесённых залитых диска, больший синий, меньший янтарный RGB 230,150,40.
Все четыре образца должны быть видны отдельно. Внизу сделай три квадратные метки по 9 × 9 мм без пера
с левыми верхними углами (12,62), (46,62) и (80,62) мм от верха и левого края листа.
Это три настоящих экземпляра одного именованного локального символа Pulse. Сначала сделай его янтарным;
после размещения всех трёх измени заливку самого определения на бирюзовую RGB 20,130,105, чтобы обновились все три.
Добавь одну редактируемую подпись RELAY в свободном месте. Сохрани relay.cdr, SVG страницы с живым текстом,
одностраничную пробу PDF и предпросмотр PNG 144 DPI с той же основой имени relay. Сообщи результат."""


class RelayProbe(BlankProbe):
    allowed_tools = TOOLS


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        worker = Worker(lambda: RelayProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(worker))
        finally:
            worker.close(wait=True)
    else:
        directory = Storage(ROOT / "test-output").directory()
        write_json(directory / "assets.json", {})
        print("evidence", directory, flush=True)
        sys.exit(model_turn(directory, Path(__file__).resolve(), TOOLS, BRIEF))
