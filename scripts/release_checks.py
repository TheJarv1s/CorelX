"""MCP acceptance checks for local CDRs, sheet grids and named curve groups."""
import asyncio
import hashlib
import json
from pathlib import Path

from pypdf import PdfReader


RELEASE_WRITE = {"impose_grid", "sort_named_groups"}


def target(data):
    return {key: data[key] for key in ("doc_id", "revision")}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def fixture(call):
    first = await call("create_document", {"width_mm": 40, "height_mm": 30})
    state = target(first)
    for index, name in enumerate(("Бор", "Ёж", "Ель", "Аист")):
        x = 1 + index * 8
        shapes = [{"type": "path", "start": {"x_mm": x, "y_mm": y}, "closed": True,
                   "segments": [{"end": {"x_mm": x+2, "y_mm": y}},
                                {"end": {"x_mm": x+1, "y_mm": y+1}}],
                   "fill": {"color": {"r": 30, "g": 40, "b": 50}}} for y in (2, 4)]
        made = await call("create_shapes_batch", {**state, "shapes": shapes, "return_ids": True})
        group = await call("group_shapes", {**target(made), "shape_ids": made["shape_ids"]})
        state = target(await call("name_shape", {**target(group), "shape_id": group["shape_id"], "name": name}))
    mark = await call("create_text", {**state, "x_mm": 3, "y_mm": 18, "text": "Source A"})
    state = target(mark)
    for number in ("B", "C", "D", "E"):
        page = await call("add_page", {**state, "width_mm": 40, "height_mm": 30, "name": "Page " + number})
        mark = await call("create_text", {**target(page), "x_mm": 3, "y_mm": 18, "text": "Source " + number})
        state = target(mark)
    return await call("save_as", {**state, "stem": "source-040"})


async def release_checks(session, documents, outcomes):
    async with session(True, outcomes) as call:
        health = await call("health", {})
        before = await documents(call)
        original = await fixture(call)
    path = Path(original["path"])
    fingerprint = digest(path)
    async with session(True, outcomes, extra=("--cdr-file", str(path))) as call:
        assert await documents(call) == before
        await call("open_template_copy", {"asset": "../source.cdr"}, "INVALID")
        assert (await call("list_assets", {}))["assets"]["local-cdr"] == ".cdr"
        opened = await call("open_template_copy", {"asset": "local-cdr"})
        state = target(await call("activate_page", {**target(opened), "page": 1}))
        tree_before = await call("document_tree", state)
        sort_args = {**state, "columns": 2, "x_mm": 2, "y_mm": 2,
                     "gap_x_mm": 2, "gap_y_mm": 2, "return_order": True}
        await call("sort_named_groups", {**sort_args, "x_mm": 39}, "BOUNDS")
        sorted_groups = await call("sort_named_groups", sort_args)
        assert sorted_groups["revision"] == state["revision"] + 1
        assert sorted_groups["sorted_count"] == 4 and sorted_groups["skipped_count"] == 1
        assert [x["name"] for x in sorted_groups["groups"]] == ["Аист", "Бор", "Ель", "Ёж"]
        state = target(sorted_groups)
        tree_after = await call("document_tree", state)
        by_id = lambda tree: {s["shape_id"]: s for s in tree["pages"][0]["shapes"]}
        first, second = by_id(tree_before), by_id(tree_after)
        assert first.keys() == second.keys()
        groups = [s for s in second.values() if s["type"] == 7]
        assert len(groups) == 4
        untouched = next(s["shape_id"] for s in first.values() if s["type"] == 6)
        assert first[untouched]["bounds_mm"] == second[untouched]["bounds_mm"]
        for item, xy in zip(sorted_groups["groups"], [(2, 2), (6, 2), (2, 7), (6, 7)]):
            sid = item["shape_id"]
            assert item["bounds_mm"] == [*xy, 2, 3] == second[sid]["bounds_mm"]
            assert first[sid]["bounds_mm"][2:] == second[sid]["bounds_mm"][2:]
            children = [s for s in second.values() if s["parent_id"] == sid]
            assert len(children) == 2 and all(s["type"] == 3 for s in children)

        args = {**state, "width_mm": 108, "height_mm": 108, "rows": 2, "columns": 2,
                "margin_x_mm": 8, "margin_y_mm": 8, "gap_x_mm": 4, "gap_y_mm": 4,
                "slots": [{"page": 2}, {"page": 1, "rotation_deg": 90}, None, {"page": 3},
                          {"page": 5, "rotation_deg": 180}, {"page": 4, "rotation_deg": 270}]}
        await call("impose_grid", {**args, "width_mm": 48}, "BOUNDS")
        await call("impose_grid", {**args, "slots": [{"page": 6}]}, "NOT_FOUND")
        result = await call("impose_grid", args)
        assert result["doc_id"] != opened["doc_id"] and result["revision"] == 0
        assert result["source_revision"] == state["revision"] and result["sheets"] == 2
        assert [p["source_page"] for p in result["placements"]] == [2, 1, 3, 5, 4]
        assert [p["slot"] for p in result["placements"]] == [1, 2, 4, 1, 2]
        cdr = await call("save_as", {**target(result), "stem": "imposed-040"})
        assert cdr["reopened"] and cdr["pages"] == 2 and cdr["size_mm"] == [108, 108]
        preflight = await call("preflight_document", {**target(cdr), "minimum_dpi": 120})
        pdf = await call("publish_pdf", {**target(cdr), "stem": "imposed-040", "profile": {
            "rgb_profile": preflight["rgb_profile"], "cmyk_profile": preflight["cmyk_profile"],
            "color_mode": "native", "minimum_dpi": 120, "bleed_mm": 0, "crop_marks": False,
            "text_as_curves": False, "embed_fonts": True}})
        pages = PdfReader(pdf["path"]).pages
        assert len(pages) == 2
        for page, labels in zip(pages, (("A", "B", "C"), ("D", "E"))):
            text = page.extract_text()
            assert sorted(label for label in "ABCDE" if f"Source {label}" in text) == list(labels)
            assert all(abs(float(v)*25.4/72-108) < 0.1 for v in (page.mediabox.width, page.mediabox.height))
        # Since 0.5.0, guarded source and sheet handles remain usable when
        # another document owned by the same service is active. The source
        # revision is unchanged by imposition; switching must not alter art.
        source_again = await call("document_tree", state)
        assert source_again["pages"] == tree_after["pages"]
        activated = await call("activate_page", state | {"page": 1})
        assert activated["doc_id"] == state["doc_id"]
        assert activated["revision"] == state["revision"] + 1
        sheet_again = await call("document_tree", target(pdf))
        assert sheet_again["doc_id"] == result["doc_id"] and len(sheet_again["pages"]) == 2
        assert digest(path) == fingerprint
    async with session(False, outcomes) as call:
        assert await documents(call) == before
    report = {"corel": health["version"], "source": str(path), "source_sha256": fingerprint,
              "closed_cdr": True, "source_unchanged": True, "groups": sorted_groups["groups"],
              "sheets": result["sheets"], "placements": result["placements"], "cdr": cdr["path"], "pdf": pdf["path"]}
    with (Path(cdr["path"]).parent / "release-040.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=True))
    return report


if __name__ == "__main__":
    from mcp_check import documents, session

    asyncio.run(release_checks(session, documents, {}))
