# CorelX v0.3.0 — faster atomic vector batches

A new batch engine for the official CorelDRAW v26 COM integration. Instead of making thousands of COM creation calls, CorelX imports internally generated, bounded vector geometry into a single Undo group.

## Highlights

- A 1,695-contour batch on a 440 × 440 mm scratch document completed in **2.698 seconds** via MCP, with zero errors and one revision. The previous v0.2.1 test took about 110 seconds to create the same number of contours and the MCP client timed out after 60 seconds. Timing is specific to the tested Windows machine and synthetic six-node paths.
- CLI batch (including process startup): **6.084 s**; loopback REST: **3.536 s**. Replaying a REST write with the same idempotency key and instance returns the original job, not another batch.
- One Undo removes the complete batch and preserves the existing control shape. CDR export and reopening were verified.
- The published legacy `kind` input and explicitly requested styles/names/corner radius/layer/group label remain supported alongside the new `type` format. Batch failures are atomic where verified; an unknown outcome locks the scratch document instead of reporting partial success.
- Inline RGB/CMYK fill and outline for rectangles, ellipses and paths; operator-allowlisted local JSON assets; up to 5,000 top-level shapes and 10 MiB batch payloads. Normal REST requests retain their 64 KiB limit.
- Robust top-level StaticID lookup beyond 100 shapes, bounded exact native-content verification retries, safe shutdown, queue-drain fixes and sanitized error logging.

## Validation

- CorelDRAW **26.2.0.170**, Windows, Python 3.12.
- **58 offline tests passed** on the merged release candidate. The lockfile check passed; the previous v0.2.1 CI failure was caused by a mismatched project version in uv.lock, now synchronized.
- All 72 MCP operations passed live, including expected refusals. Real batch, CLI and loopback REST checks passed; CDR reopen, one Undo, idempotency and document preservation confirmed.

## Compatibility and scope

As before, CorelX requires an installed, licensed CorelDRAW instance and explicitly owned scratch documents for writes. HTTP remains loopback-only. The project keeps strict validation of externally supplied SVG: this release's internally generated SVG engine does not broaden arbitrary SVG import. Explicitly specify fill and outline when migrating an old batch because unstated style follows the new batch defaults.

See [batch verification and reproducible commands](verification.md#batch-performance). No customer files or generated test-output directory are distributed with this release.
