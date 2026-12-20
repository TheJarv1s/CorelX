"""Optional real model turn using the operator's signed-in Codex. Print only probe outcomes."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def model_command(server_args, tools, prompt):
    command = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
               "--sandbox", "read-only", "--json"]
    for feature in ["shell_tool", "unified_exec", "multi_agent", "code_mode", "apps", "plugins",
                    "computer_use", "image_generation", "memories"]:
        command += ["--disable", feature]
    command += ["-c", 'web_search="disabled"',
                "-c", "project_doc_max_bytes=0", "-c", "skills.include_instructions=false",
                "-c", "include_environment_context=false", "-c", "include_permissions_instructions=false",
                "-c", "include_apps_instructions=false",
                "-c", "mcp_servers.corelx.command=" + json.dumps(sys.executable),
                "-c", "mcp_servers.corelx.args=" + json.dumps(server_args),
                "-c", "mcp_servers.corelx.enabled_tools=" + json.dumps(tools), prompt]
    return command


def main():
    root = Path(__file__).resolve().parents[1]
    command = model_command([str(root / "serve.py"), "--activate"], ["health"],
                            "Какая версия CorelDRAW сейчас запущена и сколько в ней открытых документов? "
                            "Ответь JSON-объектом с полями version и documents, сохрани точные значения.")
    with tempfile.TemporaryDirectory(prefix="corelx-model-probe-") as directory:
        try:
            run = subprocess.run(command, cwd=directory, capture_output=True, timeout=90)
        except subprocess.TimeoutExpired:
            print("model probe timed out")
            return 1
    observed = answer = None
    calls = 0
    event_kinds = set()
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get("item") or {}
        event_kinds.add((event.get("type", ""), item.get("type", "")))
        if event.get("type") == "item.completed":
            if item.get("type") == "mcp_tool_call" and item.get("server") == "corelx" and item.get("tool") == "health":
                calls += 1
                result = item.get("result") or {}
                if item.get("error") or result.get("isError") or result.get("is_error"):
                    continue
                for part in result.get("content", []):
                    if part.get("type") == "text":
                        value = json.loads(part["text"])
                        if value.get("ok") is True:
                            observed = two_fields(value.get("data"))
            if item.get("type") == "agent_message":
                raw = item.get("text", "").strip().removeprefix("```json").removesuffix("```").strip()
                try:
                    answer = two_fields(json.loads(raw))
                except ValueError:
                    pass
    print(json.dumps({"exit": run.returncode, "corelx.health_calls": calls, "tool_data": observed,
                      "model_answer": answer}, ensure_ascii=False))
    if not observed:
        diagnostics = (run.stderr + run.stdout).lower()
        for marker in (b"401", b"403", b"429", b"unauthorized", b"not logged in", b"connection refused",
                       b"failed to spawn", b"not supported", b"stream disconnected", b"unknown feature"):
            if marker in diagnostics:
                print("diagnostic:", marker.decode())
        print("event types:", sorted(event_kinds))
    return 0 if observed and answer == observed and run.returncode == 0 else 1


def two_fields(value):
    if not isinstance(value, dict) or set(value) != {"version", "documents"}:
        return None
    if not isinstance(value["version"], str) or not re.fullmatch(r"(?:Version )?\d+(?:\.\d+){1,4}", value["version"]):
        return None
    if type(value["documents"]) is not int or value["documents"] < 0:
        return None
    return value


if __name__ == "__main__":
    sys.exit(main())
