"""Read-only, bounded diagnostics on a registered CorelDRAW working copy.

All coordinates and lengths use the owned document's mm coordinate system.
These functions never activate pages, alter selection, follow bitmap links, or
modify the document. Service.execute applies its normal ownership/revision guard.
"""
from .model import (Fault, PAGE_SHAPES, DiagnosticScope, PageExtents, LayerScope, TextFlow, BitmapLinks,
                    CurveMetrics, ShapeRules, Size, Kind)

def pages(doc, a):
    if a.page is not None:
        if a.page > doc.Pages.Count:
            raise Fault("NOT_FOUND", "Page not found.")
        yield doc.Pages.Item(a.page)
    else:
        if doc.Pages.Count > 12:
            raise Fault("LIMIT", "Document exceeds the 12-page diagnostic budget.")
        for i in range(1, doc.Pages.Count + 1):
            yield doc.Pages.Item(i)


def paginate(values, a, describe=lambda v: v):
    result, total = [], 0
    for value in values:
        if a.offset <= total < a.offset + a.limit:
            result.append(describe(value))
        total += 1
    return {"items": result, "total": total, "offset": a.offset, "limit": a.limit}


def bounds(page, s):
    return [s.LeftX - page.LeftX, page.TopY - s.TopY, s.SizeWidth, s.SizeHeight]


def union(boxes):
    if not boxes:
        return None
    x = min(b[0] for b in boxes)
    y = min(b[1] for b in boxes)
    return [x, y, max(b[0] + b[2] for b in boxes) - x, max(b[1] + b[3] for b in boxes) - y]


def overflow(box, w, h, bleed=0):
    if box is None:
        return dict.fromkeys(("left", "top", "right", "bottom"), 0.0)
    x, y, bw, bh = box
    return {"left": max(0., -x - bleed), "top": max(0., -y - bleed),
            "right": max(0., x + bw - w - bleed), "bottom": max(0., y + bh - h - bleed)}


def page_extent(page, include_nonprintable=False):
    """Compute local page artwork bounds without activating pages or skewing MasterPage coordinates.

    Printable extents include only visible top-level objects on visible,
    printable local non-special layers (matching preflight_document).
    When include_nonprintable is True, hidden and non-printable local
    non-special layers are included as well.
    """
    layer_count = page.Layers.Count
    if layer_count > 32:
        raise Fault("LIMIT", "Page exceeds the layer budget.")
    if layer_count:
        boxes, scanned = [], 0
        for i in range(1, layer_count + 1):
            layer = page.Layers.Item(i)
            if layer.Master or layer.IsSpecialLayer:
                continue
            if not include_nonprintable and (not layer.Visible or not layer.Printable):
                continue
            count = layer.Shapes.Count
            scanned += count
            if scanned > PAGE_SHAPES:
                raise Fault("LIMIT", "Page exceeds the shape budget.")
            for j in range(1, count + 1):
                s = layer.Shapes.Item(j)
                if not include_nonprintable and not s.Visible:
                    continue
                boxes.append(bounds(page, s))
        box = union(boxes)
    else:
        rect = page.GetObjectsBoundingBox(False, include_nonprintable)
        if rect is None or (rect.IsEmpty and rect.Width == 0 and rect.Height == 0):
            box = None
        else:
            box = [rect.Left - page.LeftX, page.TopY - rect.Top, rect.Width, rect.Height]
    w, h, bleed = page.SizeWidth, page.SizeHeight, page.Bleed
    return {"page": page.Index, "name": page.Name, "size_mm": [w, h],
            "bleed_mm": bleed, "bounds_mm": box, "include_nonprintable": include_nonprintable,
            "outside_trim_mm": overflow(box, w, h),
            "outside_bleed_mm": overflow(box, w, h, bleed)}


def inspect_page_extents(c, a):
    """Report Corel's native page artwork bounds and overflow on each trim/bleed edge. Coordinates in mm from page top left."""
    return paginate(pages(c.doc, a), a, lambda p: page_extent(p, a.include_nonprintable))


def inspect_layers(c, a):
    """List local and master/special layers, printability, visibility, editability and shape counts, without changing active page."""
    def rows():
        for p in pages(c.doc, a):
            yield from layer_rows(p, p.Index)
        if a.include_master and a.page is None:
            yield from layer_rows(c.doc.MasterPage, 0)
    return paginate(rows(), a)


def layer_rows(page, page_index):
    if page.Layers.Count > 32:
        raise Fault("LIMIT", "Page exceeds the layer budget.")
    for i in range(1, page.Layers.Count + 1):
        layer = page.Layers.Item(i)
        yield {"page": page_index, "index": i, "name": layer.Name, "master": bool(layer.Master),
               "special": bool(layer.IsSpecialLayer), "visible": bool(layer.Visible),
               "printable": bool(layer.Printable), "editable": bool(layer.Editable),
               "locked": not bool(layer.Editable), "top_level_shapes": layer.Shapes.Count}


