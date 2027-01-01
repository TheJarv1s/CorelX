"""Native v26 object editing, color conversion, arrowheads, effects, and page diff operations."""
from math import isclose
import re

from .cdr_edits import command_group
from .draw import bounds, check_size, items, same
from .editing import inside, shape_by_id
from .layout import row
from .model import Fault, PAGE_SHAPES
from .tree import walk
from .vectors import room

# Verified against CorelDRAW 2025 v26.2 VGCoreAuto.tlb
_GUIDE_TYPES = {
    "horizontal": 0,  # cdrHorizontalGuide
    "vertical": 1,    # cdrVerticalGuide
    "slanted": 2,     # cdrSlantedGuide
}

_EXTRUDE_TYPES = {
    "small_back": 0,      # cdrExtrudeSmallBack
    "small_front": 1,     # cdrExtrudeSmallFront
    "big_back": 2,        # cdrExtrudeBigBack
    "big_front": 3,       # cdrExtrudeBigFront
    "back_parallel": 4,   # cdrExtrudeBackParallel
    "front_parallel": 5,  # cdrExtrudeFrontParallel
}

_EFFECT_TYPES = {
    "blend": 0,          # cdrBlend
    "extrude": 1,        # cdrExtrude
    "envelope": 2,       # cdrEnvelope
    "text_on_path": 3,   # cdrTextOnPath
    "control_path": 4,   # cdrControlPath
    "drop_shadow": 5,    # cdrDropShadow
    "contour": 6,        # cdrContour
    "distortion": 7,     # cdrDistortion
    "perspective": 8,    # cdrPerspective
    "lens": 9,           # cdrLens
    "custom_effect": 10, # cdrCustomEffect
    "inner_shadow": 11,  # cdrInnerShadow
}
_EFFECT_NAMES = {v: k for k, v in _EFFECT_TYPES.items()}


def _parse_color_spec(app, spec):
    s = spec.strip()
    if s.lower().startswith("cmyk:"):
        raw_parts = s[5:].split(",")
        if len(raw_parts) != 4:
            raise Fault("INVALID", f"Invalid CMYK color spec: {spec}")
        try:
            parts = [int(p.strip()) for p in raw_parts]
        except ValueError:
            raise Fault("INVALID", f"Invalid CMYK color spec: {spec}") from None
        if any(not (0 <= v <= 100) for v in parts):
            raise Fault("INVALID", f"CMYK channels must be 0..100: {spec}")
        return app.CreateCMYKColor(*parts)
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", s)
    if m:
        h = m.group(1)
        return app.CreateRGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    raise Fault("INVALID", f"Color must be #RRGGBB or cmyk:C,M,Y,K (got {spec!r}).")


def _validate_color_spec(spec):
    s = spec.strip()
    if s.lower().startswith("cmyk:"):
        raw_parts = s[5:].split(",")
        if len(raw_parts) != 4:
            raise Fault("INVALID", f"Invalid CMYK color spec: {spec}")
        try:
            parts = [int(p.strip()) for p in raw_parts]
        except ValueError:
            raise Fault("INVALID", f"Invalid CMYK color spec: {spec}") from None
        if any(not (0 <= v <= 100) for v in parts):
            raise Fault("INVALID", f"CMYK channels must be 0..100: {spec}")
        return
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", s):
        raise Fault("INVALID", f"Color must be #RRGGBB or cmyk:C,M,Y,K (got {spec!r}).")


def _color_dict(c):
    ctype = int(c.Type)
    if ctype == 2:  # cdrColorCMYK
        vals = [int(c.CMYKCyan), int(c.CMYKMagenta), int(c.CMYKYellow), int(c.CMYKBlack)]
        return {
            "mode": "cmyk",
            "c": vals[0], "m": vals[1], "y": vals[2], "k": vals[3],
            "spec": f"cmyk:{vals[0]},{vals[1]},{vals[2]},{vals[3]}",
        }
    r, g, b = int(c.RGBRed), int(c.RGBGreen), int(c.RGBBlue)
    return {"mode": "rgb", "r": r, "g": g, "b": b, "hex": f"#{r:02X}{g:02X}{b:02X}"}


def _make_range(app, shapes):
    sr = app.CreateShapeRange()
    for sh in shapes:
        sr.Add(sh)
    return sr


