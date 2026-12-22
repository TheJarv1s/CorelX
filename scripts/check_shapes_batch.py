"""Run an end-to-end vector batch benchmark on an isolated scratch page (Windows)."""
import asyncio
import json
from pathlib import Path
from time import perf_counter
from tempfile import TemporaryDirectory

from win32com.client import dynamic

from mcp_check import ROOT, documents, session


def contours(count):
    def point(x, y):
        return {"x_mm": x, "y_mm": y}

    for index in range(count):
        x, y = 2 + index % 50 * 8, 2 + index // 50 * 8
        yield {"type": "path", "start": point(x, y), "closed": True,
               "segments": [{"end": point(x + dx, y + dy)} for dx, dy in
                            [(3, 0), (5, 1), (6, 4), (3, 6), (0, 3)]],
               "fill": None, "outline": {"color": {"r": 240, "g": 36, "b": 60}, "width_mm": 0.2}}


async def check_asset_and_styles():
    box = {"width_mm": 4, "height_mm": 2, "x_mm": 1, "y_mm": 3}
    rgb = {"r": 30, "g": 40, "b": 50}
    cmyk = {"c": 2, "m": 10, "y": 45, "k": 3}
    stroke = {"color": cmyk, "width_mm": 0.3}
    path = next(contours(1))
    path["segments"][0].update(control1={"x_mm": 2, "y_mm": 4}, control2={"x_mm": 4, "y_mm": 4})
    shapes = [{"type": "rect", **box, "fill": {"color": rgb}, "outline": stroke},
              {"type": "ellipse", **box, "fill": None, "outline": None}, path]
    root = ROOT / "test-output"
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        asset = Path(tmp) / "mixed.json"
        asset.write_text(json.dumps(shapes), encoding="utf-8-sig")
        manifest = Path(tmp) / "manifest.json"
        manifest.write_text(json.dumps({"mixed": asset.name}), encoding="utf-8")
        env = {"CORELX_ASSET_MANIFEST": str(manifest)}
        async with session(True, {}, env) as call:
            meta = await call("create_document", {"width_mm": 20, "height_mm": 20})
            target = {"doc_id": meta["doc_id"], "revision": 0}
            await call("create_shapes_batch", {**target, "asset": "unregistered"}, "ASSET")
            result = await call("create_shapes_batch", {**target, "asset": "mixed", "return_ids": True})
            target["revision"] = result["revision"]
            assert len(set(result["shape_ids"])) == 3
            async def inspect(sid):
                return await call("inspect_owned_shape", {**target, "shape_id": sid})
            rect, ellipse, curve = [await inspect(sid) for sid in result["shape_ids"]]
            assert rect["type"] == 1 and rect["fill"] == rgb and rect["outline"] == cmyk
            assert ellipse["type"] == 2 and ellipse["fill_type"] == 0 and ellipse["outline_type"] == 0
            assert curve["type"] == 3 and curve["closed"] and curve["nodes"] == 6
            assert abs(rect["outline_width_mm"] - .3) < .001
            for op, args in [("create_rectangle", box), ("create_ellipse", box),
                             ("create_path", {k: v for k, v in path.items() if k != "type"})]:
                item = await call(op, {**target, **args, "fill": {"color": rgb}, "outline": stroke})
                target["revision"] = item["revision"]
                observed = await inspect(item["shape_id"])
                assert observed["fill"] == rgb and observed["outline"] == cmyk
            legacy = await call("create_shapes_batch", {**target, "label": "Legacy batch", "layer_name": "Layer 1",
                "shapes": [{"kind": "rect", "x_mm": 1, "y_mm": 3, "width_mm": 4, "height_mm": 2,
                    "radius_mm": .5, "name": "legacy box", "apply_fill": True,
                    "fill": rgb, "outline": {"color": None}}], "return_ids": True})
            target["revision"] = legacy["revision"]
            legacy_shape = await inspect(legacy["shape_ids"][0])
            assert legacy_shape["fill"] == rgb and legacy_shape["outline_type"] == 0
            assert legacy["label"] == "Legacy batch" and legacy["layer"] == "Layer 1"
            active = dynamic.Dispatch("CorelDRAW.Application").ActiveDocument
            assert active.Name == meta["name"] and active.ActiveLayer.Shapes.First.Name == "legacy box"
            print("Allowlisted UTF-8 JSON, input-order IDs, cubic, RGB/CMYK, all three inline styles and legacy batch passed.")


