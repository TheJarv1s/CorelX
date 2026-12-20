"""Run a real Codex MCP acceptance turn on a blank synthetic print specimen."""
import asyncio
from pathlib import Path
import sys

from codex_waymark import BlankProbe, ROOT, Storage, Worker, model_turn, serve, write_json


TOOLS = ["create_document", "create_ellipse", "create_rectangle", "create_path", "create_text",
         "set_fill", "set_outline", "format_text", "name_shape", "move_shape", "duplicate_shape",
         "rotate_shape", "skew_shape", "gradient_fill", "create_blend", "set_blend_steps",
         "set_overprint", "inspect_owned_shape", "document_tree", "preflight_document",
         "order_shape", "save_as", "export_preview", "export_pdf", "publish_pdf", "export_svg"]
BRIEF = """Сделай новый синтетический образец SHIFT на белой странице 150 × 90 мм. Все координаты даны
от верхнего левого угла. Вверху слева поставь голубой прямоугольник 20 × 12 мм в (10,10),
без обводки, и наклони его по горизонтали на +25 градусов, сохранив левый верхний угол габаритов.
Во втором ряду сделай живой переход от голубого квадрата 8 × 8 мм в (10,34) к пурпурному
кругу 12 × 12 мм в (124,32), оба без обводки. Сначала поставь три промежуточные фигуры,
затем измени тот же переход на пять. Оба конца должны остаться редактируемыми.
Внизу положи жёлтую плашку в (10,58), 110 × 22 мм. Поверх неё поставь два прямоугольника
20 × 10 мм в (26,64) и (78,64). У обоих голубая заливка и пурпурная обводка 2 мм.
Слева задай наложение только для заливки, справа только для обводки; второй канал в каждом
случае должен работать с вывороткой. Цвета пробника — чистые процессные C, M и Y по 100%.
В свободном верхнем правом углу поставь редактируемую подпись SHIFT. Выпусти shift.cdr,
PNG 144 dpi, полноформатный SVG с живым текстом и одностраничный CMYK PDF/X-4 с сохранением
наложений, встроенными шрифтами и текущим CMYK-профилем листа. Для этой синтетической пробы
вылеты 0 мм, без меток, минимальное разрешение 144 dpi. Для всех файлов используй имя shift."""


class ShiftProbe(BlankProbe):
    allowed_tools = TOOLS


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        worker = Worker(lambda: ShiftProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(worker))
        finally:
            worker.close(wait=True)
    else:
        directory = Storage(ROOT / "test-output").directory()
        write_json(directory / "assets.json", {})
        print("evidence", directory, flush=True)
        sys.exit(model_turn(directory, Path(__file__).resolve(), TOOLS, BRIEF))
