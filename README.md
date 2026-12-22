# CorelX

[![Offline tests on main](https://github.com/TheJarv1s/CorelX/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/TheJarv1s/CorelX/actions/workflows/tests.yml?query=branch%3Amain)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)](pyproject.toml)
[![MIT License](https://img.shields.io/badge/License-MIT-218739)](LICENSE)
[![Tested with CorelDRAW 26.2.0.170](https://img.shields.io/badge/CorelDRAW-26.2.0.170-218739)](docs/verification.md)

**English** · [Русский](README.ru.md)

![CorelX — agent-controlled vector design. The CX monogram beside a fox illustration with Bézier handles.](docs/corelx-agent-cover.jpg)

Give an agent a brief, then open the editable result in CorelDRAW. CorelX exposes 72 operations through MCP, a batch CLI and a loopback HTTP API. It runs in the same Windows session as CorelDRAW and uses the official v26 COM API.

See [batch verification](docs/verification.md#batch-performance) for the 1,695-shape MCP, CLI and loopback REST checks.

### One brief, four files

The **PRISM** integration test produced a 150 × 90 mm proof through 20 successful MCP calls.

| The brief asked for | What survived export |
| --- | --- |
| Six words in a single two-column frame | Two 59 mm columns with an 8 mm gutter. Word positions were checked in PDF and SVG. |
| A soft shadow and a trapezoid | The CDR retained the editable shadow and envelope. Changing each effect in a copy changed the rendered result. |
| An editable master and three proofs | CDR, PDF, SVG and PNG. Rendering the saved CDR reproduced every RGB pixel of the 850 × 510 PNG. |

See the [verification record](docs/verification.md#what-was-measured-in-prism).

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

Copy the settings from the [MCP stdio JSON](examples/clients/mcp.json) or adapt the [client configuration examples](examples/clients) into your client's local configuration. Replace **C:/path/to/CorelX** with the absolute path to this checkout. The default configuration permits reads. To create a proof, append `--allow-test-write` to the server's arguments, restart the connection and try this brief:

> Make a 120 × 80 mm ticket in a new document. Put ORBIT DAY above a blue rectangle, keep the title editable, and give me the CDR, a 144 DPI PNG and a single-page proof PDF.

```mermaid
flowchart LR
    A["Agent · MCP stdio"] --> S["CorelX service"]
    B["PowerShell · CLI"] --> S
    C["Local client · HTTP"] --> S
    S --> W["One Windows STA worker"]
    W --> D["CorelDRAW · v26 COM"]
```

## What you can automate

| Area | Operations |
| --- | --- |
| Layout | Pages, layers, guides, groups, alignment, transforms and object order |
| Type | Linked frames, frame columns, word formatting, font settings and overflow checks |
| Illustration | Bézier paths, node editing, Boolean geometry, symbols, blends and editable envelopes |
| Appearance | Fills, gradients, outlines, transparency, shadows and overprint controls |
| Production | Allowlisted assets and template copies, preflight, CDR/PNG/SVG/PDF output and PDF series |

Use `--list` to discover the catalog and `--schema` to inspect one operation without starting CorelDRAW.

```powershell
.\.venv\Scripts\python.exe -m corelx --list
.\.venv\Scripts\python.exe -m corelx publish_series --schema
```

## Operating boundaries

- CorelX starts read-only. Write operations require a document created by the current service and its current revision. Keep a multi-step edit in one MCP connection, CLI batch or HTTP service.
- Output files receive unique run directories. Existing files are protected against replacement. `--discard-tests` lets the service close its own verified scratch documents at shutdown.
- One process owns the COM connection per Windows session. Multiple local clients can share the HTTP service on `127.0.0.1` with a bearer token.
- The adapter is a prototype tested on CorelDRAW 26.2.0.170 x64. PDF proof settings and example dimensions are test inputs. Production profiles, bleed, DPI and acceptance criteria come from the print provider.

## Where to go next

[API v26 coverage and limits (RU)](API-V26.md) · [HTTP jobs and retries (RU)](HTTP.md) · [Synthetic batch examples](examples) · [Tests and verification](docs/verification.md)
