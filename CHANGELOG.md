# Changelog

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
