import asyncio
import json

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .config import parser, worker
from .catalog import catalog


async def serve(w):
    server = Server("CorelX")

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=t["name"], description=t["description"], inputSchema=t["inputSchema"],
                                   annotations=types.ToolAnnotations(readOnlyHint=t["read_only"], openWorldHint=False)) for t in catalog()]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        result = await asyncio.to_thread(w.call, name, {} if arguments is None else arguments)
        return types.CallToolResult(isError=not result["ok"], structuredContent=result,
                                    content=[types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main():
    args = parser("CorelX local MCP stdio server").parse_args()
    w = worker(args)
    try:
        asyncio.run(serve(w))
    finally:
        w.close(wait=True)


if __name__ == "__main__":
    main()
