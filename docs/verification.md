# Verification

[CorelX](../README.md) · [Руководство](../README.ru.md)

| Check | Recorded result | Environment |
| --- | --- | --- |
| Offline unit suite, v0.5.0 | 119 tests passed | Python 3.12.13, no CorelDRAW connection required |
| MCP operation coverage, v0.5.0 | 74 prior + 16 new, exact union of all 90 tools | Windows, CorelDRAW 26.2.0.170 |
| Offline unit suite, v0.4.0 | 83 tests passed | Python 3.12.13, no CorelDRAW connection required |
| MCP operation matrix, v0.4.0 | All 74 tools returned a successful result and passed expected refusal checks | Windows, CorelDRAW 26.2.0.170 |
| Offline unit suite, v0.3.0 | 58 tests passed | Python 3.12, no CorelDRAW connection required |
| MCP operation matrix, v0.3.0 | All 72 operations exercised through stdio, including expected refusals | Windows, CorelDRAW 26.2.0.170 |
| PRISM design brief | 20 successful calls in 87 seconds, 63 tools available during the run | Earlier Windows desktop validation, CorelDRAW 26.2.0.170, Python 3.12.13 |

## CorelX 0.5.0 verification

Tested December 25, 2026 on Windows with CorelDRAW 2025 x64 26.2.0.170, using MCP stdio, native COM readback, CLI and loopback REST. The 19-item extension includes 16 operations plus three opt-in improvements. A separate review found four defects; all four fixes were exercised again on real CorelDRAW, including regenerated synthetic fixtures.

| Scenario | Readback and result |
| --- | --- |
| Artwork stacking in grid imposition | Same-layer and cross-layer overlapping markers retained correct order at 0°, 90°, 180°, 270°. PNG samples were RGB (230,20,20) and (20,50,230), with a white gap. Reopened CDR verified marker Z-order ahead of its background. |
| Default page names | Page 1 renumbered to Page 2 on move and back to Page 1 on reverse move. Explicitly named page preserved its name and the CDR reopened. |
| Local page extent | Visible artwork exceeded the right trim by 5 mm; opt-in hidden/nonprintable artwork gave 50 mm. The empty local page with master artwork had null bounds, independent of active page. |
| Owned document handles | Reused source handle after imposition, created a second sheet, returned to the first sheet. Source tree and SHA-256 remained unchanged. Unrelated active documents still refuse in the guarded unit test. |
| New diagnostic and edit operations | 8/8 diagnostics, 8/8 edits; verified source SHA-256, independent CDR reopen, geometry, story and layer order. |
| Bleed and PowerClip; detailed preflight | 108 × 60 mm sheet, 2 mm bleed and 90° rotation; independent PNG clipping measurement and PDF dimensions. Preflight distinguished two trim crossings and one beyond 2 mm bleed; hidden artwork excluded. |
| CLI and REST | 90-operation catalogs, 18 schemas, six CLI steps and eight HTTP jobs, including stale revision and saved CDR readback. |
| Regression and two existing drawings | Full 74-operation prior matrix with updated owned-document switching assertion; 18/18 diagnostic/preflight requests across two approved real CDRs, unchanged source SHA-256 and copy trees. Final CorelDRAW document count 0. |

All 119 offline tests passed. The full catalog is covered by the union of the 74-operation regression and the 16 newly exercised operations; the separate four-defect proof includes five assertions against fresh synthetic CDRs. A first post-review matrix hit an obsolete assertion expecting the source handle to fail after imposition. The regression now checks source tree preservation and successful switching to both owned documents; the complete matrix passed on rerun.

