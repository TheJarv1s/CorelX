# Verification

[CorelX](../README.md) · [Руководство](../README.ru.md)

| Check | Recorded result | Environment |
| --- | --- | --- |
| Offline unit suite, v0.3.0 | 58 tests passed | Python 3.12, no CorelDRAW connection required |
| MCP operation matrix, v0.3.0 | All 72 operations exercised through stdio, including expected refusals | Windows, CorelDRAW 26.2.0.170 |
| PRISM design brief | 20 successful calls in 87 seconds, 63 tools available during the run | Earlier Windows desktop validation, CorelDRAW 26.2.0.170, Python 3.12.13 |

## Batch performance

CorelX v0.3.0 was verified on Windows with CorelDRAW 26.2.0.170 using a synthetic 440 × 440 mm document containing 1,695 closed six-node contours.

| Transport or check | Recorded result |
| --- | --- |
| MCP batch | 2.698 s, zero errors; previously about 110 s on v0.2.1, with a client timeout after 60 s |
| CLI batch | 6.084 s, including process startup and a 625,638-byte input |
| Loopback REST batch | 3.536 s; repeat of the idempotency key returned the original job |
| CDR and Undo | Saved and reopened; one Undo removed the batch and preserved the control shape |
| Lockfile | `uv lock --check --offline` passed |

Timings depend on the machine, CorelDRAW version and geometry. Synthetic tests do not establish correctness for all production files. The batch engine uses internally generated SVG; the external SVG import restrictions remain unchanged.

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

The batch tests exercise native document output, Undo and the CLI/REST transports:

```powershell
.\.venv\Scripts\python.exe -B scripts\check_shapes_batch.py
.\.venv\Scripts\python.exe -B scripts\check_shapes_batch_transports.py
```

The [PRISM file verifier](../scripts/verify_prism.py) and [MCP matrix](../scripts/mcp_check.py) are available for inspection.