def shape_records(c, a):
    # Lazy import avoids a model -> diagnostics -> draw/tree -> model cycle.
    from .tree import walk
    for page in pages(c.doc, a):
        for shape, sid, kind, parent, relation in walk(page.Shapes):
            yield page, shape, sid, kind, parent, relation


def ref(record):
    page, shape, sid, kind, parent, relation = record
    return {"page": page.Index, "shape_id": sid, "type": kind, "name": shape.Name,
            "layer": shape.Layer.Name, "parent_id": parent, "relation": relation}


def frame_ref(frame):
    if frame is None:
        return None
    shape = frame.FrameShape
    if shape is None:
        return None
    return {"page": shape.Page.Index, "shape_id": shape.StaticID}


def text_flow_row(record):
    shape = record[1]
    text = shape.Text
    artistic = bool(text.IsArtisticText)
    data = {**ref(record), "artistic": artistic, "story_characters": text.Story.Length}
    if artistic:
        return dict(data, frame_index=None, frame_count=0, previous=None, next=None,
                    frame_characters=None, story_overflow=False, overflow=False)
    frame = text.Frame
    previous, next_frame = frame.Previous, frame.Next
    story_overflow = bool(text.Overflow)
    visible = frame.Range
    return dict(data, frame_index=frame.Index, frame_count=text.Frames.Count,
                previous=frame_ref(previous), next=frame_ref(next_frame),
                frame_characters=visible.Length if visible is not None else 0,
                story_overflow=story_overflow, overflow=story_overflow and next_frame is None)


def inspect_text_flow(c, a):
    """Read text-frame links, page/shape IDs, character counts and terminal overflow. Use overflow_only to page through overflowing frames."""
    def rows():
        for record in shape_records(c, a):
            if record[3] == 6:
                row = text_flow_row(record)
                if not a.overflow_only or row["overflow"]:
                    yield row
    result = paginate(rows(), a)
    result["overflow_frames"] = [{"page": row["page"], "shape_id": row["shape_id"]}
                                 for row in result["items"] if row["overflow"]]
    return result


def powerclip_row(record):
    page, shape, _, _, _, _ = record
    clip = shape.PowerClip
    if clip.Shapes.Count > 5000:
        raise Fault("LIMIT", "PowerClip exceeds the shape budget.")
    boxes, children = [], []
    for i in range(1, clip.Shapes.Count + 1):
        member = clip.Shapes.Item(i)
        box = bounds(page, member)
        boxes.append(box)
        if i <= 100:
            children.append({"shape_id": member.StaticID, "type": member.Type, "bounds_mm": box})
    return {**ref(record), "contents_locked": bool(clip.ContentsLocked),
            "container_bounds_mm": bounds(page, shape), "content_bounds_mm": union(boxes),
            "children_count": clip.Shapes.Count, "children": children,
            "children_truncated": clip.Shapes.Count > len(children)}


def inspect_powerclips(c, a):
    """List nested PowerClip containers and lock state; report immediate child IDs/bounds (first 100) and full immediate-content extent."""
    return paginate((r for r in shape_records(c, a) if r[1].PowerClip is not None), a, powerclip_row)


def color_info(color):
    data = {"corel_color_type": color.Type, "spot": bool(color.IsSpot)}
    if data["spot"]:
        data.update(spot_name=color.SpotColorName, spot_id=color.SpotColorID, tint_percent=color.Tint)
    else:
        if color.Type == 5:
            data["components"] = dict(r=color.RGBRed, g=color.RGBGreen, b=color.RGBBlue)
        elif color.Type == 2:
            data["components"] = dict(c=color.CMYKCyan, m=color.CMYKMagenta, y=color.CMYKYellow, k=color.CMYKBlack)
    return data


def color_row(record):
    # The v26 method returns SAFEARRAY(IVGColor*), with MaxBitmapColors=0.
    # Avoid scanning raster pixels, and avoid re-reading aggregate group colors.
    raw = record[1].GetColors(0)
    colors = [] if raw is None else list(raw)
    if len(colors) > 1024:
        raise Fault("LIMIT", "Shape exceeds the native color result budget.")
    return {**ref(record), "colors": [color_info(color) for color in colors]}


def inspect_color_usage(c, a):
    """Report Corel's native colors per vector/text/symbol object, with RGB/CMYK components and spot names/tints. Excludes bitmap pixel colors."""
    return paginate((r for r in shape_records(c, a) if r[3] in {1, 2, 3, 4, 6, 23}), a, color_row)