def _check_editable_layer(layer):
    if layer.Master or layer.IsSpecialLayer or not layer.Editable or not layer.Visible:
        raise Fault("CONTEXT", "Target shape is on a master, special, hidden, or locked layer.")


def _find_page_shape(doc, sid, *, allow_locked=False, allow_blend=True):
    """Find a shape by StaticID on the active page, including inside groups."""
    if not allow_locked:
        try:
            return shape_by_id(doc, sid, allow_blend=allow_blend)
        except Fault as exc:
            if exc.code != "NOT_FOUND":
                raise
    page = doc.ActivePage
    for sh, cur_id, _kind, _parent, _rel in walk(page.Shapes):
        if cur_id == sid:
            _check_editable_layer(sh.Layer)
            if not allow_locked and sh.Locked:
                raise Fault("CONTEXT", f"Shape StaticID {sid} is locked.")
            return sh
    raise Fault("NOT_FOUND", f"Shape StaticID {sid} not found on active page.")


def _resolve_arrowhead(app, spec):
    """Resolve an arrowhead spec ('none'/0/'', 1-based index, or name) to (IVGArrowHead, expected_index)."""
    s = str(spec).strip()
    col = app.ArrowHeads
    if s.lower() in ("none", "0", ""):
        return col.Item(0), 0
    total = int(col.Count)
    if s.isdigit():
        idx = int(s)
        if 1 <= idx <= total:
            return col.Item(idx), idx
        raise Fault("NOT_FOUND", f"Arrowhead index {idx} out of range (1..{total}).")
    needle = s.casefold()
    for i in range(1, total + 1):
        ah = col.Item(i)
        try:
            if str(ah.Name).casefold() == needle:
                return ah, int(ah.Index)
        except Exception:
            pass
    raise Fault("NOT_FOUND", f"Unknown arrowhead '{spec}'. Call list_arrowheads first.")


def convert_colors(app, a):
    """Batch convert #RRGGBB or cmyk:C,M,Y,K color specs via CorelDRAW's color management engine."""
    for val in a.values:
        _validate_color_spec(val)
    results = []
    for val in a.values:
        col = _parse_color_spec(app, val)
        if a.target == "cmyk":
            if int(col.Type) != 2:
                col.ConvertToCMYK()
        else:
            if int(col.Type) != 5:
                col.ConvertToRGB()
        results.append({"input": val, "output": _color_dict(col)})
    return {"target": a.target, "count": len(results), "results": results}


def list_arrowheads(app, a):
    """List native CorelDRAW outline arrowhead presets with 1-based index and name."""
    col = app.ArrowHeads
    total = int(col.Count)
    rows = []
    for i in range(1, total + 1):
        ah = col.Item(i)
        name = ""
        try:
            name = str(ah.Name)
        except Exception:
            pass
        rows.append({"index": i, "name": name})
    if a.query:
        q = a.query.casefold()
        rows = [r for r in rows if q in r["name"].casefold()]
    return {"total": len(rows), "arrowheads": rows[a.offset:a.offset + a.limit]}


def _snapshot_page_semantic(doc):
    page = doc.ActivePage
    out = {}
    for sh, sid, kind, parent_id, relation in walk(page.Shapes):
        info = {
            "shape_id": sid,
            "type": kind,
            "name": str(sh.Name or ""),
            "layer": str(sh.Layer.Name),
            "parent_id": parent_id,
            "relation": relation,
            "bounds_mm": [round(v, 2) for v in bounds(page, sh)],
        }
        if kind == 6:
            try:
                info["text"] = str(sh.Text.Story.Text)
            except Exception:
                info["text"] = ""
        out[sid] = info
    return out


def diff_page(c, a):
    """Capture a full-tree semantic snapshot of the active page or diff added, removed, moved, and text-changed shapes."""
    cur = _snapshot_page_semantic(c.doc)
    page_idx = int(c.doc.ActivePage.Index)
    key = (c.doc_id, page_idx)
    store = c.page_snapshots
    if a.action == "snapshot" or key not in store:
        store[key] = cur
        return {"action": "snapshot", "page": page_idx, "shape_count": len(cur), "baseline_saved": True}
    prev = store[key]
    added = [cur[k] for k in sorted(cur.keys() - prev.keys())]
    removed = [prev[k] for k in sorted(prev.keys() - cur.keys())]
    moved_or_resized = []
    text_changed = []
    for k in sorted(cur.keys() & prev.keys()):
        if cur[k]["bounds_mm"] != prev[k]["bounds_mm"]:
            moved_or_resized.append({"shape_id": k, "before": prev[k]["bounds_mm"], "after": cur[k]["bounds_mm"]})
        if cur[k].get("text") != prev[k].get("text"):
            text_changed.append({"shape_id": k, "before": prev[k].get("text"), "after": cur[k].get("text")})
    if a.update_baseline:
        store[key] = cur
    return {
        "action": "diff",
        "page": page_idx,
        "added": added,
        "removed": removed,
        "moved_or_resized": moved_or_resized,
        "text_changed": text_changed,
    }


