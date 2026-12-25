"""Explicit workspace integration; no transcript collection or global configuration."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .model import Fault
from .storage import plain

DESCRIPTION = "Inspect CorelDRAW and create verified, editable design copies from the shell."
GUIDANCE = [
    "corelx-axi operations --query <keyword>",
    "corelx-axi schema <operation> --full --format json",
    "corelx-axi documents",
    "corelx-axi batch --input <plan.json>",
]
SKILL = """---
name: corelx-axi
description: Inspect and automate CorelDRAW documents, page layout, vector objects, text, prepress, and verified CDR exports through CorelX CLI.
---
# CorelX AXI

""" + DESCRIPTION + """

Run `corelx-axi` for current connection and workspace status.
Discover operations by keyword, then inspect their input schemas:

""" + "\n".join("- `" + item + "`" for item in GUIDANCE) + """

The batch plan is a JSON array of {operation,args} objects. Start with
create_document or open_template_copy, then pass doc_id "@last" for
later owned operations. Use shape_id "@last" only where the previous
operation produced a shape. IDs and revisions expire after the batch.

Preview validates the plan without launching CorelDRAW or changing artwork.
After the human authorizes the operation, run:

```powershell
corelx-axi batch --input plan.json --confirm --request-id <unique-id>
```

Use the same request ID and arguments to retrieve its recorded result.
Do not retry uncertain outcomes under a new ID before checking the
workspace. Outputs are new copies under .corelx-axi/output; the original
document is never a mutation target. For a trusted input CDR, explicitly
grant it using --cdr-file and open_template_copy with asset "local-cdr".
Windows and CorelDRAW 2025 are required for live work. Use --full for
untruncated data; use --format json for automation. No session hook or
skill is installed by normal commands.
"""


def argv_for_hook():
    installed = Path(sys.executable).parent / ("corelx-axi.exe" if os.name == "nt" else "corelx-axi")
    found = shutil.which("corelx-axi")
    if found and installed.exists() and os.path.samefile(found, installed):
        return ["corelx-axi"]
    return [str(Path(sys.executable).absolute()), "-m", "corelx.axi"]


def hook_command(args):
    if any(any(c in value for c in '"%!?&|<>^$\x60\r\n') for value in args):
        raise Fault("PATH", "Interpreter path is not safe for a shell hook; use the skill integration.")
    return " ".join('"' + value.replace("\\", "/") + '"' if " " in value or "\\" in value else value for value in args)


def atomic_text(path, value):
    plain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as f:
        f.write(value)
        tmp = Path(f.name)
    try:
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def setup(workspace, target, confirm):
    directory = Path(workspace)
    paths = {
        "skill": ".agents/skills/corelx-axi/SKILL.md",
        "claude-code": ".claude/settings.local.json",
        "codex": ".codex/hooks.json",
        "opencode": ".opencode/plugins/corelx-axi/index.ts",
        "opencode-v1": ".opencode/plugins/corelx-axi.ts",
    }
    rel = paths[target]
    path = directory / rel
    if not confirm:
        return {"ok": True, "mode": "preview", "target": target, "file": rel,
                "help": [f"corelx-axi setup --target {target} --confirm"]}
    plain(path)
    old = path.read_text(encoding="utf-8-sig") if path.exists() else None
    if target == "skill":
        new = SKILL
        if old is not None and not old.startswith("---\nname: corelx-axi\n"):
            raise Fault("EXISTS", "Existing skill is not CorelX-managed; leave it unchanged.")
    elif target in {"claude-code", "codex"}:
        command = hook_command(argv_for_hook() + ["context", "--hook-json"])
        config = json.loads(old) if old else {}
        if not isinstance(config, dict):
            raise Fault("CONFIG", "Expected an object in existing hook settings.")
        hooks = config.setdefault("hooks", {})
        start = hooks.setdefault("SessionStart", [])
        if not isinstance(start, list):
            raise Fault("CONFIG", "Expected existing SessionStart hook array.")
        handler = {"type": "command", "command": command, "timeout": 10}
        managed = []
        for group in start:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise Fault("CONFIG", "Unexpected existing hook definition; leave it unchanged.")
            for existing in group["hooks"]:
                if isinstance(existing, dict) and existing.get("type") == "command" and isinstance(existing.get("command"), str):
                    if existing["command"].endswith(" context --hook-json") and ("corelx-axi" in existing["command"] or "corelx.axi" in existing["command"]):
                        managed.append(existing)
        if len(managed) > 1:
            raise Fault("CONFIG", "Multiple CorelX hooks found; resolve them before repair.")
        if managed:
            managed[0].update(handler)
        else:
            start.append({"hooks": [handler]})
        new = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    else:
        other = directory / paths["opencode-v1" if target == "opencode" else "opencode"]
        plain(other)
        if other.exists():
            raise Fault("CONFIG", "Other OpenCode plugin generation exists; choose one integration.")
        command = json.dumps(argv_for_hook() + ["context"], ensure_ascii=False)
        common = '''// CorelX AXI managed workspace integration.
import { execFileSync } from "node:child_process";
const argv = COMMAND;
function context(directory: string): string {
  try {
    return execFileSync(argv[0], argv.slice(1), { cwd: directory, encoding: "utf8", timeout: 8000, windowsHide: true }).trim();
  } catch { return "CorelX CLI unavailable. Run corelx-axi --help."; }
}
'''.replace("COMMAND", command)
        if target == "opencode":
            new = common + '''import { Plugin } from "@opencode/plugin";
export default Plugin.define({
  id: "corelx.axi",
  async setup(ctx) {
    await ctx.session.hook("context", (event) => {
      event.system.push({ type: "text", text: context(ctx.location.directory) });
    });
  },
});
'''
        else:
            new = common + '''export const CorelXAxi = async ({ directory }: { directory: string }) => ({
  "experimental.chat.system.transform": async (_input: unknown, output: { system: string[] }) => {
    output.system.push(context(directory));
  },
});
'''
        if old is not None and not old.startswith("// CorelX AXI managed workspace integration."):
            raise Fault("EXISTS", "Existing plugin is not CorelX-managed; leave it unchanged.")
    if new != old:
        atomic_text(path, new)
    return {"ok": True, "mode": "installed" if new != old else "unchanged", "target": target,
            "file": rel, "note": "Local project only. Review and trust the hook in your agent, if required."}
