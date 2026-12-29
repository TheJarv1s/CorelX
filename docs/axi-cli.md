# CorelX AXI CLI

CorelX provides an independent shell interface for CorelDRAW, following the [AXI design principles](https://axi.md/). It does not need an MCP connection or a REST server. It uses the same CorelX service, validation and CorelDRAW COM adapter as the existing transports.

**Live requirements:** Windows, Python 3.12 and CorelDRAW 2025 (v26; tested on 26.2.0.170 x64). The program runs in the same interactive Windows session as CorelDRAW. Discovery and plan previews do not require CorelDRAW.

## Install

From the checkout:

```powershell
uv sync --locked --python 3.12
uv run --no-sync corelx-axi --version
uv run --no-sync corelx-axi
```

For a standalone executable on PATH, install from the published release:

```powershell
uv tool install --python 3.12 git+https://github.com/TheJarv1s/CorelX@v0.6.0
corelx-axi --version
corelx-axi
```

Alternatively use the release wheel with `uv tool install --python 3.12 <path-to-wheel>`. Replace placeholders with actual paths. Start CorelDRAW yourself before live commands or pass `--activate` explicitly. The default CLI never launches CorelDRAW on its own.

## Discover and operate

```powershell
corelx-axi operations --query powerclip
corelx-axi operations --access read --fields name,access
corelx-axi schema impose_grid --full --format json
corelx-axi documents
corelx-axi inspect 1 --page 1
corelx-axi shapes 1 --page 1 --limit 20
corelx-axi fonts --query Arial
corelx-axi batch --input examples/geometry.json
corelx-axi batch --input examples/geometry.json --confirm --request-id geometry-001
```

The first batch command only validates and previews. The second executes it explicitly, creates its own scratch document, saves new CDR/PNG/PDF artifacts under `.corelx-axi/output/run-*`, and returns their paths and verification data. Existing artwork is never a mutation target. All 90 operations can be used through the validated batch contract; the 6 unowned reads have direct commands. The other diagnostics require an owned copy within the same batch.

For a trusted local CDR, use `--cdr-file C:/path/to/design.cdr` and begin a batch with {"operation":"open_template_copy","args":{"asset":"local-cdr"}}. The input file is only approved as a copy source. It is not overwritten. Use `doc_id: "@last"` instead of supplying an expired handle; the batch supplies the current revision. See [the full operation contracts](../API-V26.md).

Use a unique request ID for each approved batch. Repeating the exact confirmed request, with the same ID in the same workspace, returns the historical receipt without touching CorelDRAW. A conflicting ID is rejected and an interrupted, unconfirmed outcome is never rerun automatically. Inspect actual files and documents before choosing another request ID. This is at-most-once execution, not transactional rollback of multi-step artwork changes. The receipt is local data; do not commit or delete it while reconciling an uncertain outcome. Successful CDR output is verified by reopening, and published files are never replaced.

## Output

TOON 4.4 via the official Python `toon-format` package is the default output. JSON is available with `--format json`. Large text and arrays have size indicators and `--full` retrieves the complete response, including from the same historical receipt. Lists expose total and visible counts with pagination. A missing result is explicit. Structured errors go to stdout; logging goes to stderr. Exit 0 is successful (including previews and receipt replay), 1 is an execution error, 2 is invalid usage. Commands never ask for interactive input; the desktop application may need manual setup before use.

Every subcommand supports `--help`. `--version`, `-v` and `-V` print the version without initializing CorelDRAW.

## Optional agent integration

Use `corelx-axi setup --help` to see the supported project-local integrations. Run `corelx-axi setup --target <target>` first for a preview, then add `--confirm` only if you want to install that file. Hooks use a compact read-only workspace context, never activate CorelDRAW or import transcripts, and do not install anything during normal CLI calls. Review/trust them in your agent as required. Setup preserves unrelated existing hook entries and is idempotent. Local configuration may contain a fallback executable path; do not publish personal settings.

Alternatively, install the on-demand skill with `corelx-axi setup --target skill --confirm` once the CLI is installed, or via [Skills.sh](https://skills.sh/) with `npx skills add TheJarv1s/CorelX`. It can also be found in [.agents/skills/corelx-axi/SKILL.md](../.agents/skills/corelx-axi/SKILL.md). The skill and home guidance share one source; CI checks the committed skill for drift. You only need one discovery mechanism.

## AXI design checklist

| Principle | Implementation |
|---|---|
| 1. Compact encoding | Official TOON codec; JSON available explicitly. |
| 2. Minimal defaults | Three catalog fields; query, access filter, per-list field selection. |
| 3. Limit verbose fields | 1,000-character previews and large-list markers; complete output via --full. |
| 4. Aggregates | Total/visible counts, workspace run count, operation/read/write counts, batch progress. |
| 5. Empty results | Explicit zero-state messages and empty collections. |
| 6. Failure and mutation safety | Strict flag validation, structured stdout, exit 0/1/2, confirmed batches, durable receipts, protected source copies. |
| 7. Ambient context | Explicit project setup with compact session hook and alternate generated skill. |
| 8. Content-first start | No-argument connection, version and workspace state; no automatic app launch. |
| 9. Next-step hints | Filter-preserving pagination, schema and read/workflow guidance. |
| 10. Help | Focused command help and fast version flags. |

These are implementation observations, not an external certification or catalog admission. Session integration files and hook output are tested locally; activation inside every supported agent host has not been independently certified. The hook does not capture session transcripts. Live tests cover CorelDRAW 2025 only.

## Reproduce

```powershell
uv run --no-sync python -B -m unittest discover -s tests -q
uv run --no-sync python scripts/generate_axi_skill.py --check
uv run --no-sync python scripts/check_axi_live.py
uv build
```

The live script creates a fresh synthetic 120 × 80 mm drawing, verifies save and replay, reopens the CDR into another owned copy, compares rendered PNG pixels, checks PDF media size and checks the final document count. Output directories and the SQLite receipt database stay local. Run it in the interactive desktop session with the supported CorelDRAW version.
