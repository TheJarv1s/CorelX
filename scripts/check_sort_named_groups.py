"""MCP scale check for 1,000 named groups containing synthetic editable curves."""
import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from mcp_check import ROOT, documents, session
from release_checks import digest, target

sys.path.insert(0, str(ROOT))
from corelx.draw import Draw
from corelx.storage import Storage


def fixture(directory):
    draw = Draw("activate")
    app = draw.app
    previous = app.ActiveDocument if app.Documents.Count else None
    doc = draw.create(440, 440)
    try:
        layer = doc.ActiveLayer
        with TemporaryDirectory(dir=directory) as tmp:
            svg = Path(tmp) / "groups.svg"
            with svg.open("x", encoding="utf-8") as file:
                file.write('<svg xmlns="http://www.w3.org/2000/svg" width="440mm" height="440mm" viewBox="0 0 440 440">')
                for i in range(1000):
                    x, y = 5 + i % 40 * 10, 5 + i // 40 * 10
                    file.write(f'<g id="Word-{1000-i:04d}"><path d="M{x} {y} l2 0 l-1 1 Z"/><path d="M{x} {y+2} l2 0 l-1 1 Z"/></g>')
                file.write("</svg>")
            layer.ImportEx(str(svg), 1345, None).Finish()
        if layer.Shapes.Count == 1 and layer.Shapes.First.Type == 7 and layer.Shapes.First.Shapes.Count == 1000:
            layer.Shapes.First.UngroupEx()
        assert layer.Shapes.Count == 1000
        assert layer.Shapes.First.Type == 7 and layer.Shapes.First.Shapes.Count == 2
        path = directory / "named-curves-1000.cdr"
        draw.save_clone(doc, path)
        return path
    finally:
        doc.Dirty = False
        doc.Close()
        if previous is not None:
            previous.Activate()
        draw.lease.Close()


async def main():
    directory = Storage(ROOT / "test-output").directory()
    path = fixture(directory)
    source_hash = digest(path)
    async with session(False, {}) as call:
        before = await documents(call)
        health = await call("health", {})
    async with session(True, {}, extra=("--cdr-file", str(path))) as call:
        started = perf_counter()
        opened = await call("open_template_copy", {"asset": "local-cdr"})
        opened_in = perf_counter() - started
        started = perf_counter()
        result = await call("sort_named_groups", {**target(opened), "columns": 40, "x_mm": 4, "y_mm": 4,
                            "gap_x_mm": 1, "gap_y_mm": 1, "return_order": True})
        sorted_in = perf_counter() - started
        assert result["revision"] == 1 and result["sorted_count"] == 1000
        names = [entry["name"] for entry in result["groups"]]
        assert names == [f"Word-{i:04d}" for i in range(1, 1001)]
        assert len({entry["shape_id"] for entry in result["groups"]}) == 1000
        for i in (0, 40, 499, 999):
            entry = result["groups"][i]
            shape = await call("inspect_owned_shape", {**target(result), "shape_id": entry["shape_id"]})
            assert shape["type"] == 7 and len(shape["members"]) == 2
            assert all(abs(actual - expected) < .02 for actual, expected in zip(
                shape["bounds_mm"], (4 + i % 40 * 3, 4 + i // 40 * 4, 2, 3)))
        out = await call("save_as", {**target(result), "stem": "sorted-1000"})
        assert out["reopened"] and out["shapes"] == 1000
    async with session(False, {}) as call:
        assert await documents(call) == before
    assert digest(path) == source_hash
    report = {"corel": health["version"], "groups": len(names), "curves": 2000, "source": str(path),
              "source_sha256": source_hash, "result": out["path"], "open_seconds": round(opened_in, 3),
              "sort_mcp_seconds": round(sorted_in, 3), "source_unchanged": True, "open_document_list_restored": True}
    print(json.dumps(report))
    with (directory / "benchmark.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
