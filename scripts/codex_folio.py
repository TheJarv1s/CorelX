"""A real MCP client receives an editorial brief and a blank synthetic workspace."""
import asyncio
from pathlib import Path
import sys

from codex_six_check import TOOLS as OWNED_TOOLS
from codex_waymark import BlankProbe, ROOT, Storage, Worker, model_turn, serve, write_json


TOOLS = sorted(set(OWNED_TOOLS) - {"health", "list_assets", "import_asset", "open_template_copy"})
BRIEF = """Сверстай на новом белом листе 150 × 90 мм редакционную карточку FOLIO. В левом
верхнем углу (10,8 мм) набери FOLIO фигурным текстом Arial Bold 24 пт. Дай буквам
больше воздуха: межбуквенный интервал 40 по шкале Corel при исходном нуле, кегль сохрани.
Ниже набери шесть отдельных абзацев Arial 12 пт обычного начертания, по одному слову
на строке: ALPHA, BRAVO, CHARLIE, DELTA, ECHO, FOXTROT. Это единый редактируемый текст
с автоматическим перетеканием. Начало поставь в рамку (10,35) размером 60 × 12 мм, продолжение
в рамку (82,35) размером 58 × 35 мм. Все шесть слов должны быть видны.
Внизу положи полосу без обводки в (10,75), размер 130 × 8 мм. Заливка непрерывная,
слева направо: тёмно-синяя RGB 18/44/90 на левом краю, бирюзовая 22/159/147 на 30%,
янтарная 245/188/61 на 70%, коралловая 196/67/48 на правом краю. В исходнике полоса
должна остаться одной фигурой с редактируемой заливкой. Выпусти folio.cdr, folio.svg
с живым текстом, одностраничную пробу folio.pdf и предпросмотр folio.png при 144 dpi."""


class FolioProbe(BlankProbe):
    allowed_tools = TOOLS


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        worker = Worker(lambda: FolioProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(worker))
        finally:
            worker.close(wait=True)
    else:
        directory = Storage(ROOT / "test-output").directory()
        write_json(directory / "assets.json", {})
        print("evidence", directory, flush=True)
        sys.exit(model_turn(directory, Path(__file__).resolve(), TOOLS, BRIEF))