def bitmap_row(record, minimum_dpi):
    page, shape, *_ = record
    bitmap = shape.Bitmap
    linked = bool(bitmap.ExternallyLinked)
    dpi = [bitmap.ResolutionX, bitmap.ResolutionY]
    return {**ref(record), "bounds_mm": bounds(page, shape), "externally_linked": linked,
            "link_name": bitmap.LinkFileName if linked else None, "pixels": [bitmap.SizeWidth, bitmap.SizeHeight],
            "dpi": dpi, "mode": bitmap.Mode, "below_minimum_dpi": min(dpi) < minimum_dpi}


def inspect_bitmap_links(c, a):
    """List bitmap link metadata, original/current stored pixel dimensions and effective native DPI, without opening any external source."""
    result = paginate((r for r in shape_records(c, a) if r[3] == 5), a,
                      lambda r: bitmap_row(r, a.minimum_dpi))
    result["minimum_dpi"] = a.minimum_dpi
    return result


def curve_row(record, a):
    s = record[1]
    curve = s.Curve
    closed = bool(curve.Closed)
    paths = curve.SubPaths
    rows = []
    for i in range(a.subpaths_offset + 1, min(paths.Count, a.subpaths_offset + a.subpaths_limit) + 1):
        path = paths.Item(i)
        isclosed = bool(path.Closed)
        rows.append({"subpath": i, "length_mm": path.Length, "closed": isclosed,
                     "area_mm2": path.Area if isclosed else None,
                     "clockwise": bool(path.IsClockwise) if isclosed else None, "nodes": path.Nodes.Count})
    return {**ref(record), "closed": closed, "length_mm": curve.Length,
            "area_mm2": curve.Area if closed else None, "subpaths_count": paths.Count,
            "subpaths": rows, "subpaths_offset": a.subpaths_offset, "subpaths_limit": a.subpaths_limit}


def inspect_curve_metrics(c, a):
    """Read native curve length, closed area and each subpath's length/direction/node count. Open curves have no enclosed area or winding direction."""
    result = paginate((r for r in shape_records(c, a)
                       if r[3] == 3 and (a.shape_id is None or r[2] == a.shape_id)),
                      a, lambda r: curve_row(r, a))
    if a.shape_id is not None and not result["total"]:
        raise Fault("NOT_FOUND", "Curve shape ID not present in the requested page scope.")
    return result


def find_shapes_by_rules(c, a):
    """Filter owned shapes by Corel type, layer, effective visibility/lock and mm size ranges. All predicates are ANDed; groups/PowerClips traversed by default."""
    def rows():
        effective = {}
        for record in shape_records(c, a):
            page, shape, sid, kind, parent, relation = record
            key = page.Index, sid
            visible, locked = effective.get((page.Index, parent), (True, False))
            layer = shape.Layer
            own_visible, own_locked = bool(shape.Visible), bool(shape.Locked)
            visible = visible and own_visible and bool(layer.Visible)
            locked = locked or own_locked or not bool(layer.Editable)
            effective[key] = visible, locked
            if not a.recursive and parent is not None:
                continue
            if a.kinds is not None and kind not in a.kinds:
                continue
            if a.layer_name is not None and layer.Name != a.layer_name:
                continue
            if a.visible is not None and visible != a.visible:
                continue
            if a.locked is not None and locked != a.locked:
                continue
            w, h = shape.SizeWidth, shape.SizeHeight
            if any(v is not None and not ok for v, ok in (
                    (a.min_width_mm, a.min_width_mm is None or w >= a.min_width_mm),
                    (a.max_width_mm, a.max_width_mm is None or w <= a.max_width_mm),
                    (a.min_height_mm, a.min_height_mm is None or h >= a.min_height_mm),
                    (a.max_height_mm, a.max_height_mm is None or h <= a.max_height_mm))):
                continue
            yield record, visible, locked, own_visible, own_locked

    def describe(match):
        record, visible, locked, own_visible, own_locked = match
        return {**ref(record), "bounds_mm": bounds(*record[:2]),
                "visible": visible, "locked": locked,
                "object_visible": own_visible, "object_locked": own_locked}
    return paginate(rows(), a, describe)


HANDLERS = {fn.__name__: fn for fn in (
    inspect_page_extents, inspect_layers, inspect_text_flow, inspect_powerclips,
    inspect_color_usage, inspect_bitmap_links, inspect_curve_metrics, find_shapes_by_rules
)}
MODELS = dict(zip(HANDLERS, (PageExtents, LayerScope, TextFlow, DiagnosticScope,
                            DiagnosticScope, BitmapLinks, CurveMetrics, ShapeRules)))