async def main():
    await check_asset_and_styles()
    outcomes = {}
    async with session(True, outcomes) as call:
        before = await documents(call)
        health = await call("health", {})
        meta = await call("create_document", {"width_mm": 440, "height_mm": 440})
        target = {"doc_id": meta["doc_id"], "revision": 0}
        app = dynamic.Dispatch("CorelDRAW.Application")
        doc = app.ActiveDocument
        assert doc.Name == meta["name"] and not doc.FullFileName
        start_opt = app.Optimization
        sentinel = await call("create_rectangle", {**target, "x_mm": 0, "y_mm": 0, "width_mm": 1, "height_mm": 1})
        target["revision"] = sentinel["revision"]
        shapes = list(contours(1695))
        legacy_shapes = [{**{k: v for k, v in shape.items() if k != "type"}, "kind": shape["type"],
                          "apply_fill": True} for shape in shapes]
        args = {**target, "shapes": legacy_shapes}
        await call("create_shapes_batch", {**target, "shapes": [shapes[0], {**shapes[1], "start": {"x_mm": 500, "y_mm": 0}}]}, "BOUNDS")
        assert doc.ActivePage.Shapes.Count == 1
        started = perf_counter()
        summary = await call("create_shapes_batch", args)
        seconds = perf_counter() - started
        assert summary["created_count"] == len(shapes) and summary["revision"] == 2 and summary["error_count"] == 0
        assert "shape_ids" not in summary and app.Optimization == start_opt
        for offset in (0, len(shapes)//2, len(shapes)-1):
            s = doc.ActiveLayer.Shapes.Item(len(shapes)-offset)
            assert s.Type == 3 and s.Curve.Closed and s.Curve.Nodes.Count == 6 and s.Fill.Type == 0
            c = s.Outline.Color
            assert (c.RGBRed, c.RGBGreen, c.RGBBlue) == (240, 36, 60) and abs(s.Outline.Width-.2) < .001
            x, y = shapes[offset]["start"].values()
            assert abs(s.LeftX-doc.ActivePage.LeftX-x) < .005 and abs(doc.ActivePage.TopY-s.TopY-y) < .005
        target["revision"] = summary["revision"]
        # The imported name is nonempty and the shape is past the old 100-object lookup limit.
        sid = doc.ActiveLayer.Shapes.Item(900).StaticID
        observed = await call("inspect_owned_shape", {**target, "shape_id": sid})
        assert observed["shape_id"] == sid and observed["nodes"] == 6 and observed["closed"]
        cdr = await call("save_as", {**target, "stem": "vector-batch"})
        assert cdr["reopened"] and cdr["shapes"] == 1696
        assert doc.ActivePage.Shapes.Count == 1696 and not doc.FullFileName and doc._oleobj_ == app.ActiveDocument._oleobj_
        doc.Undo()
        assert doc.ActivePage.Shapes.Count == 1 and doc.ActivePage.Shapes.First.StaticID == sentinel["shape_id"]
        # The manual Undo invalidated the server's baseline. Close only this exact, owned test handle.
        doc.Dirty = False
        doc.Close()
        assert before == await documents(call)
        report = {"corel": health["version"], "count": len(shapes), "nodes_per_curve": 6,
                  "seconds_one_mcp_call": round(seconds, 3), "response": summary,
                  "cdr": cdr["path"], "single_undo": True, "open_document_list_restored": True}
        print(json.dumps(report, indent=2))
        with (Path(meta["output_dir"]) / "benchmark.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=2)


if __name__ == "__main__":
    asyncio.run(main())
