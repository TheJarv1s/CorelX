# CorelX

[![Offline tests on main](https://github.com/TheJarv1s/CorelX/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/TheJarv1s/CorelX/actions/workflows/tests.yml?query=branch%3Amain)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)](https://github.com/TheJarv1s/CorelX/blob/main/pyproject.toml)
[![MIT License](https://img.shields.io/badge/License-MIT-218739)](https://github.com/TheJarv1s/CorelX/blob/main/LICENSE)
[![Tested with CorelDRAW 26.2.0.170](https://img.shields.io/badge/CorelDRAW-26.2.0.170-218739)](https://github.com/TheJarv1s/CorelX/blob/main/docs/verification.md)
[![Glama MCP Server](https://glama.ai/mcp/servers/TheJarv1s/CorelX/badges/score.svg)](https://glama.ai/mcp/servers/TheJarv1s/CorelX)

**English** · [Русский](https://github.com/TheJarv1s/CorelX/blob/main/README.ru.md)

![CorelX — agent-controlled vector design. The CX monogram beside a fox illustration with Bézier handles.](https://raw.githubusercontent.com/TheJarv1s/CorelX/main/docs/corelx-agent-cover.jpg)

Give an agent a brief, then open the editable result in CorelDRAW. CorelX 1.1.0 (stable release) exposes 141 operations (21 read / 120 write) through the standalone AXI CLI, MCP, JSON batch CLI and a loopback HTTP API. Live automation requires **Windows + CorelDRAW 2025 (v26.2)** and Python 3.12 running in the same interactive Windows session as CorelDRAW via the official v26 COM API.

See [batch verification](https://github.com/TheJarv1s/CorelX/blob/main/docs/verification.md#batch-performance) for the 1,695-shape MCP, CLI and loopback REST checks.

## What's new in 1.1.0

- Nineteen native CorelDRAW v26 operations across AXI CLI, MCP, JSON CLI and loopback REST, bringing the catalog to **141 operations (21 read / 120 write)**: `convert_colors`, `list_arrowheads`, `diff_page`, `delete_shape`, `delete_layer`, `delete_page`, `delete_guides`, `set_locked`, `select_shapes`, `zoom_view`, `replace_text` (preserving inline formatting via `IVGText.Replace`), `copy_to_page`, `set_outline_arrow`, `copy_properties`, `place_text_inside`, `clone_shape`, `extrude_shape`, `distort_shape`, and `clear_effect`.
- Reliability and speed upgrades: queued request timeouts no longer tear down the live STA worker; Windows GDI font discovery (`~10 ms`) with lazy COM fallback; read-only COM busy retries on `guard()` and `baseline()`; and template reopening support for live extrude groups (`kind=11`).
- Live-verified on CorelDRAW 26.2.0.170 with a runnable [object operations example](https://github.com/TheJarv1s/CorelX/blob/main/examples/object_ops.json). Thanks to [@linjian0507](https://github.com/linjian0507) ([CorelX-Pro](https://github.com/linjian0507/CorelX-Pro)) for the community ideas adapted and verified in this release.

## What's new in 1.0.2

- Use absolute GitHub URLs for the cover image, Russian README link, badges, and documentation links in `README.md` so the PyPI project page renders the artwork and links cleanly.

## What's new in 1.0.1

- PyPI distribution metadata (`authors`, `classifiers`, `keywords`, `[project.urls]`) and additive STDIO MCP entry points (`corelx` and `corelx-mcp`) alongside `corelx-axi`, keeping the 122-operation catalog and all `corelx-axi` contracts unchanged.
- Official MCP Registry manifest (`server.json` for `io.github.TheJarv1s/corelx`) and automated OIDC release workflow for PyPI and the MCP Registry.

## What's new in 1.0.0

- Stable `1.0.0` release adding eight color, bitmap, and live-effect operations, bringing the catalog to **122 operations (18 read / 104 write)** across AXI CLI, MCP, JSON CLI and loopback REST: `set_spot_color`, `set_fountain_transparency`, `adjust_color_tone`, `resample_bitmap`, `convert_bitmap_mode`, `trace_bitmap_copy`, `create_contour_effect`, and `set_lens_effect`.
- `Service.check_template` now accepts saved CDR templates containing live contour groups (`kind=13`) and drop shadow groups (`kind=16`).
- Verified CorelDRAW v26.2 COM notes: `set_spot_color` `by_name` mode expects a CorelDRAW palette GUID (`PaletteIdentifier`, e.g. `fc6ccd74-10a8-4152-8901-a51facb47785` for PANTONE Coated) rather than a display name; `create_contour_effect` in `to_center` mode calculates steps automatically from geometry and `offset_mm` (ignoring the passed `steps`); `set_fountain_transparency` reapplies `MergeMode` and `AppliedTo` after creation; and `resample_bitmap` preserves physical page bounds when only pixel dimensions are provided.
- Live-verified on CorelDRAW 26.2.0.170 with a runnable [color and effects example](https://github.com/TheJarv1s/CorelX/blob/main/examples/color_effects.json).

## What's new in 0.9.0

- Eight text and typography operations, bringing the catalog to **114 operations (18 read / 96 write)** across AXI CLI, MCP, JSON CLI and loopback REST: `fit_text_to_path`, `convert_text_kind`, `format_text_range`, `set_paragraph_spacing`, `set_text_frame_alignment`, `set_opentype_features`, `set_bullets`, and `set_drop_cap`.
- Merge Windows `SYMBOL_CHARSET` font families into `installed_fonts()` so symbol fonts omitted by CorelDRAW v26.2 `App.FontList` are recognized by `list_fonts` and text operations.
- Verified CorelDRAW v26.2 COM notes: `set_opentype_features` validates tags globally via `App.GetSupportedOpenTypeFeatures()` without per-font GSUB checks; `set_bullets` defaults to the target text font when `font` is omitted and sets `BulletHangingIndent` explicitly.
- Live-verified on CorelDRAW 26.2.0.170 with a runnable [typography example](https://github.com/TheJarv1s/CorelX/blob/main/examples/typography.json).

## What's new in 0.8.0

- Eight geometry, dimensioning, connector, and layout operations, bringing the catalog to **106 operations (18 read / 88 write)** across AXI CLI, MCP, JSON CLI and loopback REST: `create_polygon`, `create_spiral`, `create_grid_boxes`, `create_dimension`, `create_connector`, `repeat_shapes`, `set_rotation_center`, and `create_angled_guide`.
- Known CorelDRAW v26.2 COM limitation on `create_dimension`: formatting parameters (`prefix`, `suffix`, `precision`, `show_units`, `boxed_text`) are ignored by v26.2 COM and fall back to document defaults.
- Clearer `COM_UNAVAILABLE` hint in `corelx-axi` suggesting `--activate` (for example `corelx-axi health --activate`) while keeping attach-only as the default.
- Live-verified on CorelDRAW 26.2.0.170 with a runnable [layout tools example](https://github.com/TheJarv1s/CorelX/blob/main/examples/layout_tools.json).

## What's new in 0.7.0

- Eight curve and laser-cutting operations, bringing the catalog to **98 operations (18 read / 80 write)** across AXI CLI, MCP, JSON CLI and loopback REST: `reverse_curve`, `join_subpaths`, `reduce_nodes_copy`, `remove_overlaps_copy`, `insert_curve_node`, `set_bezier_handles`, `round_curve_corners`, and `create_boundary_copy`.
- Non-destructive curve cleanup with guardrails: `reduce_nodes_copy` checks geometric deviation against optional `max_deviation_mm`, `remove_overlaps_copy` creates an overlap-free copy, and `create_boundary_copy` always preserves source shapes.
- Live-verified on CorelDRAW 26.2.0.170 with a runnable [curves example](https://github.com/TheJarv1s/CorelX/blob/main/examples/curves.json).

## What's new in 0.6.0

- Installable `corelx-axi` executable, following the [AXI interface principles](https://axi.md/): TOON output, compact operation discovery, relevant help and a read-only live home view.
- Validate a batch before execution, explicitly confirm it and retrieve its result using a stable request ID. Saved CDRs remain independently verified.
- Optional project-local session setup and generated on-demand skill; no configuration changes during normal CLI use. Existing MCP, JSON CLI and REST behavior is preserved.

```powershell
uv sync --locked --python 3.12
uv run --no-sync corelx-axi
uv run --no-sync corelx-axi operations --query powerclip
uv run --no-sync corelx-axi batch --input examples/geometry.json
uv run --no-sync corelx-axi batch --input examples/geometry.json --confirm --request-id geometry-001
```

See the [AXI CLI guide](https://github.com/TheJarv1s/CorelX/blob/main/docs/axi-cli.md) for standalone installation, command examples, safety, and reproducible verification.

## What's new in 0.5.0

- Eight read-only diagnostics: page extents, layers, linked text, PowerClip, vector/text colors, bitmap DPI and link metadata, curve metrics, and rule-based object search.
- Eight editable CDR workflows: PowerClip extraction and positioning, fitting and linking/unlinking text frames, page sizing and ordering, layer state and ordering.
- Grid imposition accepts opt-in symmetric bleed allowances and supported locked-content PowerClips. Detailed preflight reports individual trim/bleed crossings and excludes hidden or non-printable local layers.
- Corrected stacking order across copied objects and layers, automatic page-name renumbering, local page extent calculation, and switching between owned documents after imposition.
- **119 offline tests, 90/90 live MCP operation coverage**, plus independent CDR readback, targeted PNG/Z-order regression checks and CLI/REST verification.
- See [operation contracts and limitations](https://github.com/TheJarv1s/CorelX/blob/main/docs/roadmap-19.md) and [verification](https://github.com/TheJarv1s/CorelX/blob/main/docs/verification.md#corelx-050-verification).

### Previously in 0.4.0

- Open an explicitly approved local CDR without requiring it to be already open, and work on an independent copy.
- Sort named top-level groups (including Cyrillic names) and impose pages into editable sheets with explicit order, rotation and empty slots.
- Faster verified saving: median Raspberry Pi sheet save/reopen **60.080 → 6.634 s (89% less time)** across five before/after MCP sessions; median end-to-end cycle 371.157 → 118.313 s.
- **83 offline tests and all 74 MCP operations verified** on CorelDRAW 26.2.0.170; eight real source drawings unchanged.

Known limits in 0.4.0: default grid imposition rejects unsupported content such as PowerClip and objects beyond the trim area; 0.5.0 extends this with explicit opt-in allowances; missing fonts require explicit temporary substitution and can change rendering. PDF proofs are not production-approved without the print provider's acceptance. See [measurements and limitations](https://github.com/TheJarv1s/CorelX/blob/main/docs/verification.md#verified-save-performance-040).

### One brief, four files

The **PRISM** integration test produced a 150 × 90 mm proof through 20 successful MCP calls.

| The brief asked for | What survived export |
| --- | --- |
| Six words in a single two-column frame | Two 59 mm columns with an 8 mm gutter. Word positions were checked in PDF and SVG. |
| A soft shadow and a trapezoid | The CDR retained the editable shadow and envelope. Changing each effect in a copy changed the rendered result. |
| An editable master and three proofs | CDR, PDF, SVG and PNG. Rendering the saved CDR reproduced every RGB pixel of the 850 × 510 PNG. |

See the [verification record](https://github.com/TheJarv1s/CorelX/blob/main/docs/verification.md#what-was-measured-in-prism).

## Install from PyPI (Windows + CorelDRAW 2025 v26.2)

Live automation requires **Windows**, **CorelDRAW 2025 (v26.2)**, and **Python 3.12** in the same interactive desktop session. Offline catalog discovery, schema inspection, and `corelx-axi batch` dry-run previews do not start CorelDRAW.

Run the STDIO MCP server directly in safe read-only mode via `uvx`:

```powershell
uvx corelx
uvx corelx --activate
uvx corelx --activate --allow-test-write --discard-tests
```

Install the standalone CLI executables (`corelx-axi`, `corelx-mcp`, `corelx`) from PyPI:

```powershell
uv tool install --python 3.12 corelx
# or
pip install corelx

corelx-axi --version
corelx-axi
corelx-mcp --help
```

Install the `corelx-axi` skill directly via [Skills.sh](https://skills.sh/):

```powershell
npx skills add TheJarv1s/CorelX
```

Or install the MCP server and skill together in Claude Code:

```text
/plugin marketplace add TheJarv1s/CorelX
/plugin install corelx@corelx
```

## Try it on Windows

From the repository root, install the locked dependencies with uv and Python 3.12. List the available operations without starting CorelDRAW.

```powershell
uv sync --locked --python 3.12
.\.venv\Scripts\python.exe -m corelx --list
```

For a live proof, run these commands in the interactive desktop session with CorelDRAW installed. The first reads the version and document count. The second creates a separate 120 × 80 mm document with a rectangle and text, then writes a CDR, PNG and PDF to a fresh directory under `test-output/`.

```powershell
.\.venv\Scripts\python.exe -m corelx --activate health
.\.venv\Scripts\python.exe -m corelx --activate --allow-test-write --discard-tests batch --input examples/geometry.json
```

## Connect an agent

After installing from PyPI (or directly via `uvx` without cloning), add CorelX as a local STDIO MCP server in your client configuration (read-only by default; append `--allow-test-write` to enable writes in newly created scratch documents):

```json
{
  "mcpServers": {
    "corelx": {
      "command": "uvx",
      "args": ["corelx", "--activate"]
    }
  }
}
```

From a local checkout, copy the settings from the [MCP stdio JSON](https://github.com/TheJarv1s/CorelX/blob/main/examples/clients/mcp.json) or adapt the [client configuration examples](https://github.com/TheJarv1s/CorelX/tree/main/examples/clients) into your client's local configuration. Replace **C:/path/to/CorelX** with the absolute path to this checkout. The default configuration permits reads. To create a proof, append `--allow-test-write` to the server's arguments, restart the connection and try this brief:

> Make a 120 × 80 mm ticket in a new document. Put ORBIT DAY above a blue rectangle, keep the title editable, and give me the CDR, a 144 DPI PNG and a single-page proof PDF.

```mermaid
flowchart LR
    A["Agent · MCP stdio"] --> S["CorelX service"]
    B["PowerShell · CLI"] --> S
    C["Local client · HTTP"] --> S
    S --> W["One Windows STA worker"]
    W --> D["CorelDRAW · v26 COM"]
```

### Glama MCP Directory

CorelX is listed on [Glama](https://glama.ai/mcp/servers/TheJarv1s/CorelX), where you can:

- browse all 141 indexed tools, their JSON schemas, and the server's quality score
- inspect the server online using [MCP Inspector](https://glama.ai/mcp/inspector)

[![CorelX MCP server on Glama](https://glama.ai/mcp/servers/TheJarv1s/CorelX/badges/card.svg)](https://glama.ai/mcp/servers/TheJarv1s/CorelX)

## What you can automate

| Area | Operations |
| --- | --- |
| Layout | Pages, layers, guides, groups, alignment, transforms and object order |
| Type | Linked frames, frame columns, text on path, artistic/paragraph conversion, character-range styling, paragraph spacing and indents, vertical alignment, OpenType features, bullets, drop caps, font settings and overflow checks |
| Illustration | Bézier paths, handle and node editing, corner rounding, node reduction, overlap cleanup, boundary curves, Boolean geometry, symbols, blends and editable envelopes |
| Appearance | Fills, spot/palette/registration colors, gradients, outlines, uniform and fountain transparency, tone adjustments (BCI, HSL, Color Balance, Gamma), shadows, live contours, live lenses and overprint controls |
| Bitmaps | Embedded bitmap resampling (pixel dimensions and DPI within 16 MP), color-mode conversion (Grayscale, RGB, CMYK, Lab), PowerTRACE vectorization, rasterization and pixel effects |
| Production | Allowlisted assets and template copies, preflight, CDR/PNG/SVG/PDF output and PDF series |

Use `--list` to discover the catalog and `--schema` to inspect one operation without starting CorelDRAW.

```powershell
.\.venv\Scripts\python.exe -m corelx --list
.\.venv\Scripts\python.exe -m corelx publish_series --schema
```

## Work with a saved CDR

Start the local MCP server with `--allow-test-write` and `--cdr-file C:/path/to/design.cdr` to approve one trusted file. The agent can call `open_template_copy` with `asset: "local-cdr"`. For multiple approved files, use `CORELX_ASSET_MANIFEST`. A supported modern CDR can be closed when the copy is created. For a trusted RIFF drawing, opt in with `--allow-legacy-cdr`. Temporary font substitutions require `--allow-font-substitution`. CorelX embeds ICC profiles and checks RGB and CMYK after reopening the saved copy.

- `sort_named_groups` sorts the named top-level groups on a layer into rows, keeping their members and sizes. It uses object names and supports Cyrillic, including Ё after Е.
- `impose_grid` places source pages at 100% in a new editable document. Supply sheet dimensions, margins, gaps and ordered slots. Slots can be empty, repeated or rotated. Optional `bleed_mm` reserves symmetric allowance (does not generate missing artwork) and `allow_powerclips:true` permits supported locked-content PowerClips. Export the returned document with `save_as` and `publish_pdf`.

See the [request examples and scope](https://github.com/TheJarv1s/CorelX/blob/main/API-V26.md#готовые-cdr-сортировка-и-спуск-по-сетке).

## Operating boundaries

- CorelX starts read-only. Write operations require a document created by the current service and its current revision. Keep a multi-step edit in one MCP connection, CLI batch or HTTP service. The service may switch between its own guarded documents; it refuses to take over an unrelated active document.
- Output files receive unique run directories. Existing files are protected against replacement. `--discard-tests` lets the service close its own verified scratch documents at shutdown.
- For long operations such as saving, imposition and PDF publication, the server cancels requests still queued at the deadline. Once COM starts, the server waits for the actual result. Configure the MCP client's timeout separately.
- One process owns the COM connection per Windows session. Multiple local clients can share the HTTP service on `127.0.0.1` with a bearer token.
- CorelX 1.1.0 is a stable local release tested on CorelDRAW 26.2.0.170 x64. PDF proof settings and example dimensions are test inputs. Production profiles, bleed, DPI and acceptance criteria come from the print provider.

## Where to go next

[AXI CLI guide](https://github.com/TheJarv1s/CorelX/blob/main/docs/axi-cli.md) · [Changelog](https://github.com/TheJarv1s/CorelX/blob/main/CHANGELOG.md) · [Prepress tools](https://github.com/TheJarv1s/CorelX/blob/main/docs/roadmap-19.md) · [API v26 coverage and limits (RU)](https://github.com/TheJarv1s/CorelX/blob/main/API-V26.md) · [HTTP jobs and retries (RU)](https://github.com/TheJarv1s/CorelX/blob/main/HTTP.md) · [Runnable examples: CLI and MCP](https://github.com/TheJarv1s/CorelX/blob/main/examples/README.md) · [Tests and verification](https://github.com/TheJarv1s/CorelX/blob/main/docs/verification.md)

<!-- mcp-name: io.github.TheJarv1s/corelx -->
