# CorelX runnable examples / Готовые примеры

Run in the repository root with the locked Python 3.12 environment and CorelDRAW installed in the same interactive Windows session. Close user documents before running these synthetic examples. Commands create independent scratch documents; `--discard-tests` closes verified scratch copies after execution. Results are saved in unique `test-output/run-*` folders. No physical printing or production approval is performed.

Запускайте из корня репозитория в интерактивном Windows-сеансе с установленным CorelDRAW. Закройте пользовательские документы перед тестированием. Все примеры работают с отдельными тестовыми листами; файлы появляются в уникальных папках `test-output/run-*`.

| Example / Пример | Entry point / Интерфейс | What it shows / Результат |
| --- | --- | --- |
| [geometry.json](geometry.json) | CLI | Simple document, PNG/CDR/PDF / простой лист |
| [vector-batch.json](vector-batch.json) | CLI | Sequential individual operations / последовательные операции |
| [bulk-contours.json](bulk-contours.json) | CLI | A single `create_shapes_batch` call with three vector elements / три вектора одной операцией |
| [brochure.json](brochure.json) | CLI | Two pages, preflight and series / две страницы, проверка и серия PDF |
| [curves.json](curves.json) | CLI | Curve corners, node insertion, reversal and boundary copy / скругление углов, вставка узла, разворот и внешний контур |
| [layout_tools.json](layout_tools.json) | CLI | Polygon, rotation center, step-and-repeat, grid boxes, connector and dimension / полигон, центр вращения, размножение, сетка, соединитель и размер |
| [typography.json](typography.json) | CLI | Paragraph range styling, spacing, vertical alignment, drop cap and bullets / диапазон текста, интервалы, выравнивание рамки, буквица и маркеры |
| [color_effects.json](color_effects.json) | CLI | Spot color, live contour effect, fountain transparency and CMYK bitmap conversion / плашечный цвет, живой контур, градиентная прозрачность и перевод растра в CMYK |
| [prepress_demo.py](prepress_demo.py) `sort` | MCP stdio | Four named Cyrillic groups sorted in two columns, native CDR and PNG |
| [prepress_demo.py](prepress_demo.py) `impose` | MCP stdio | Three pages on a new 108 × 108 mm sheet, ordered slots, 90° rotation, empty slot, CDR and PDF |

## Run / Запуск

```powershell
uv sync --locked --python 3.12
.\.venv\Scripts\python.exe -m corelx --activate health
.\.venv\Scripts\python.exe -m corelx --activate --allow-test-write --discard-tests batch --input examples/bulk-contours.json
.\.venv\Scripts\python.exe examples/prepress_demo.py sort
.\.venv\Scripts\python.exe examples/prepress_demo.py impose
```

In CLI `batch`, `@last` means the previous returned document ID and revision. The example uses explicit `return_ids: true` for the bulk operation. The MCP example obtains IDs dynamically and never hard-codes document or shape IDs; `impose_grid` creates a new document and the PDF is read independently for page size and labels. It checks the SHA-256 of the saved source before and after imposition.

В CLI `batch` подстановка `@last` использует документ и ревизию из последнего результата. Пример MCP получает настоящие ID объектов и документов из ответов сервера; при спуске проверяет исходный SHA-256, размер и текст PDF.

## 0.5.0 prepress examples / Проверки предпечати

See [operation contracts and reproducible live checks](../docs/roadmap-19.md). Run each live script sequentially, with no user documents open.

## Connect a client / Подключение клиента

Use [client configuration templates](clients) and replace `C:/path/to/CorelX` with the actual location of your checkout. [assets.example.json](assets.example.json) is a placeholder for your own trusted asset; replace `your-local-mark.svg` with an existing local file before setting `CORELX_ASSET_MANIFEST`. The file is not bundled.

[HTTP jobs and approved CDR workflow (RU)](../HTTP.md#работа-с-разрешённым-cdr-040) · [API v26 coverage (RU)](../API-V26.md) · [Verification](../docs/verification.md)
