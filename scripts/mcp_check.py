"""Exercise every public CorelX MCP tool with the official SDK against installed CorelDRAW."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image
from pypdf import PdfReader
from release_checks import RELEASE_WRITE, release_checks
from suite_checks import SUITE_READ, SUITE_WRITE, suite_checks

ROOT = Path(__file__).absolute().parents[1]
# Permit direct execution from scripts/ while checking the live catalog.
sys.path.insert(0, str(ROOT))
READ = {"health", "list_documents", "inspect_document", "list_shapes", "inspect_owned_shape"}
WRITE = {"create_document", "create_rectangle", "create_text", "save_as", "export_preview", "export_pdf"}
WRITE.update({"create_shapes_batch", "create_ellipse", "create_path", "move_shape", "duplicate_shape", "resize_shape",
              "rotate_shape", "set_fill", "set_outline", "order_shape", "edit_text"})
READ.update(SUITE_READ)
WRITE.update(SUITE_WRITE | RELEASE_WRITE)


@asynccontextmanager
async def session(write, outcomes, env=None, extra=()):
    flags = ["--allow-test-write", "--discard-tests"] if write else []
    params = StdioServerParameters(command=sys.executable, args=["-m", "corelx.mcp_server", "--activate", *flags, *extra],
                                   cwd=str(ROOT), env=env)
    # Give the STA time to verify and release several test documents after stdin closes.
    with patch("mcp.client.stdio.PROCESS_TERMINATION_TIMEOUT", 60):
        async with connection(params, write, outcomes) as call:
            yield call


@asynccontextmanager
async def connection(params, write, outcomes):
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        init = await client.initialize()
        tools = (await client.list_tools()).tools
        from corelx.model import MODELS, READ as CURRENT_READ
        assert {t.name for t in tools} == set(MODELS)
        for t in tools:
            assert t.inputSchema["type"] == "object" and t.inputSchema["additionalProperties"] is False
            assert t.annotations.readOnlyHint == (t.name in CURRENT_READ)
        print(init.protocolVersion, init.serverInfo.name, len(tools), "write" if write else "read-only")

        async def call(name, args, expected=None):
            r = await client.call_tool(name, args)
            value = json.loads(r.content[0].text)
            assert value == r.structuredContent and r.isError == bool(expected), (name, value.get("error"))
            assert value["ok"] == (expected is None), name
            if expected:
                assert value["error"]["code"] == expected, (name, value["error"]["code"])
            label = expected or "OK"
            outcomes.setdefault(name, []).append(label)
            return value.get("data")
        yield call


async def documents(call):
    rows = []
    while True:
        page = await call("list_documents", {"offset": len(rows), "limit": 100})
        rows.extend(page["items"])
        if len(rows) == page["total"]:
            return rows
        assert page["items"] and len(rows) < page["total"]


def read_files(outputs, width, height, dpi, objects):
    cdr = outputs["save_as"]
    assert cdr["reopened"] and cdr["shapes"] == objects and cdr["size_mm"] == [width, height]
    assert Path(cdr["path"]).suffix == ".cdr" and Path(cdr["path"]).stat().st_size > 0
    with Image.open(outputs["export_preview"]["path"]) as png:
        png.load()
        assert png.format == "PNG" and list(png.size) == outputs["export_preview"]["pixels"]
        assert all(abs(n - mm * dpi / 25.4) <= 1.1 for n, mm in zip(png.size, (width, height)))
    pages = PdfReader(outputs["export_pdf"]["path"]).pages
    assert len(pages) == 1
    box = pages[0].mediabox
    assert all(abs(float(n) * 25.4 / 72 - mm) < 0.1 for n, mm in zip((box.width, box.height), (width, height)))


async def vector_checks(call, target, label, query):
    async def edit(op, **fields):
        data = await call(op, {**target, **fields})
        assert data["revision"] == target["revision"] + 1
        target["revision"] = data["revision"]
        return data

    def point(x, y):
        return {"x_mm": x, "y_mm": y}

    ellipse_args = dict(x_mm=21, y_mm=7, width_mm=10, height_mm=6)
    await call("create_ellipse", {**target, **ellipse_args, "x_mm": 80}, "BOUNDS")
    ellipse = await edit("create_ellipse", **ellipse_args)
    assert ellipse["type"] == 2 and ellipse["bounds_mm"] == [21, 7, 10, 6]
    obj = {"shape_id": ellipse["shape_id"]}
    rgb = {"r": 30, "g": 100, "b": 220}
    cmyk = {"c": 1, "m": 75, "y": 88, "k": 3}
    await call("set_fill", {**target, **obj, "color": {**rgb, "r": 256}}, "INVALID")
    assert (await edit("set_fill", **obj, color=rgb))["fill"] == rgb
    await call("set_outline", {**target, **obj, "color": cmyk}, "INVALID")
    outlined = await edit("set_outline", **obj, color=cmyk, width_mm=.5)
    assert outlined["outline"] == cmyk and abs(outlined["outline_width_mm"] - .5) < .001
    await call("resize_shape", {**target, **obj, "width_mm": 70, "height_mm": 3}, "BOUNDS")
    resized = await edit("resize_shape", **obj, width_mm=18, height_mm=8)
    assert resized["bounds_mm"] == [21, 7, 18, 8]
    await call("duplicate_shape", {**target, **obj, **point(79, 0)}, "BOUNDS")
    copy = await edit("duplicate_shape", **obj, **point(52, 4))
    dup = {"shape_id": copy["shape_id"]}
    assert dup != obj and copy["fill"] == rgb and copy["bounds_mm"] == [52, 4, 18, 8]
    await call("rotate_shape", {**target, **dup, **point(51, 6), "angle_deg": 400}, "INVALID")
    rotated = await edit("rotate_shape", **dup, **point(51, 6), angle_deg=90)
    assert all(abs(n - m) < .01 for n, m in zip(rotated["bounds_mm"], [51, 6, 8, 18]))
    await call("move_shape", {**target, **dup, **point(75, 0)}, "BOUNDS")
    moved = await edit("move_shape", **dup, **point(55, 15))
    assert moved["bounds_mm"][:2] == [55, 15]
    assert (await edit("set_fill", **dup, color=None))["fill_type"] == 0
    assert (await edit("set_outline", **dup, color=None))["outline_type"] == 0
    assert (await edit("set_fill", **dup, color=cmyk))["fill"] == cmyk
    segments = [{"end": point(40, 35)}, {"end": point(22, 38), "control1": point(40, 45),
                                          "control2": point(28, 44)}]
    args = dict(start=point(22, 24), segments=segments, closed=True)
    await call("create_path", {**target, **args, "start": point(200, 1)}, "BOUNDS")
    path = await edit("create_path", **args)
    assert path["type"] == 3 and path["nodes"] == 3 and path["closed"]
    await edit("set_fill", shape_id=path["shape_id"], color=rgb)
    await call("order_shape", {**target, **obj, "position": "all"}, "INVALID")
    back = await edit("order_shape", **obj, position="back")
    front = await edit("order_shape", **obj, position="front")
    assert back["z_order"] != front["z_order"]
    assert (await call("list_shapes", query))["items"][0]["shape_id"] == obj["shape_id"]
    await call("edit_text", {**target, **obj, "text": "Test", "size_pt": 12}, "SHAPE_TYPE")
    caption = await edit("edit_text", shape_id=label["shape_id"], text="Vector", size_pt=14)
    assert caption["text"] == "Vector" and abs(caption["size_pt"] - 14) < .01
    await call("inspect_owned_shape", {**target, "shape_id": 2147483647}, "NOT_FOUND")
    observed = await call("inspect_owned_shape", {**target, **obj})
    assert observed["fill"] == rgb and observed["outline"] == cmyk and observed["bounds_mm"] == resized["bounds_mm"]
    outputs = {}
    for op, extra in [("save_as", {}), ("export_preview", {"dpi": 96}), ("export_pdf", {"preset": "synthetic-proof"})]:
        outputs[op] = await edit(op, stem="vector-edit", **extra)
    read_files(outputs, 80, 50, 96, 5)
    with Image.open(outputs["export_preview"]["path"]) as preview:
        w, h = preview.size
        pixel = preview.convert("RGB").getpixel((round(30*w/80), round(11*h/50)))
        assert max(abs(p - c) for p, c in zip(pixel, rgb.values())) <= 3, pixel
    pdf_text = PdfReader(outputs["export_pdf"]["path"]).pages[0].extract_text()
    assert "Vector" in pdf_text
    return {"ellipse": observed, "caption": caption, "path": path, "rotated_copy": moved,
            "files": {k: v["path"] for k, v in outputs.items()}}


async def main():
    report = {"outcomes": {}, "confirmed": []}
    outcomes = report["outcomes"]
    sheet = {"width_mm": 80, "height_mm": 50}
    async with session(False, outcomes) as call:
        health = await call("health", {})
        assert health["version"].startswith("Version 26.") and type(health["documents"]) is int
        before = await documents(call)
        assert len(before) == health["documents"]
        for name in sorted(WRITE):
            await call(name, {}, "READ_ONLY")
        await call("run_code", {}, "UNKNOWN_OPERATION")
        await call("health", {"bad": 1}, "INVALID")
        await call("list_documents", {"limit": 0}, "INVALID")
        assert await documents(call) == before

    async with session(True, outcomes) as call:
        await call("create_document", {**sheet, "width_mm": 0}, "INVALID")
        doc = await call("create_document", sheet)
        assert doc["revision"] == 0
        target = {"doc_id": doc["doc_id"], "revision": 0}
        visible = await documents(call)
        added = [row for row in visible if row["name"] == doc["name"]]
        assert len(visible) == len(before) + 1 and len(added) == 1
        query = {"document_index": added[0]["document_index"]}
        inspection = await call("inspect_document", query)
        assert inspection["pages"] == 1 and inspection["size_mm"] == [80, 50]
        assert inspection["total"] >= 1 and all(row["shapes"] == 0 for row in inspection["items"])
        await call("inspect_document", {**query, "page": 2}, "NOT_FOUND")
        assert (await call("list_shapes", query))["total"] == 0

        shape = dict(x_mm=4, y_mm=7, width_mm=10, height_mm=12)
        rect = await call("create_rectangle", {**shape, **target})
        assert rect["bounds_mm"] == [4, 7, 10, 12] and rect["revision"] == 1
        await call("create_rectangle", {**shape, **target}, "STALE")
        await call("create_rectangle", {**shape, "doc_id": "0"*32, "revision": 0}, "NOT_OWNED")
        target["revision"] = rect["revision"]
        await call("create_text", {**target, "x_mm": 5, "y_mm": 29, "text": ""}, "INVALID")
        label = await call("create_text", {**target, "x_mm": 5, "y_mm": 29, "text": "MCP proof"})
        assert label["bounds_mm"][:2] == [5, 29] and label["revision"] == 2
        target["revision"] = label["revision"]
        rows = []
        for offset in range(2):
            shapes = await call("list_shapes", {**query, "offset": offset, "limit": 1})
            assert shapes["total"] == 2 and len(shapes["items"]) == 1
            rows.extend(shapes["items"])
        assert {s["shape_id"]: s["type"] for s in rows} == {rect["shape_id"]: 1, label["shape_id"]: 6}
        await call("list_shapes", {**query, "limit": 101}, "INVALID")

        outputs = {}
        for op, extra in [("save_as", {}), ("export_preview", {"dpi": 96}), ("export_pdf", {"preset": "synthetic-proof"})]:
            args = {"stem": "tool-check", **extra}
            await call(op, {**target, **args, "stem": "../x"}, "INVALID")
            result = await call(op, {**target, **args})
            assert result["revision"] == target["revision"] + 1
            target["revision"] = result["revision"]
            outputs[op] = result
            path = Path(result["path"])
            assert path.parent == Path(doc["output_dir"])
            original = path.read_bytes()
            await call(op, {**target, **args}, "EXISTS")
            assert path.read_bytes() == original
        read_files(outputs, 80, 50, 96, 2)
        report["vector_files"] = {name: result["path"] for name, result in outputs.items()}
        report["vector_edit"] = await vector_checks(call, target, label, query)

        await call("create_shapes_batch", {**target, "shapes": []}, "INVALID")
        batch = await call("create_shapes_batch", {**target, "shapes": [{"type": "rect", **shape}]})
        assert batch["created_count"] == 1 and batch["revision"] == target["revision"] + 1
        assert (await call("health", {}))["documents"] == len(before) + 1
    async with session(False, outcomes) as call:
        assert await documents(call) == before
    report["extended"] = await suite_checks(session, outcomes)
    report["release_040"] = await release_checks(session, documents, outcomes)
    for name in sorted(READ | WRITE):
        assert "OK" in outcomes[name] and set(outcomes[name]) - {"OK", "READ_ONLY"}, name
        report["confirmed"].append(name)
        print(name, sorted(set(outcomes[name])))
    report["initial_and_final_document_count"] = len(before)
    report["version"] = health["version"]
    root = Path(report["vector_files"]["save_as"]).parent
    with (root / "mcp-all-tools.json").open("x", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("verified", len(report["confirmed"]), "report", root / "mcp-all-tools.json")


if __name__ == "__main__":
    asyncio.run(main())