def delete_shape(c, a):
    """Delete one or more editable shapes by StaticID on the active page."""
    unique_ids = list(dict.fromkeys(a.shape_ids))
    targets = [(sid, _find_page_shape(c.doc, sid, allow_locked=False, allow_blend=True)) for sid in unique_ids]
    deleted = []
    with command_group(c.doc, "delete shape"):
        for sid, sh in targets:
            sh.Delete()
            deleted.append(sid)
    remaining = {cur_id for _, cur_id, *_ in walk(c.doc.ActivePage.Shapes)}
    still_present = [sid for sid in deleted if sid in remaining]
    if still_present:
        raise Fault("VERIFY", f"Shapes were not deleted: {still_present}.")
    return {"deleted_ids": deleted, "count": len(deleted)}


def delete_layer(c, a):
    """Delete a named user layer on the active page while preserving at least one visible editable user layer."""
    page = c.doc.ActivePage
    layers = list(items(page.Layers))
    user_layers = [l for l in layers if not l.IsSpecialLayer and not l.Master]
    if len(user_layers) <= 1:
        raise Fault("INVALID", "Cannot delete the last editable layer on the page.")
    target = next((l for l in user_layers if str(l.Name) == a.name), None)
    if target is None:
        raise Fault("NOT_FOUND", f"Layer not found: {a.name}")
    fallback = None
    if same(c.doc.ActiveLayer, target):
        fallback = next(
            (l for l in user_layers if not same(l, target) and l.Visible and l.Editable),
            None,
        )
        if fallback is None:
            raise Fault("CONTEXT", "Activate another visible editable layer before deleting this layer.")
    count = int(target.Shapes.Count)
    with command_group(c.doc, "delete layer"):
        if fallback is not None:
            fallback.Activate()
        target.Delete()
    remaining = [str(l.Name) for l in items(page.Layers) if not l.IsSpecialLayer and not l.Master]
    if a.name in remaining:
        raise Fault("VERIFY", f"Layer '{a.name}' still exists after delete.")
    return {"deleted_layer": a.name, "removed_shapes": count, "active_layer": str(c.doc.ActiveLayer.Name)}


def delete_page(c, a):
    """Delete a 1-based page index while preserving the last remaining page."""
    total = int(c.doc.Pages.Count)
    if total <= 1:
        raise Fault("INVALID", "Cannot delete the only page in the document.")
    if a.page_index > total:
        raise Fault("NOT_FOUND", f"Page {a.page_index} does not exist (1..{total}).")
    page = c.doc.Pages.Item(a.page_index)
    name = str(page.Name)
    with command_group(c.doc, "delete page"):
        page.Delete()
    after = int(c.doc.Pages.Count)
    if after != total - 1:
        raise Fault("VERIFY", f"Expected {total - 1} pages after delete, got {after}.")
    return {"deleted_page": a.page_index, "name": name, "remaining_pages": after}


def delete_guides(c, a):
    """Delete all, horizontal, vertical, or slanted guide lines on the active page."""
    page = c.doc.ActivePage
    gl = page.GuidesLayer
    all_guides = list(items(gl.Shapes))
    want_type = None if a.scope == "all" else _GUIDE_TYPES[a.scope]
    to_delete = []
    for sh in all_guides:
        try:
            gtype = int(sh.Guide.Type)
        except Exception:
            gtype = -1
        if want_type is None or gtype == want_type:
            to_delete.append(sh)
    expected_remaining = len(all_guides) - len(to_delete)
    if to_delete:
        with command_group(c.doc, "delete guides"):
            for sh in to_delete:
                sh.Delete()
    remaining = int(gl.Shapes.Count)
    if remaining != expected_remaining:
        raise Fault("VERIFY", f"Expected {expected_remaining} guides remaining, got {remaining}.")
    return {"scope": a.scope, "removed": len(to_delete), "remaining": remaining}


