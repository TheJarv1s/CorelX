# CorelX 0.5.0: prepress tools

CorelX 0.5.0 adds 16 operations to the 74-operation v0.4.0 baseline and extends two existing operations (three improvements: bleed, PowerClip, detailed preflight).

## Safety and coordinates

All new operations require a process-owned document handle and its exact revision. For existing designs, start the service with `--allow-test-write --cdr-file C:/path/to/design.cdr`, then use `open_template_copy({"asset":"local-cdr"})`. Never operate on the original. Queries preserve the revision; edits increment it. When another document owned by the same service is active, the target may be activated after guard verification. An unrelated active document still causes refusal. Coordinates are page-relative millimetres, positive Y down unless the schema states otherwise. A failure during a native mutation group is reported as `MUTATION_UNCERTAIN`; that handle is blocked. Inspect the working copy before a fresh session. Do not retry an uncertain edit. Only use supported local CorelDRAW v26.

## Eight diagnostic tools (read-only)

| Operation | Purpose and main extra arguments |
|---|---|
| inspect_page_extents | Geometry of local non-special layers; per-side trim/bleed exceedance. Default includes visible objects on visible printable layers only; include_nonprintable also includes hidden/non-printable local artwork. Master artwork is excluded; does not activate pages. |
| inspect_layers | Local, master and special layers; print/visible/editable flags and counts. Optional include_master. |
| inspect_text_flow | Linked frames, previous/next IDs, character counts and terminal overflow. Optional overflow_only. |
| inspect_powerclips | Container hierarchy, lock state, child IDs and bounds. First 100 immediate child rows; aggregate content extent. |
| inspect_color_usage | Native vector/text/symbol colors per object, RGB/CMYK components, spot names/tints when available. Not separation totals; bitmap pixels excluded. |
| inspect_bitmap_links | Embedded/external metadata and native effective DPI; minimum_dpi (default 300); never opens links. Existing template policy rejects external bitmaps. |
| inspect_curve_metrics | Length, native closed-path area and winding; optional shape_id, subpaths_offset and subpaths_limit; no area/winding on open paths. |
| find_shapes_by_rules | AND filters: kinds, layer_name, visible, locked, min/max_width_mm and min/max_height_mm, recursive. |

Common query parameters: doc_id, revision, optional page (omit for all pages), offset and limit (up to 100). Read-only methods cannot open arbitrary local documents. Source paths and original CDR remain outside model access unless explicitly allowlisted. Reported geometry is not a raster/ink estimate or a print approval.

## Eight additional edits

| Operation | Required arguments besides doc_id/revision | Scope |
|---|---|---|
| extract_powerclip_copy | shape_id; optional offset_x_mm/offset_y_mm | New independent top-level artwork from a duplicated container. Ordinary groups supported, nested PowerClip/attached effects rejected. Original remains. |
| reposition_powerclip_content | shape_id, offset_x_mm, offset_y_mm | Moves direct contents and verifies descendant geometry; unlocked source container, no nested PowerClip or attached effects. Frame unchanged. |
| fit_text_to_frame | shape_id, min_size_pt | Plain, unlinked paragraph; preserve story/frame, never exceed original size or go below floor. |
| link_text_frames | shape_id, target_id, mode link/unlink | Last source and empty standalone target on the same local layer; unlink limited to two-frame stories, only after an exact native clone proof; one omitted split character can be restored if its basic formatting matches. Complex typography not certified. |
| resize_page | page, width_mm, height_mm | Single page; reject artwork outside resulting trim; preserve size and structure of objects. |
| move_page | page, target_page | Reorder single pages; preserve dimensions and artwork, permit native auto-renumbering of index-suffixed default names. |
| set_layer_state | layer_name and one or more visible/printable/editable | Local layer; active layer cannot hide or lock. |
| reorder_layer | layer_name, reference_layer, position above/below | Same-page local layer order; verify flags and IDs. |

Use `python -m corelx <operation> --schema` for current exact input, output through the regular MCP, CLI batch or loopback REST path. Edits are grouped for a native Undo; an unexpected partial edit is not automatically undone.

## Existing operations: new opt-in options

- `impose_grid`: `bleed_mm` 0–25 reserves allowance symmetrically around each trim; no missing bleed artwork is generated. Full allowance must fit at 100%, margins/gaps remain clear. `allow_powerclips:true` permits supported locked-content PowerClip frames (rect/ellipse/curve); unsupported/unlocked content, attached effects, linked text, master art remain rejected. The result is a separate editable CDR and does not change the source. Top-level stacking is preserved and checked; source and sheet handles remain usable within the same guarded service.
- `preflight_document`: `detailed:true`, optional `bleed_mm` (0–25, default native page bleed) and `detail_limit` (1–1000) add layer lists and per-page counts, per-object trim/bleed geometry, and a flag for excluded master artwork. Hidden objects and hidden/non-printable/special layers are not counted as printable bounds. Reports truncate detailed rows but retain total counts. Not all printed effects/outline ink extents are represented; no change to default PDF publication gates.

## Verification commands (Windows, repository root)

Run one live job at a time; no physical printing, no unrelated document changes.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_*.py'
.\.venv\Scripts\python.exe -B scripts\check_release_050_fixes.py
.\.venv\Scripts\python.exe -B scripts\check_roadmap_diagnostics.py
.\.venv\Scripts\python.exe -B scripts\check_roadmap_cdr_edits.py
.\.venv\Scripts\python.exe -B scripts\check_roadmap_imposition.py
.\.venv\Scripts\python.exe -B scripts\check_roadmap_preflight.py
.\.venv\Scripts\python.exe -B scripts\check_roadmap_transports.py
.\.venv\Scripts\python.exe -B scripts\mcp_check.py
```

The previous matrix explicitly covers 74 released operations; the separate roadmap proofs cover the new tools and extensions. The real-CDR diagnostic scenario additionally requires the previously approved local fixtures, which are not distributed. Keep test artifacts and unpublished customer drawings local.
