"""Model-selected tools on a new local synthetic specimen."""
import asyncio
from pathlib import Path
import sys

from codex_waymark import BlankProbe, ROOT, Storage, Worker, model_turn, serve, write_json

TOOLS = ["create_document", "create_ellipse", "create_rectangle", "create_path", "create_text",
         "create_paragraph", "move_shape", "format_text", "format_word", "set_fill", "set_outline",
         "name_shape", "create_guide", "document_tree", "inspect_owned_shape", "save_as",
         "export_svg", "export_pdf", "export_preview"]
BRIEF = """Оформи одностраничную карточку для вымышленной выставки, 120 × 80 мм, на белой бумаге.
Слева внутри страницы поставь бирюзовый круг диаметром 18 мм, RGB 20,120,160, без обводки.
Справа от него размести единую редактируемую строку «NOVA CLUB NOVA» шрифтом Arial 16 пт.
Только второе NOVA выдели полужирным и тем же бирюзовым цветом. Первое NOVA и CLUB оставь обычными чёрными.
На странице должны быть две настоящие непечатные направляющие: вертикальная в 12 мм от левого края
и горизонтальная в 16 мм от верхнего. Используй их для размещения элементов. На бумаге видны только круг и строка.
Сохрани редактируемый оригинал nova.cdr, пробу nova.pdf и предпросмотр nova.png при 144 DPI.
Подготовь также векторный файл всей страницы nova.svg с живым текстом и отдельный nova-mark.svg
только с круглым знаком по его габаритам. Выполни работу и сообщи, что получилось."""


class NovaProbe(BlankProbe):
    allowed_tools = TOOLS


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        worker = Worker(lambda: NovaProbe(Path(sys.argv[2])))
        try:
            asyncio.run(serve(worker))
        finally:
            worker.close(wait=True)
    else:
        directory = Storage(ROOT / "test-output").directory()
        write_json(directory / "assets.json", {})
        print("evidence", directory, flush=True)
        sys.exit(model_turn(directory, Path(__file__).resolve(), TOOLS, BRIEF))
