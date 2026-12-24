"""MCP acceptance checks for eight guarded CDR editing operations.

Run only with exclusive CorelX COM access. Creates synthetic source and result;
no user documents are changed and no network connection is used.
"""
import asyncio
import json
from pathlib import Path
import sys
import traceback

from mcp_check import ROOT, documents, session
from release_checks import digest, target

sys.path.insert(0, str(ROOT))
from corelx.draw import Draw, items, bounds, same
from corelx.storage import Storage

LINK_STORY = "Alpha beta gamma delta. " * 8 + "END."


def fixture(directory):
    draw = Draw("activate")
    app = draw.app
    previous = app.ActiveDocument if app.Documents.Count else None
    doc = draw.create(160, 140)
    try:
        page = doc.ActivePage
        page.Name = "Page A"
        primary = doc.ActiveLayer
        primary.Name = "Primary"
        page.CreateLayer("Utilities")
        page.CreateLayer("Secondary")
        primary.Activate()
        def rect(layer, label, x, y, w, h):
            s = layer.CreateRectangle2(page.LeftX+x, page.TopY-y-h, w, h)
            s.Name = label
            return s
        container = rect(primary, "Clip holder", 15, 20, 35, 40)
        child = rect(primary, "Clip child", 22, 24, 8, 11)
        child.Fill.ApplyUniformFill(app.CreateRGBColor(110, 30, 80))
        child.AddToPowerClip(container, -1)
        container.PowerClip.ContentsLocked = False
        def frame(label, x, y, w, h, content, size):
            s = primary.CreateParagraphText(page.LeftX+x, page.TopY-y, page.LeftX+x+w, page.TopY-y-h, content)
            s.Name = label
            if content:
                s.Text.Story.Font = "Arial"
                s.Text.Story.Size = size
            return s
        fitting = frame("Fit frame", 65, 20, 80, 19, "Lorem ipsum dolor sit amet, consectetur adipiscing elit.", 20)
        assert fitting.Text.Overflow, "Synthetic fitting fixture must overflow"
        frame("Link source", 12, 72, 48, 24, LINK_STORY, 12)
        frame("Link destination", 70, 72, 72, 45, "", 12)
        second = doc.AddPages(1)
        second.Activate()
        second.Name = "Page B"
        second.SetSize(80, 60)
        third = doc.AddPages(1)
        third.Activate()
        third.Name = "Page C"
        third.SetSize(70, 50)
        page.Activate()
        primary.Activate()
        path = directory / "cdr-edits-source.cdr"
        doc.SaveAs(str(path), draw.cdr_options())
        assert path.is_file()
        return path
    finally:
        doc.Dirty = False
        doc.Close()
        if previous is not None:
            previous.Activate()
        draw.lease.Close()


def inspect_saved(path):
    draw = Draw("activate")
    app = draw.app
    previous = app.ActiveDocument if app.Documents.Count else None
    doc = app.OpenDocument(str(path))
    try:
        assert doc.Pages.Count == 3
        assert [p.Name for p in items(doc.Pages)] == ["Page B", "Page C", "Page A"]
        page = doc.Pages.Item(3)
        doc.Unit = 3
        assert abs(page.SizeWidth-180) < .02 and abs(page.SizeHeight-160) < .02
        layers = [l for l in items(page.Layers) if not l.Master and not l.IsSpecialLayer]
        names = [l.Name for l in layers]
        assert names.index("Utilities") + 1 == names.index("Primary")
        layer = next(l for l in layers if l.Name == "Utilities")
        assert not layer.Visible and not layer.Printable and not layer.Editable
        holder = next(s for s in items(page.Shapes) if s.Name == "Clip holder")
        assert holder.PowerClip.Shapes.Count == 1
        fitting = next(s for s in items(page.Shapes) if s.Name == "Fit frame")
        assert not fitting.Text.Overflow and 6 <= fitting.Text.Story.Size <= 20
        left = next(s for s in items(page.Shapes) if s.Name == "Link source")
        right = next(s for s in items(page.Shapes) if s.Name == "Link destination")
        assert left.Text.Frames.Count == right.Text.Frames.Count == 1
        assert (left.Text.Story.Text + right.Text.Story.Text).rstrip("\r") == LINK_STORY
        return {"reopened": True, "page_order": [p.Name for p in items(doc.Pages)],
                "local_layers": names, "fitted_point_size": fitting.Text.Story.Size,
                "clip_count": holder.PowerClip.Shapes.Count, "story_preserved": True,
                "layer_flags": [bool(layer.Visible), bool(layer.Printable), bool(layer.Editable)]}
    finally:
        doc.Dirty = False
        doc.Close()
        if previous is not None:
            previous.Activate()
        draw.lease.Close()