Reproduce from the repository root with no user CDRs open; run sequentially:

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
.\.venv\Scripts\python.exe -B -u scripts/check_release_050_fixes.py
.\.venv\Scripts\python.exe -B -u scripts/check_roadmap_diagnostics.py
.\.venv\Scripts\python.exe -B -u scripts/check_roadmap_cdr_edits.py
.\.venv\Scripts\python.exe -B -u scripts/check_roadmap_imposition.py
.\.venv\Scripts\python.exe -B -u scripts/check_roadmap_preflight.py
.\.venv\Scripts\python.exe -B -u scripts/check_roadmap_transports.py
.\.venv\Scripts\python.exe -B -u scripts/mcp_check.py
```

The targeted regression script builds its own CDRs and compares source hashes before/after. Detailed logs, approved real source drawings and output files remain local. Spot/tint and external bitmap metadata are covered by isolated offline fixtures; externally linked CDRs are not admitted under the current template policy. Text unlink is limited to two-frame stories, and untested complex formatting is not certified. Bleed allowances do not generate missing artwork, and print-provider requirements, folding and physical print quality remain out of scope. Tool coverage is not a general measure of autonomous tool-selection accuracy.

## CorelX 0.4.0 prepress and CDR checks

Verified through the MCP Python SDK over stdio on Windows with CorelDRAW 2025 x64, build 26.2.0.170.

| Scenario | Recorded result |
| --- | --- |
| Open an approved closed CDR | The `--cdr-file` grant appeared as `local-cdr`. The tool created an independent copy. Source SHA-256 remained identical after sorting and imposition. |
| Sort named curves | Four Cyrillic groups sorted as Аист, Бор, Ель, Ёж. Group IDs, child curves and dimensions were preserved. One control object kept its original position. |
| Sort 1,000 named groups | A 440 × 440 mm CDR with 2,000 vector curves opened in 39.978 s. One MCP sort took 30.127 s, returned 1,000 IDs in the expected order, and saved a CDR that reopened with 1,000 top-level groups. Source SHA-256 and the open document list matched the initial values. |
| Impose pages | Five source pages landed on two editable 108 × 108 mm sheets. The check covered one empty slot, explicit order, and rotations of 90°, 180° and 270°. The CDR reopened. Both PDF pages matched the expected dimensions and source labels. |
| Refusals | The tool rejected a path instead of an asset ID, overflowing groups, a page that did not fit at 100%, and a missing source page. |

```powershell
.\.venv\Scripts\python.exe -u scripts/release_checks.py
.\.venv\Scripts\python.exe -u scripts/check_sort_named_groups.py
```

The grid result is a layout proof. The sample did not validate a physical print run, folding or production bleed. The sorting benchmark used group names and two synthetic curves per group.

### Local follow-up on eight existing drawings

The Windows MCP stdio run used CorelDRAW 2025 x64 26.2.0.170 and the same eight source files as the initial review. CorelX saved and reopened all eight working copies. Five grid sheets passed CDR and PDF verification. The source SHA-256 values matched before and after the run.

- A three-page drawing kept its U.S. Web Coated (SWOP) v2 CMYK and sRGB IEC61966-2.1 RGB profiles. The separate PDF/X-4 proof contained the expected CMYK profile in its OutputIntent.
- A 1224 × 924 mm sheet with 36 groups and 736 curves saved and reopened in 3.819 s. The previous request timed out at 60.010 s. PDF publication took 35.194 s.
- Two legacy RIFF files required explicit authorization. A card with missing fonts required temporary substitution. Two layouts contained PowerClip artwork and one extended outside the trim area. Grid imposition rejected these three layouts and preserved the working copies.
- On the Raspberry Pi sheet, `document_tree` reported 442 objects, while CorelDRAW's recursive search returned 70. The grid retained all 422 curves, 16 rectangles and four inert records.
- With a 0.1 s test deadline, an active save returned its verified result after 3.009 s. Repeating the old revision returned `STALE`. Reusing the filename with the new revision returned `EXISTS`.
- A separate regression test on a new sheet created 1,695 curves in 3.166 s, saved and reopened the CDR, and removed the batch in one Undo while preserving the original rectangle. CorelX uses `Clone` for newly created sheets because `SaveAsCopy` can attach a temporary path to them.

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

## Verified save performance (0.4.0)

CorelDRAW 2025 x64 26.2.0.170, Windows, same existing Raspberry Pi drawing and five fresh sequential MCP stdio sessions for each stage. The imposed sheet contains 442 records (422 curves, 16 rectangles and four inert type-0 records), 811.4 × 214.5 mm. CorelDRAW recursive search returned only 70 records in this fixture; full-tree verification is retained.

| Run | Before save/reopen (s) | First optimization (s) | Final save/reopen (s) | Final full cycle (s) | Unexpected errors |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 62.184 | 21.160 | 6.634 | 117.666 | 0 |
| 2 | 60.080 | 17.915 | 6.451 | 114.341 | 0 |
| 3 | 58.800 | 18.640 | 6.789 | 118.313 | 0 |
| 4 | 59.473 | 18.634 | 6.642 | 118.417 | 0 |
| 5 | 61.502 | 17.633 | 6.595 | 118.747 | 0 |
| Median | 60.080 | 18.634 | 6.634 | 118.313 | 0 |

Median sheet save/reopen: **88.96% shorter (9.06x speedup)**. Median full cycle: **371.157 → 118.313 s (68.12% shorter)**. Before optimization, three saves exceeded 60 s; after the final optimization, zero did. The local MCP server waited for active COM operations to finish; client timeouts remain independently configurable.

Every final run retained the original SHA-256, full tree/shape counts and RGB/CMYK profiles; each copy and sheet passed CDR ZIP and reopen checks. Both decoded RGBA PNGs and the independently parsed PDF page dimensions and uncompressed content stream matched the reference. Deliberate `STALE` and `EXISTS` refusals remained correct.

Cached collection and shape interface DISPIDs are used for exact-property IDispatch traversal, including nested groups and PowerClips. The complete snapshot tuples matched on 1696 records (19.537 vs 6.360 s), Raspberry Pi 442 records (4.921 vs 1.594 s), and a nested 55-record drawing (0.867 vs 0.308 s). Order, bounds and depth/record limits are retained. The guarded baseline, reopened-copy check and final source check remain in place; no geometry validation was removed.

An isolated same-machine A/B/C with the incomplete FindShapes fallback measured 1695-contour creation 49.097 / 21.136 / 8.195 s and saving 199.293 / 61.124 / approximately 21.9 s (final estimate from log timestamps). Zero contour errors, one Undo, restored document list. These fallback measurements are not directly comparable to the v0.3.0 native-fingerprint benchmark above.

### Final regression and known limitations

- 83/83 offline unit tests and 74/74 live MCP tools exercised on the installed CorelDRAW, including write/revision checks, copy/open, layout, export and PDF preflight. Initial/final document count zero; synthetic source unchanged. A startup language dialog interrupted an earlier full matrix; after restart and confirmation of the existing language selection, both subsequent matrices passed. No persistent preference was changed.
- Eight existing CDR fixtures preserve all source SHA-256 values, native save/reopen, tree summaries and color profiles. Five generated impositions match reference output tree, both PDF dimensions/content stream and rendered PNG; three expected grid refusals preserve source trees (two PowerClip, one bounds). Both brochures preserve four text-overflow findings. No source artwork is distributed.
- A card fixture had three unavailable declared fonts; explicitly authorized temporary substitution resulted in 2516/484704 differing PNG pixels (0.52%) versus the early reference and matched the preceding substitution run. Its copy PDF is readable but not production-approved. This is a known font-fidelity limitation, not an assertion of identical output for missing fonts. Install the original fonts for production fidelity; otherwise inspect the substituted copy.
- Legacy RIFF files require explicit trust. Grid imposition refuses unsupported content rather than silently dropping it. For PowerClip or trim-boundary errors, inspect the working copy and prepare compatible pages before trying again. Physical printing, folding and production bleed were not tested. Results apply to the tested CorelDRAW build, machine and drawing set, not to all conceivable files.

Detailed per-run logs and source drawings are retained locally and excluded from the repository. The public reproduction commands above use synthetic examples.

## Runnable example verification (0.4.0 documentation)

The [example guide](../examples/README.md) was executed against the unchanged 0.4.0 adapter on CorelDRAW 26.2.0.170 x64. `bulk-contours.json` created three vector elements in one `create_shapes_batch` call with distinct IDs, zero errors and native CDR reopen. `prepress_demo.py sort` sorted four named groups in the expected Cyrillic order, saved/reopened CDR and exported PNG. `prepress_demo.py impose` placed three labeled pages in the requested positions of a 108 × 108 mm editable sheet, including a 90° rotation and an empty slot; source SHA-256 remained unchanged, CDR reopened and PDF dimensions and text matched. Separately, a loopback REST server granted the closed synthetic bulk CDR using `--cdr-file`, exposed 74 operations, opened `local-cdr`, saved/reopened a three-shape copy and preserved the original SHA-256. CorelDRAW health before and after the examples reported zero open documents. No production source artwork is included.

## CorelX 0.6.0 AXI CLI verification

The AXI entry point uses the unchanged 90-operation service. The reproducible [live AXI check](../scripts/check_axi_live.py) was run in CorelDRAW 26.2.0.170 x64 on Windows. The synthetic 120 × 80 mm document was created via an eight-operation confirmed batch. Four further operations reopened the saved CDR as an independent copy. The source SHA-256 remained unchanged; both 454 × 302 PNG renders matched at every RGB pixel. The PDF had one 120 × 80 mm page. Document count before and after was 0. Replaying the same request ID returned recorded results and did not add output files. A conflicting request ID was rejected.

On the same 90-operation catalog output, the UTF-8 compact JSON was 14,316 bytes and TOON was 11,168 bytes (22.0% smaller). The decoded data were equal; these are measured bytes, not a model token/cost benchmark. No claim is made about overall task accuracy or performance on other versions.

The complete test suite includes the previous 119 tests plus AXI contract checks for exact flags, version aliases, catalog and schema, structured faults, TOON roundtrip, dry-run, replay/conflict/concurrent reservation, truncation and local integration setup. The wheel is installed in a fresh virtual environment and checked outside the source checkout. Session hooks are tested as generated configuration and context output; individual agent-host execution and additional CorelDRAW versions are not certified.

See [AXI CLI usage, compatibility and known scope](axi-cli.md).
