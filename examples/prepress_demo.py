"""Runnable synthetic MCP examples: sort named groups or impose pages on new sheets."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def target(data):
    return {key: data[key] for key in ("doc_id", "revision")}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


async def sort_groups(call):
    doc = await call("create_document", {"width_mm": 80, "height_mm": 50})
    state = target(doc)
    for i, name in enumerate(("Бор", "Ёж", "Ель", "Аист")):
        x = 5 + i * 15
        shapes = [
            {"type": "rect", "x_mm": x, "y_mm": y, "width_mm": 6, "height_mm": 4,
             "fill": {"color": {"r": 30, "g": 100, "b": 220}}, "outline": None}
            for y in (5, 11)
        ]
        made = await call("create_shapes_batch", {**state, "shapes": shapes, "return_ids": True})
        group = await call("group_shapes", {**target(made), "shape_ids": made["shape_ids"]})
        state = target(await call("name_shape", {**target(group), "shape_id": group["shape_id"], "name": name}))
    result = await call("sort_named_groups", {**state, "columns": 2, "x_mm": 5, "y_mm": 5,
                                               "gap_x_mm": 4, "gap_y_mm": 4, "return_order": True})
    assert [g["name"] for g in result["groups"]] == ["Аист", "Бор", "Ель", "Ёж"]
    cdr = await call("save_as", {**target(result), "stem": "sorted-groups"})
    preview = await call("export_preview", {**target(cdr), "stem": "sorted-groups", "dpi": 96})
    assert cdr["reopened"]
    return {"groups": result["groups"], "cdr": cdr["path"], "png": preview["path"]}


async def impose_pages(call):
    state = target(await call("create_document", {"width_mm": 40, "height_mm": 30}))
    for i, label in enumerate("ABC"):
        if i:
            state = target(await call("add_page", {**state, "name": "Page " + label,
                                                   "width_mm": 40, "height_mm": 30}))
        state = target(await call("create_text", {**state, "x_mm": 3, "y_mm": 10,
                                                  "text": "Source " + label}))
    source = await call("save_as", {**state, "stem": "source-pages"})
    before = sha256(source["path"])
    result = await call("impose_grid", {**target(source), "width_mm": 108, "height_mm": 108,
                                        "rows": 2, "columns": 2, "margin_x_mm": 8, "margin_y_mm": 8,
                                        "gap_x_mm": 4, "gap_y_mm": 4,
                                        "slots": [{"page": 2}, {"page": 1, "rotation_deg": 90}, None, {"page": 3}]})
    assert result["doc_id"] != source["doc_id"] and result["sheets"] == 1
    assert [p["source_page"] for p in result["placements"]] == [2, 1, 3]
    assert [p["slot"] for p in result["placements"]] == [1, 2, 4]
    cdr = await call("save_as", {**target(result), "stem": "imposed-pages"})
    preflight = await call("preflight_document", {**target(cdr), "minimum_dpi": 120})
    pdf = await call("publish_pdf", {**target(cdr), "stem": "imposed-pages", "profile": {
        "rgb_profile": preflight["rgb_profile"], "cmyk_profile": preflight["cmyk_profile"],
        "color_mode": "native", "minimum_dpi": 120, "bleed_mm": 0, "crop_marks": False,
        "text_as_curves": False, "embed_fonts": True}})
    pages = PdfReader(pdf["path"]).pages
    assert len(pages) == 1 and cdr["reopened"] and cdr["size_mm"] == [108, 108]
    assert all(f"Source {label}" in pages[0].extract_text() for label in "ABC")
    assert all(abs(float(v) * 25.4 / 72 - 108) < 0.1 for v in (pages[0].mediabox.width, pages[0].mediabox.height))
    assert sha256(source["path"]) == before
    return {"placements": result["placements"], "source": source["path"], "source_sha256": before,
            "cdr": cdr["path"], "pdf": pdf["path"]}


async def main(mode):
    params = StdioServerParameters(command=sys.executable,
        args=["-m", "corelx.mcp_server", "--activate", "--allow-test-write", "--discard-tests"], cwd=str(ROOT))
    # Allow verified scratch-document cleanup after stdin closes, even for large files.
    with patch("mcp.client.stdio.PROCESS_TERMINATION_TIMEOUT", 60):
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            async def call(name, args):
                result = await client.call_tool(name, args)
                data = result.structuredContent
                if result.isError or not data or not data.get("ok"):
                    raise RuntimeError(f"{name}: {data}")
                return data["data"]
            health = await call("health", {})
            if health["documents"] != 0:
                raise RuntimeError("Close user documents before running this synthetic example.")
            report = await (sort_groups if mode == "sort" else impose_pages)(call)
    print(json.dumps({"mode": mode, "corel": health["version"], **report}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("sort", "impose"))
    asyncio.run(main(parser.parse_args().mode))
