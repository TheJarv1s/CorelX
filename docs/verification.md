# Verification

[CorelX](../README.md) · [Руководство](../README.ru.md)

| Check | Recorded result | Environment |
| --- | --- | --- |
| Offline unit suite | 40 tests passed | Python 3.12, no CorelDRAW connection required |
| MCP operation matrix | All 71 tools in the current catalog were exercised through stdio, including expected refusals | Windows, CorelDRAW 26.2.0.170 |
| PRISM design brief | 20 successful calls in 87 seconds, 63 tools offered to the model | Windows, CorelDRAW 26.2.0.170, Python 3.12.13, Codex CLI 0.179.0-alpha.5.1 |

The PRISM results are from an earlier desktop validation. The Codex CLI log identified the client version but did not report the model identifier.

## What was measured in PRISM

| MCP call in the recorded run | Independent check |
| --- | --- |
| 5 · `set_drop_shadow` | Moving the shadow in a reopened copy changed which side of the rectangle was shaded. |
| 9 · `set_envelope` | Editing the four envelope corners restored a rectangular silhouette on the original shape type. |
| 13 · `set_frame_columns` | CorelDRAW reported an 8.0001 mm gutter. Changing the frame to one column made it overflow. |
| 17–20 · `save_as`, `export_pdf`, `export_svg`, `export_preview` | PDF had one 150 × 90 mm page. PDF and SVG placed all six words in the expected columns. The reopened CDR matched the PNG pixel for pixel in RGB. |

## Reproduce the checks

From the repository root, run the offline suite first.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

The full MCP matrix uses the installed CorelDRAW and writes synthetic documents and exports.

```powershell
.\.venv\Scripts\python.exe -u scripts/mcp_check.py
```

The optional model run requires a signed-in Codex CLI. It sends a synthetic brief and text tool results to the model. The output directory printed at startup contains the local trace and generated files. Use that directory as the verifier argument. The verifier uses CorelDRAW, pypdf, Poppler and headless Chrome.

```powershell
.\.venv\Scripts\python.exe -u scripts/codex_prism.py
.\.venv\Scripts\python.exe scripts/verify_prism.py test-output/run-REPLACE
```

The [brief and model harness](../scripts/codex_prism.py), [file verifier](../scripts/verify_prism.py) and [MCP matrix](../scripts/mcp_check.py) are included for inspection.