def set_locked(c, a):
    """Lock or unlock one or more shapes by StaticID on the active page."""
    unique_ids = list(dict.fromkeys(a.shape_ids))
    targets = [(sid, _find_page_shape(c.doc, sid, allow_locked=True, allow_blend=True)) for sid in unique_ids]
    changed = []
    with command_group(c.doc, "set locked"):
        for sid, sh in targets:
            sh.Locked = bool(a.locked)
            if bool(sh.Locked) != bool(a.locked):
                raise Fault("VERIFY", f"Corel did not update Locked state for shape {sid}.")
            changed.append(sid)
    return {"locked": bool(a.locked), "shape_ids": changed, "count": len(changed)}


def select_shapes(c, a):
    """Get, set, clear, or select all editable top-level shapes on the active page in the CorelDRAW UI."""
    page = c.doc.ActivePage
    targets = None
    if a.action == "set":
        if not a.shape_ids:
            raise Fault("INVALID", "action='set' requires non-empty shape_ids.")
        unique_ids = list(dict.fromkeys(a.shape_ids))
        targets = [_find_page_shape(c.doc, sid, allow_locked=False, allow_blend=True) for sid in unique_ids]
    if a.action == "clear":
        c.doc.ClearSelection()
    elif a.action == "all":
        shapes = [
            s for s in items(page.Shapes)
            if not s.Locked and not s.Layer.Master and not s.Layer.IsSpecialLayer
            and s.Layer.Editable and s.Layer.Visible
        ]
        if shapes:
            _make_range(c.app, shapes).CreateSelection()
        else:
            c.doc.ClearSelection()
    elif a.action == "set":
        _make_range(c.app, targets).CreateSelection()
    sel = c.app.ActiveSelectionRange
    ids = [int(s.StaticID) for s in items(sel)]
    return {"action": a.action, "selected_count": len(ids), "shape_ids": ids}


def zoom_view(c, a):
    """Zoom or fit the CorelDRAW viewport to page, all_objects, selection, or an explicit percent."""
    if a.target == "percent" and a.percent is None:
        raise Fault("INVALID", "target='percent' requires percent.")
    if a.target == "selection" and not int(c.app.ActiveSelectionRange.Count):
        raise Fault("INVALID", "No active selection in CorelDRAW for target='selection'.")
    view = c.doc.ActiveWindow.ActiveView
    if a.target == "page":
        view.ToFitPage()
    elif a.target == "all_objects":
        view.ToFitAllObjects()
    elif a.target == "selection":
        view.ToFitSelection()
    elif a.target == "percent":
        view.Zoom = float(a.percent)
        if not isclose(float(view.Zoom), float(a.percent), rel_tol=0.02, abs_tol=0.5):
            raise Fault("VERIFY", f"Corel returned zoom {float(view.Zoom):.2f}% instead of {a.percent}%.")
    return {"target": a.target, "zoom_percent": round(float(view.Zoom), 2)}


def replace_text(c, a):
    """Find and replace text across the active page or entire document (including groups), preserving inline formatting via IVGText.Replace."""
    pages = list(items(c.doc.Pages)) if a.all_pages else [c.doc.ActivePage]
    candidates = []
    for p in pages:
        for sh, sid, kind, _parent, _rel in walk(p.Shapes):
            if kind != 6 or sh.Locked:
                continue
            layer = sh.Layer
            if layer.Master or layer.IsSpecialLayer or not layer.Editable or not layer.Visible:
                continue
            txt = str(sh.Text.Story.Text)
            hits = txt.count(a.find) if a.case_sensitive else txt.casefold().count(a.find.casefold())
            if hits > 0:
                candidates.append((int(p.Index), sid, sh, hits, txt))
    total_hits = 0
    touched = []
    if candidates:
        with command_group(c.doc, "replace text"):
            for p_idx, sid, sh, hits, before_txt in candidates:
                # IVGText.Replace uses 1-based StartIndex and preserves inline formatting on untouched ranges.
                sh.Text.Replace(a.find, a.replacement, bool(a.case_sensitive), 1, True)
                after_txt = str(sh.Text.Story.Text)
                if a.case_sensitive:
                    expected = before_txt.replace(a.find, a.replacement)
                else:
                    expected = re.sub(re.escape(a.find), lambda _m: a.replacement, before_txt, flags=re.IGNORECASE)
                if after_txt != expected:
                    raise Fault("VERIFY", f"Corel returned unexpected text after replace on shape {sid}.")
                total_hits += hits
                touched.append({"page": p_idx, "shape_id": sid, "hits": hits})
    return {"find": a.find, "replacement": a.replacement, "replacements": total_hits, "shapes": touched}


