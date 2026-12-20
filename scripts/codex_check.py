"""Exercise the installed Codex app-server's MCP client without a model turn."""
import asyncio
import json
import os
from pathlib import Path
import tempfile


async def run():
    root = Path(__file__).absolute().parents[1]
    with tempfile.TemporaryDirectory(prefix="corelx-codex-", ignore_cleanup_errors=True) as profile:
        root_in_toml = json.dumps(root.as_posix(), ensure_ascii=False)[1:-1]
        template = (root / "examples/clients/codex.toml").read_text(encoding="utf-8")
        config = template.replace("C:/path/to/CorelX", root_in_toml)
        (Path(profile) / "config.toml").write_text(config, encoding="utf-8")
        proc = await asyncio.create_subprocess_exec("codex", "app-server", "--stdio", cwd=profile,
            env={**os.environ, "CODEX_HOME": profile}, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=2**20)
        sequence = 0

        async def rpc(method, params):
            nonlocal sequence
            sequence += 1
            request = {"method": method, "id": sequence, "params": params}
            proc.stdin.write((json.dumps(request) + "\n").encode())
            await proc.stdin.drain()
            async with asyncio.timeout(35):
                while line := await proc.stdout.readline():
                    msg = json.loads(line)
                    if msg.get("id") == sequence:
                        if "error" in msg:
                            raise RuntimeError(msg["error"])
                        return msg["result"]
            raise RuntimeError("Codex exited before responding.")

        try:
            await rpc("initialize", {"clientInfo": {"name": "corelx-test", "version": "0.1"},
                                     "capabilities": {"experimentalApi": True}})
            proc.stdin.write(b'{"method":"initialized"}\n')
            thread = await rpc("thread/start", {"ephemeral": True, "cwd": profile})
            tid = thread["thread"]["id"]
            status = await rpc("mcpServerStatus/list", {"threadId": tid})
            server = next(s for s in status["data"] if s["name"] == "corelx")
            print("tools", len(server["tools"]))
            for tool, args in [("health", {}), ("create_document", {"width_mm": 80, "height_mm": 50})]:
                reply = await rpc("mcpServer/tool/call", {"server": "corelx", "tool": tool,
                                                         "arguments": args, "threadId": tid})
                print(tool, reply)
                value = json.loads(reply["content"][0]["text"])
                assert value["ok"] if tool == "health" else value["error"]["code"] == "READ_ONLY"
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.terminate()
                await proc.wait()


if __name__ == "__main__":
    asyncio.run(run())
