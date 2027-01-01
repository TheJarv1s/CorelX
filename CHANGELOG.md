# Changelog

## [1.1.0] - 2027-01-01

- Add 19 native CorelDRAW v26 operations across AXI CLI, MCP, JSON CLI and loopback REST, bringing the catalog to **141 operations (21 read / 120 write)**:
  - Read-only (3): `convert_colors`, `list_arrowheads`, and full-tree semantic `diff_page` (session-scoped).
  - Object, layer, page, guide, selection, and viewport editing (10): `delete_shape`, `delete_layer`, `delete_page`, `delete_guides` (horizontal/vertical/slanted/all), `set_locked`, `select_shapes`, `zoom_view`, `replace_text` (via `IVGText.Replace` preserving inline formatting), `copy_to_page`, and `place_text_inside`.
  - Cloning, properties, arrowheads, and live effects (6): `clone_shape`, `copy_properties`, `set_outline_arrow` (applying presets and clearing cleanly via `ArrowHeads.Item(0)`), `extrude_shape`, `distort_shape` (`push_pull`/`twister`/`zipper`), and `clear_effect` (clear or separate via `IVGEffect`).
- Extend `Service.check_template` to accept saved CDR templates containing live extrude groups (`kind=11`).
- Fix queued timeout handling in `Worker.call` so cancelling a queued request before execution no longer stops the live STA worker.
- Speed up Windows font discovery via GDI `EnumFontFamiliesExW` (~10 ms vs slow COM `App.FontList`) with automatic lazy COM fallback for font availability checks (`CORELX_FONT_SOURCE=com` escape hatch preserved).
- Add transient COM busy retry (`RPC_E_CALL_REJECTED`, `RPC_E_SERVERCALL_RETRYLATER`) strictly on read-only `guard()` and `baseline()` checks (never on mutations).
- Add offline unit and 4-transport parity tests (`tests/test_v11_object_ops.py`), runnable example `examples/object_ops.json`, and live CorelDRAW 26.2.0.170 verification (`scripts/check_v11_object_ops.py`).
- Acknowledgements: inspired in part by community ideas from [`linjian0507/CorelX-Pro`](https://github.com/linjian0507/CorelX-Pro), adapted and verified for CorelDRAW 2025 v26.2 COM and CorelX's non-destructive safety model.

## [1.0.2] - 2026-12-29

- Convert all relative links and the cover image in `README.md` to absolute GitHub URLs so PyPI renders the cover image, Russian documentation link (`README.ru.md`), badges, and documentation links without 404s.
- Add an offline regression test ensuring `README.md` contains no relative links or image paths.

## [1.0.1] - 2026-12-29

- Add PyPI package metadata (`authors`, `classifiers`, `keywords`, `[project.urls]`) and additive STDIO MCP console scripts (`corelx`, `corelx-mcp`) alongside `corelx-axi` with zero breaking changes to the 122-operation catalog or AXI CLI contracts.
- Add official MCP Registry manifest (`server.json` for `io.github.TheJarv1s/corelx`), PyPI ownership verification marker in `README.md`, and offline unit tests validating release metadata.
- Add GitHub Actions OIDC release workflow (`.github/workflows/publish.yml`) for verification, wheel/sdist build, PyPI Trusted Publishing, and MCP Registry publishing on `v*` tags.
- Update `README.md` and `README.ru.md` with Windows + CorelDRAW 2025 (v26.2) requirements and PyPI / `uvx` installation and launch instructions.

## [1.0.0] - 2026-12-29

- Add 8 color, bitmap, and live-effect operations across AXI CLI, MCP, JSON CLI and loopback REST, bringing the catalog to 122 operations (18 read / 104 write): `set_spot_color`, `set_fountain_transparency`, `adjust_color_tone`, `resample_bitmap`, `convert_bitmap_mode`, `trace_bitmap_copy`, `create_contour_effect`, and `set_lens_effect`.
- Extend `Service.check_template` to accept saved CDR templates containing live contour groups (`kind=13`) and drop shadow groups (`kind=16`).
- Document and handle verified CorelDRAW v26.2 COM behavior: `set_spot_color` `by_name` mode expects a CorelDRAW palette GUID (`PaletteIdentifier`, e.g. `fc6ccd74-10a8-4152-8901-a51facb47785` for PANTONE Coated) rather than a display name, and registration colors guard optional COM properties and assign outline width and color separately; `set_fountain_transparency` applies `MergeMode` and `AppliedTo` strictly after `ApplyFountainTransparency`; `adjust_color_tone` calls `ApplyEffectBCI` positionally to avoid the v26.2 type-library `Brighness` parameter typo; `resample_bitmap` restores physical page bounds in place when only pixel dimensions are supplied; and `create_contour_effect` in `to_center` mode lets CorelDRAW compute `Steps` automatically from geometry and `offset_mm`, ignoring the passed `steps` value.
- Add offline contract tests, a runnable `examples/color_effects.json` batch example, and live CorelDRAW 26.2.0.170 verification.

## [0.9.0] - 2026-12-29

- Add 8 text and typography operations across AXI CLI, MCP, JSON CLI and loopback REST, bringing the catalog to 114 operations (18 read / 96 write): `fit_text_to_path`, `convert_text_kind`, `format_text_range`, `set_paragraph_spacing`, `set_text_frame_alignment`, `set_opentype_features`, `set_bullets`, and `set_drop_cap`.
- Fix `installed_fonts()` to merge installed Windows `SYMBOL_CHARSET` font families via `EnumFontFamiliesExW` (guarded to Windows) so symbol fonts omitted by CorelDRAW v26.2 `App.FontList` are recognized by `list_fonts` and text operations.
- Document verified CorelDRAW v26.2 COM behavior: `set_opentype_features` validates tags globally via `App.GetSupportedOpenTypeFeatures()` without per-font GSUB verification; `set_bullets` defaults to the target text's current font when `font` is omitted and assigns `BulletHangingIndent` explicitly after `ApplyBulletEffect`.
- Add offline contract tests, a runnable `examples/typography.json` batch example, and live CorelDRAW 26.2.0.170 verification.

## [0.8.0] - 2026-12-29

- Add 8 geometry, dimensioning, connector, and layout operations across AXI CLI, MCP, JSON CLI and loopback REST, bringing the catalog to 106 operations (18 read / 88 write): `create_polygon`, `create_spiral`, `create_grid_boxes`, `create_dimension`, `create_connector`, `repeat_shapes`, `set_rotation_center`, and `create_angled_guide`.
- Document a verified CorelDRAW v26.2 COM limitation for `create_dimension`: formatting parameters (`prefix`, `suffix`, `precision`, `show_units`, `boxed_text`) are ignored by CorelDRAW v26.2 COM, which uses the document default dimension settings.
- Improve the `COM_UNAVAILABLE` error hint in `corelx-axi` to explicitly suggest `--activate` (e.g. `corelx-axi health --activate`) while preserving attach-only default behavior.
- Add offline contract tests, a runnable `examples/layout_tools.json` batch example, and live CorelDRAW 26.2.0.170 verification.

## [0.7.0] - 2026-12-28

- Add 8 curve and laser-cutting operations across AXI CLI, MCP, JSON CLI and loopback REST, bringing the catalog to 98 operations (18 read / 80 write): `reverse_curve`, `join_subpaths`, `reduce_nodes_copy`, `remove_overlaps_copy`, `insert_curve_node`, `set_bezier_handles`, `round_curve_corners`, and `create_boundary_copy`.
- Keep destructive curve cleanup non-destructive by default: `reduce_nodes_copy` measures geometric deviation and fails closed when `max_deviation_mm` is exceeded, `remove_overlaps_copy` returns an independent overlap-free copy via `Curve.RemoveOverlaps`, and `create_boundary_copy` always keeps source shapes intact (`DeleteSource = False`).
- Support one-based subpath/segment node insertion (`absolute`, `relative`, `param`), cubic Bézier handle and endpoint node-type editing, subpath reversal/joining within `tolerance_mm`, and whole-curve or per-node `fillet`/`scallop`/`chamfer` rounding (processed in descending node-index order).
- Add offline contract tests, a runnable `examples/curves.json` batch example, and live CorelDRAW 26.2.0.170 verification.

## [0.6.0] - 2026-12-25

- Add standalone `corelx-axi` CLI and installable Python package with official TOON encoding, compact catalog, schema lookup and live home context.
- Validate and preview batch plans before execution, then require explicit confirmation and a workspace-local idempotency receipt. Preserve existing source-copy and COM guard behavior.
- Add optional local context integrations and generated skill, offline contract tests and a reproducible live CDR/PNG/PDF verification script. Existing transports stay compatible.

## [0.5.0] - 2026-12-25

- Add 8 read-only diagnostics and 8 editable CDR workflows, bringing the catalog to 90 operations across MCP, CLI and loopback REST.
- Extend grid imposition with opt-in symmetric bleed and supported locked-content PowerClips; extend preflight with per-object trim/bleed diagnostics.
- Preserve artwork stacking across layers, accept native default page-name renumbering, calculate local extents independently of active page, and safely reuse owned document handles after imposition.
- Retain guarded mutations, source-copy protection, and conservative refusals for unsupported content. See [prepress tools](docs/roadmap-19.md) and [verification](docs/verification.md#corelx-050-verification).

## [0.4.0] - 2026-12-25

- Approved existing CDR copies, named group sorting and editable grid imposition.
- Verified save/reopen optimization and production-scope limitations. See [release record](docs/verification.md#verified-save-performance-040).

## [0.3.0] - 2026-12-22

- Atomic vector batches and verified MCP, CLI and loopback REST workflows.

[Previous releases](https://github.com/TheJarv1s/CorelX/releases)