def copy_to_page(c, a):
    """Copy editable shapes to another page and optional layer while preserving page-relative mm coordinates."""
    total_pages = int(c.doc.Pages.Count)
    if a.from_page > total_pages or a.to_page > total_pages:
        raise Fault("NOT_FOUND", f"Page index out of range (1..{total_pages}).")
    src_page = c.doc.Pages.Item(a.from_page)
    dst_page = c.doc.Pages.Item(a.to_page)
    if a.to_layer:
        matches = [
            l for l in items(dst_page.Layers)
            if not l.Master and not l.IsSpecialLayer and str(l.Name) == a.to_layer
        ]
        if not matches:
            raise Fault("NOT_FOUND", f"Target layer not found on page {a.to_page}: {a.to_layer}")
        dst_layer = matches[0]
    else:
        dst_layer = dst_page.ActiveLayer
    _check_editable_layer(dst_layer)
    unique_ids = list(dict.fromkeys(a.shape_ids))
    room(dst_page, len(unique_ids))

    orig_page_idx = int(c.doc.ActivePage.Index)
    src_page.Activate()
    try:
        sources = []
        for sid in unique_ids:
            sh = _find_page_shape(c.doc, sid, allow_locked=False, allow_blend=True)
            bx, by, bw, bh = bounds(src_page, sh)
            inside(dst_page, bx, by, bw, bh)
            sources.append((sid, sh, (bx, by, bw, bh)))
    except Exception:
        c.doc.Pages.Item(orig_page_idx).Activate()
        raise

    copied = []
    with command_group(c.doc, "copy to page"):
        for sid, sh, expected_box in sources:
            bx, by, _bw, _bh = expected_box
            dup = sh.Duplicate(0.0, 0.0)
            dup.MoveToLayer(dst_layer)
            dup.LeftX = float(dst_page.LeftX) + bx
            dup.TopY = float(dst_page.TopY) - by
            actual_box = bounds(dst_page, dup)
            check_size(actual_box, expected_box)
            copied.append({"source_id": sid, "new_id": int(dup.StaticID), "bounds_mm": list(actual_box)})
        dst_page.Activate()
    return {
        "from_page": a.from_page,
        "to_page": a.to_page,
        "to_layer": str(dst_layer.Name),
        "copied": copied,
    }


def set_outline_arrow(c, a):
    """Apply or remove native CorelDRAW start and/or end arrowheads on an editable shape's outline."""
    if a.start_arrow is None and a.end_arrow is None:
        raise Fault("INVALID", "Provide at least one of start_arrow or end_arrow.")
    sh = _find_page_shape(c.doc, a.shape_id, allow_locked=False, allow_blend=True)
    start_resolved = _resolve_arrowhead(c.app, a.start_arrow) if a.start_arrow is not None else None
    end_resolved = _resolve_arrowhead(c.app, a.end_arrow) if a.end_arrow is not None else None
    need_outline = (
        (start_resolved is not None and start_resolved[1] != 0)
        or (end_resolved is not None and end_resolved[1] != 0)
    )
    outline = sh.Outline
    with command_group(c.doc, "set outline arrow"):
        if int(outline.Type) == 0 and need_outline:
            outline.Type = 1
            outline.Width = 0.5
        if start_resolved is not None:
            outline.StartArrow = start_resolved[0]
            if int(outline.StartArrow.Index) != start_resolved[1]:
                raise Fault("VERIFY", f"Corel returned StartArrow index {int(outline.StartArrow.Index)} instead of {start_resolved[1]}.")
        if end_resolved is not None:
            outline.EndArrow = end_resolved[0]
            if int(outline.EndArrow.Index) != end_resolved[1]:
                raise Fault("VERIFY", f"Corel returned EndArrow index {int(outline.EndArrow.Index)} instead of {end_resolved[1]}.")
    return {
        **row(c.doc.ActivePage, sh),
        "start_arrow_index": int(outline.StartArrow.Index),
        "end_arrow_index": int(outline.EndArrow.Index),
    }