async def main():
    directory = Storage(ROOT / "test-output" / "roadmap-19").directory()
    print("evidence:", directory, flush=True)
    outcomes = {}
    report = {"case": "cdr edits", "checks": outcomes, "ok": False}
    try:
        async with session(False, {}) as call:
            before = await documents(call)
            report["health"] = await call("health", {})
        path = fixture(directory)
        original = digest(path)
        report["source_sha256"] = original
        async with session(True, outcomes, extra=("--cdr-file", str(path))) as call:
            state = target(await call("open_template_copy", {"asset":"local-cdr"}))
            async def read(op, **fields):
                return await call(op, {**state, **fields})
            async def edit(op, **fields):
                nonlocal state
                print("checking", op, flush=True)
                result = await call(op, {**state, **fields})
                assert result["revision"] == state["revision"]+1
                state = target(result)
                report.setdefault("observed", {}).setdefault(op, []).append(result)
                return result
            tree = await read("document_tree")
            ids = {row["name"]: row["shape_id"] for row in tree["pages"][0]["shapes"]}
            clip = ids["Clip holder"]
            child_id = ids["Clip child"]
            frame = ids["Fit frame"]
            left, right = ids["Link source"], ids["Link destination"]
            await call("reposition_powerclip_content", {**state,"shape_id":frame,"offset_x_mm":1,"offset_y_mm":1}, "SHAPE_TYPE")
            holder = next(r for r in tree["pages"][0]["shapes"] if r["shape_id"] == clip)
            child = next(r for r in tree["pages"][0]["shapes"] if r["shape_id"] == child_id)
            moved = await edit("reposition_powerclip_content", shape_id=clip, offset_x_mm=3, offset_y_mm=4)
            assert moved["bounds_mm"] == holder["bounds_mm"]
            result = moved["members"][0]
            assert result["shape_id"] == child_id
            assert all(abs(x-y) < .02 for x,y in zip(result["bounds_mm"],
                [child["bounds_mm"][0]+3, child["bounds_mm"][1]+4, *child["bounds_mm"][2:]]))
            extracted = await edit("extract_powerclip_copy", shape_id=clip, offset_x_mm=32, offset_y_mm=0)
            assert extracted["source_preserved"] and extracted["source_members"] == 1
            extracted_id = extracted["objects"][0]["shape_id"]
            assert extracted_id not in (clip, child_id)
            tree = await read("document_tree")
            page_shapes = tree["pages"][0]["shapes"]
            assert next(r for r in page_shapes if r["shape_id"] == child_id)["parent_id"] == clip
            assert next(r for r in page_shapes if r["shape_id"] == extracted_id)["parent_id"] is None
            await call("fit_text_to_frame", {**state,"shape_id":frame,"min_size_pt":21}, "FRAME_SIZE")
            fitted = await edit("fit_text_to_frame", shape_id=frame, min_size_pt=6)
            assert fitted["changed"] and not fitted["overflow"] and 6 <= fitted["size_pt"] < 20
            inspected = await read("inspect_owned_shape", shape_id=frame)
            assert inspected["text"] == "Lorem ipsum dolor sit amet, consectetur adipiscing elit."
            assert not inspected["overflow"] and abs(inspected["size_pt"]-fitted["size_pt"]) < .02
            linked = await edit("link_text_frames", shape_id=left, target_id=right, mode="link")
            assert linked["source_next_id"] == right and linked["target_previous_id"] == left
            assert linked["source_text"] == linked["target_text"]
            unlinked = await edit("link_text_frames", shape_id=left, target_id=right, mode="unlink")
            assert unlinked["source_next_id"] is None and unlinked["target_previous_id"] is None
            assert (unlinked["source_text"]+unlinked["target_text"]).rstrip("\r") == linked["source_text"].rstrip("\r")
            await call("resize_page", {**state,"page":1,"width_mm":10,"height_mm":10}, "BOUNDS")
            sized = await edit("resize_page", page=1, width_mm=180, height_mm=160)
            assert sized["size_mm"] == [180,160]
            await edit("create_layer", name="Guard active")
            await call("set_layer_state", {**state,"layer_name":"Guard active","editable":False}, "CONTEXT")
            layers = await edit("set_layer_state", layer_name="Utilities", visible=False, printable=False, editable=False)
            assert layers["visible"] is layers["printable"] is layers["editable"] is False
            reordered = await edit("reorder_layer", layer_name="Utilities", reference_layer="Primary", position="above")
            assert reordered["order"].index("Utilities")+1 == reordered["order"].index("Primary")
            pages = await edit("move_page", page=1, target_page=3)
            assert pages["page"] == 3 and pages["order"] == ["Page B","Page C","Page A"]
            output = await edit("save_as", stem="cdr-edits-verified")
            assert output["reopened"] and output["pages"] == 3
            report["result"] = output["path"]
        report["saved_readback"] = inspect_saved(report["result"])
        async with session(False, {}) as call:
            assert await documents(call) == before
        assert digest(path) == original
        report.update(ok=True, source_unchanged=True, open_document_list_restored=True)
    except Exception:
        report["failure"] = traceback.format_exc()
        raise
    finally:
        (directory/"cdr-edits-live.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
        print(json.dumps({k:v for k,v in report.items() if k != "observed"},ensure_ascii=False),flush=True)


if __name__ == "__main__":
    asyncio.run(main())
