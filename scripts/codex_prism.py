"""A real Codex turn on a blank document with synthetic artwork only."""
import asyncio
from pathlib import Path
import sys

from codex_folio import TOOLS
from codex_waymark import BlankProbe, ROOT, Storage, Worker, model_turn, serve, write_json


BRIEF = """Сверстай новый одностраничный пробник PRISM, белый лист 150 × 90 мм. Координаты
даны от левого верхнего угла, в миллиметрах. Слева вверху положи бирюзовый прямоугольник
40 × 18 в (14,14), цвет RGB 28/132/120, без обводки. У него должна быть собственная
редактируемая мягкая плоская тень цвета RGB 32/46/64 со смещением на 5 мм вправо и
4 мм вниз, непрозрачностью 65% и растушёвкой 6 по шкале Corel.
Справа начни с янтарного прямоугольника 44 × 18 в (85,14), RGB 230/157/48 без обводки.
Деформируй его живой оболочкой в трапецию с углами (93,14), (121,14), (129,32), (85,32).
Оригинальный тип фигуры и редактируемая оболочка должны сохраниться в CDR.
В (12,38) поставь редактируемый заголовок PRISM шрифтом Arial Bold 16 пт.
Внизу набери шесть отдельных абзацев Arial 12 пт обычного начертания, по одному слову
на строку в таком порядке: NORTH, EAST, SOUTH, WEST, DAWN, DUSK. Это одна абзацная
рамка в (12,54), размером 126 × 17 мм, внутри две одинаковые колонки с промежутком
8 мм. По три строки в каждой колонке. Сделай prism.cdr, одностраничный prism.pdf,
prism.svg с живым текстом и prism.png при 144 dpi."""


class PrismProbe(BlankProbe):
    allowed_tools = TOOLS


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        worker = Worker(lambda: PrismProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(worker))
        finally:
            worker.close(wait=True)
    else:
        directory = Storage(ROOT / "test-output").directory()
        write_json(directory / "assets.json", {})
        print("evidence", directory, flush=True)
        sys.exit(model_turn(directory, Path(__file__).resolve(), TOOLS, BRIEF))