def copy_properties(c, a):
    """Copy fill, outline, and/or text properties from one source shape onto target shapes."""
    mask = 0
    if a.outline:
        mask |= 3  # cdrCopyOutlineColor (1) | cdrCopyOutlinePen (2)
    if a.fill:
        mask |= 4  # cdrCopyFill
    if a.text:
        mask |= 8  # cdrCopyTextAttrs
    if mask == 0:
        raise Fault("INVALID", "Enable at least one of fill, outline, or text.")
    src = _find_page_shape(c.doc, a.source_id, allow_locked=True, allow_blend=True)
    unique_targets = list(dict.fromkeys(a.target_ids))
    targets = [(tid, _find_page_shape(c.doc, tid, allow_locked=False, allow_blend=True)) for tid in unique_targets]
    copied = []
    with command_group(c.doc, "copy properties"):
        for tid, dst in targets:
            dst.CopyPropertiesFrom(src, mask)
            copied.append(tid)
    return {"source_id": a.source_id, "target_ids": copied, "mask": mask}


def place_text_inside(c, a):
    """Place editable paragraph text inside a closed vector container shape."""
    if a.text_id == a.container_id:
        raise Fault("INVALID", "text_id and container_id must refer to different shapes.")
    text_sh = _find_page_shape(c.doc, a.text_id, allow_locked=False, allow_blend=False)
    container = _find_page_shape(c.doc, a.container_id, allow_locked=False, allow_blend=False)
    if int(text_sh.Type) != 6:
        raise Fault("SHAPE_TYPE", "text_id must be a text shape.")
    if int(container.Type) not in {1, 2, 3, 4}:
        raise Fault("SHAPE_TYPE", "container_id must be a closed vector shape (rectangle, ellipse, curve, or polygon).")
    if int(container.Type) == 3 and not bool(container.Curve.Closed):
        raise Fault("SHAPE_TYPE", "container_id curve must be closed.")
    container_id = int(container.StaticID)
    with command_group(c.doc, "place text inside"):
        if bool(text_sh.Text.IsArtisticText):
            text_sh.Text.ConvertToParagraph()
            text_sh = _find_page_shape(c.doc, a.text_id, allow_locked=False, allow_blend=False)
        res = container.PlaceTextInside(text_sh)
        if res is None or not bool(res.Text.Frame.IsInsideContainer):
            raise Fault("VERIFY", "Corel did not place the text inside the container.")
    new_id = int(res.StaticID)
    return {
        **row(c.doc.ActivePage, res),
        "container_id": container_id,
        "text_id": new_id,
        "placed": True,
    }


def clone_shape(c, a):
    """Create a linked clone of an editable shape offset by (offset_x_mm, offset_y_mm) on the active page."""
    page = c.doc.ActivePage
    src = _find_page_shape(c.doc, a.shape_id, allow_locked=False, allow_blend=True)
    room(page, 1)
    bx, by, bw, bh = bounds(page, src)
    expected = (bx + float(a.offset_x_mm), by + float(a.offset_y_mm), bw, bh)
    inside(page, *expected)
    with command_group(c.doc, "clone shape"):
        cl = src.Clone(float(a.offset_x_mm), -float(a.offset_y_mm))
        if cl is None or int(cl.StaticID) == int(src.StaticID):
            raise Fault("VERIFY", "Corel did not create an independent linked clone.")
        actual = bounds(page, cl)
        check_size(actual, expected)
    return {
        **row(page, cl),
        "source_id": int(src.StaticID),
        "clone_id": int(cl.StaticID),
    }


def extrude_shape(c, a):
    """Apply a native 3D extrude effect with configurable type, depth, vanishing point, and optional bevel."""
    page = c.doc.ActivePage
    sh = _find_page_shape(c.doc, a.shape_id, allow_locked=False, allow_blend=False)
    kind = int(sh.Type)
    if kind not in {1, 2, 3, 4, 6} or (kind == 6 and not bool(sh.Text.IsArtisticText)):
        raise Fault("SHAPE_TYPE", "Select a vector shape or artistic text for extrude_shape.")
    room(page, 1)
    etype = _EXTRUDE_TYPES[a.extrude_type]
    vp_x = float(page.LeftX) + float(a.vp_x_mm)
    vp_y = float(page.TopY) - float(a.vp_y_mm)
    with command_group(c.doc, "extrude shape"):
        # cdrVPLockedToShape = 0
        eff = sh.CreateExtrude(
            etype, 0, vp_x, vp_y, float(a.depth), 0, None, None,
            float(a.bevel_depth_mm), 45, None, False,
        )
        has_extrude = eff is not None and any(int(e.Type) == 1 for e in items(sh.Effects))
        if not has_extrude:
            raise Fault("VERIFY", "Corel did not create a native extrude effect.")
    return {
        **row(page, sh),
        "extrude_type": a.extrude_type,
        "depth": float(a.depth),
        "bevel_depth_mm": float(a.bevel_depth_mm),
        "applied": True,
    }


def distort_shape(c, a):
    """Apply a native push/pull, twister, or zipper distortion effect to an editable shape."""
    page = c.doc.ActivePage
    sh = _find_page_shape(c.doc, a.shape_id, allow_locked=False, allow_blend=False)
    kind = int(sh.Type)
    if kind not in {1, 2, 3, 4, 6} or (kind == 6 and not bool(sh.Text.IsArtisticText)):
        raise Fault("SHAPE_TYPE", "Select a vector shape or artistic text for distort_shape.")
    ox = float(sh.CenterX)
    oy = float(sh.CenterY)
    with command_group(c.doc, "distort shape"):
        if a.distort_type == "push_pull":
            sh.CreatePushPullDistortion(ox, oy, int(a.amplitude))
        elif a.distort_type == "twister":
            sh.CreateTwisterDistortion(ox, oy, float(a.angle_deg))
        else:
            sh.CreateZipperDistortion(ox, oy, int(a.amplitude), int(a.frequency), False, False, False)
        if not any(int(e.Type) == 7 for e in items(sh.Effects)):
            raise Fault("VERIFY", "Corel did not attach a native distortion effect.")
    return {
        **row(page, sh),
        "distort_type": a.distort_type,
        "applied": True,
    }


def clear_effect(c, a):
    """Clear a specific or all interactive effects on an editable shape, or separate effects into independent objects."""
    sh = _find_page_shape(c.doc, a.shape_id, allow_locked=False, allow_blend=True)
    current = list(items(sh.Effects))
    want_type = None if a.effect == "all" else _EFFECT_TYPES[a.effect]
    matching = [e for e in current if want_type is None or int(e.Type) == want_type]
    if not matching:
        if want_type is not None:
            raise Fault("NOT_FOUND", f"Shape {a.shape_id} has no '{a.effect}' effect.")
        return {
            "shape_id": int(sh.StaticID),
            "action": "separate" if a.separate else "clear",
            "effect": a.effect,
            "cleared_count": 0,
            "remaining_effects": 0,
        }
    separated_ids = []
    removed_types = [_EFFECT_NAMES.get(int(e.Type), str(int(e.Type))) for e in matching]
    with command_group(c.doc, "clear effect"):
        for eff in reversed(matching):
            if a.separate:
                sr = eff.Separate()
                if sr is not None and hasattr(sr, "Count"):
                    separated_ids.extend(int(s.StaticID) for s in items(sr))
            else:
                eff.Clear()
    remaining = list(items(sh.Effects))
    still_matching = [e for e in remaining if want_type is None or int(e.Type) == want_type]
    if still_matching:
        raise Fault("VERIFY", f"Corel did not remove requested effect '{a.effect}' on shape {a.shape_id}.")
    out = {
        "shape_id": int(sh.StaticID),
        "action": "separate" if a.separate else "clear",
        "effect": a.effect,
        "cleared_count": len(matching),
        "cleared_effects": removed_types,
        "remaining_effects": len(remaining),
    }
    if a.separate:
        out["separated_ids"] = separated_ids
    return out


HANDLERS = {
    fn.__name__: fn for fn in (
        diff_page,
        delete_shape,
        delete_layer,
        delete_page,
        delete_guides,
        set_locked,
        select_shapes,
        zoom_view,
        replace_text,
        copy_to_page,
        set_outline_arrow,
        copy_properties,
        place_text_inside,
        clone_shape,
        extrude_shape,
        distort_shape,
        clear_effect,
    )
}
