"""Layout and artwork commands for explicitly owned scratch pages."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from PIL import Image, ImageOps

from .draw import MM, bounds, items, check_size, preview_size, same, find_top_level
from .editing import blend_info, inside, native_color, place, color_values
from .model import Fault, PAGE_SHAPES
from .tree import walk


def shape(doc, sid, kinds=None):
    s = find_top_level(doc.ActivePage, sid)
    if s is None:
        raise Fault("NOT_FOUND", "Top-level shape is absent from the current page.")
    layer = s.Layer
    if layer.Master or layer.IsSpecialLayer or not layer.Visible or not layer.Editable or s.Locked:
        raise Fault("CONTEXT", "Shape is locked or outside an editable test layer.")
    if kinds and s.Type not in kinds:
        raise Fault("SHAPE_TYPE", "Unsupported shape type for this operation.")
    return s


def row(p, s, *, sid=None, kind=None, origin=None):
    if origin is None:
        origin = p.LeftX, p.TopY
    data = {"shape_id": s.StaticID if sid is None else sid, "type": s.Type if kind is None else kind,
            "name": s.Name, "layer": s.Layer.Name,
            "bounds_mm": (s.LeftX - origin[0], origin[1] - s.TopY, s.SizeWidth, s.SizeHeight)}
    if data["type"] == 9:
        g = s.Guide
        if g.Type in (0, 1):
            vertical = g.Type == 1
            data.update(orientation="vertical" if vertical else "horizontal",
                        position_mm=g.Point1X - p.LeftX if vertical else p.TopY - g.Point1Y,
                        printable=bool(s.Layer.Printable))
    if data["type"] == 23:
        definition = s.Symbol.Definition
        data.update(symbol=definition.Name, instance_count=definition.InstanceCount,
                    local=not (definition.Linked or definition.HasLinks))
    if data["type"] == 10:
        data.update(blend_info(s))
    return data


def mirror_shape(c, a):
    """Mirror an editable top-level object in its current bounding box. Horizontal swaps left and right."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 5, 6, 7})
    page = c.doc.ActivePage
    before = bounds(page, s)
    inside(page, *before)
    s.Flip({"horizontal": 1, "vertical": 2, "both": 3}[a.axis])
    place(page, s, *before[:2])
    check_size(bounds(page, s), before)
    return row(page, s)


def set_rectangle_corners(c, a):
    """Apply one radius in mm and a round, scallop or chamfer style to all four corners of a native rectangle."""
    s = shape(c.doc, a.shape_id, {1})
    style = {"round": 0, "scallop": 1, "chamfer": 2}[a.style]
    selection = items(c.doc.SelectionRange)
    try:
        # v26.2 radius properties read zero on an unselected rounded rectangle.
        s.CreateSelection()
        selected = c.doc.SelectionRange
        if selected.Count != 1 or selected.Item(1).StaticID != a.shape_id:
            raise Fault("CONTEXT", "Could not isolate requested rectangle.")
        rect = s.Rectangle
        if a.radius_mm > rect.MaxRadius:
            raise Fault("GEOMETRY", "Radius exceeds this rectangle's maximum radius.")
        rect.CornerType = style
        rect.RadiusUpperLeft = a.radius_mm
        rect.RadiusUpperRight = a.radius_mm
        rect.RadiusLowerRight = a.radius_mm
        rect.RadiusLowerLeft = a.radius_mm
        rect = s.Rectangle
        radii = [rect.RadiusUpperLeft, rect.RadiusUpperRight, rect.RadiusLowerRight, rect.RadiusLowerLeft]
        check_size(radii, [a.radius_mm] * 4)
        if rect.CornerType != style:
            raise Fault("VERIFY", "Corel returned a different corner style.")
    finally:
        if same(c.doc, c.app.ActiveDocument):
            c.doc.ClearSelection()
            if selection:
                shape_range(c, selection).CreateSelection()
    return {**row(c.doc.ActivePage, s), "style": a.style, "radii_mm": radii}


def convert_to_curves_copy(c, a):
    """Create an independent editable curve from a plain rectangle, ellipse or single-line artistic text at x/y mm. Keep the source editable."""
    s = shape(c.doc, a.shape_id, {1, 2, 6})
    page = c.doc.ActivePage
    if s.PowerClip is not None or (s.Type == 6 and
            (not s.Text.IsArtisticText or len(s.Text.Story.Text.splitlines()) != 1)):
        raise Fault("SHAPE_TYPE", "Expected a plain shape or single-line artistic text.")
    if sum(1 for _ in walk(page.Shapes)) >= 100:
        raise Fault("LIMIT", "Test shape limit reached.")
    inside(page, a.x_mm, a.y_mm, *bounds(page, s)[2:])
    copy = s.Duplicate(0, 0)
    if same(copy, s):
        raise Fault("CONTEXT", "Expected an independent duplicate.")
    copy.Name = ""
    copy.ConvertToCurves()
    if copy.Type != 3 or copy.Curve.Nodes.Count < 1:
        raise Fault("VERIFY", "Corel did not produce a curve with nodes.")
    place(page, copy, a.x_mm, a.y_mm)
    return {**row(page, copy), "source_id": a.shape_id, "nodes": copy.Curve.Nodes.Count}


def document_tree(c, a):
    """Read pages, local layers and the parent IDs of grouped and clipped shapes."""
    pages = []
    for p in items(c.doc.Pages):
        origin = p.LeftX, p.TopY
        pages.append({"page": p.Index, "name": p.Name, "size_mm": [p.SizeWidth, p.SizeHeight],
                      "layers": [l.Name for l in items(p.Layers) if not l.IsSpecialLayer],
                      "shapes": [{**row(p, s, sid=sid, kind=kind, origin=origin), "parent_id": parent, "relation": rel}
                                 for s, sid, kind, parent, rel in walk(p.Shapes)]})
    return {"active_page": c.doc.ActivePage.Index, "pages": pages}


def create_layer(c, a):
    """Create and activate a named editable layer on the current scratch page."""
    p = c.doc.ActivePage
    if p.Layers.Count >= 32 or any(l.Name.casefold() == a.name.casefold() for l in items(p.Layers)):
        raise Fault("LAYER", "Layer name already exists or layer limit reached.")
    layer = p.CreateLayer(a.name)
    layer.Activate()
    return {"name": c.doc.ActiveLayer.Name}


def move_to_layer(c, a):
    """Move a top-level shape or group to a named editable layer on its page."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id)
    for layer in items(p.Layers):
        if layer.Name == a.name and not (layer.Master or layer.IsSpecialLayer) and layer.Editable and layer.Visible:
            s.MoveToLayer(layer)
            return row(p, s)
    raise Fault("LAYER", "Editable layer not found.")


def shape_range(c, shapes):
    result = c.app.CreateShapeRange()
    for s in shapes:
        result.Add(s)
    return result


def group_shapes(c, a):
    """Group explicit top-level shape IDs on one local layer."""
    shapes = [shape(c.doc, sid) for sid in a.shape_ids]
    if len({s.Layer.Name for s in shapes}) != 1:
        raise Fault("LAYER", "Move the objects to one layer before grouping.")
    g = shape_range(c, shapes).Group()
    return {**row(c.doc.ActivePage, g), "members": [s.StaticID for s in items(g.Shapes)]}


def ungroup_shapes(c, a):
    """Ungroup one group and return the new top-level member IDs."""
    g = shape(c.doc, a.shape_id, {7})
    return {"members": [s.StaticID for s in items(g.UngroupEx())]}


def arrange_shapes(c, a):
    """Align objects to the first shape or page, or distribute equal gaps across their extent."""
    p = c.doc.ActivePage
    shapes = [shape(c.doc, sid) for sid in a.shape_ids]
    boxes = [list(bounds(p, s)) for s in shapes]
    axis = 0 if a.mode in ("left", "right", "center_x", "space_x") else 1
    dim = axis + 2
    if a.mode.startswith("space"):
        if a.reference != "extent" or len(shapes) < 3:
            raise Fault("LAYOUT", "Spacing uses the overall extent and at least three shapes.")
        order = sorted(range(len(boxes)), key=lambda i: boxes[i][axis])
        first = boxes[order[0]][axis]
        end = max(b[axis] + b[dim] for b in boxes)
        gap = (end - first - sum(b[dim] for b in boxes)) / (len(boxes) - 1)
        if gap < 0:
            raise Fault("LAYOUT", "Insufficient space for equal nonnegative gaps.")
        for i in order:
            boxes[i][axis] = first
            first += boxes[i][dim] + gap
    else:
        if a.reference == "extent":
            raise Fault("LAYOUT", "Alignment requires a page or first-shape reference.")
        ref = boxes[0][:] if a.reference == "first" else [0, 0, p.SizeWidth, p.SizeHeight]
        factor = 1 if a.mode in ("right", "bottom") else .5 if a.mode.startswith("center") else 0
        for b in boxes:
            b[axis] = ref[axis] + factor * (ref[dim] - b[dim])
    for b in boxes:
        inside(p, *b)
    for s, b in zip(shapes, boxes):
        place(p, s, *b[:2])
    return {"objects": [row(p, s) for s in shapes]}


def name_shape(c, a):
    """Assign a unique name for substitution on a working copy or in a publication series."""
    s = shape(c.doc, a.shape_id)
    for p in items(c.doc.Pages):
        if any(other.Name == a.name and (p.Index != c.doc.ActivePage.Index or sid != a.shape_id)
               for other, sid, *_ in walk(p.Shapes)):
            raise Fault("NAME", "Name already in use.")
    s.Name = a.name
    return row(c.doc.ActivePage, s)


def import_asset(c, a):
    """Embed a locally approved PNG or restricted SVG by asset ID into the given box."""
    p = c.doc.ActivePage
    inside(p, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    ext, data = c.assets.get(a.asset, {".png", ".svg"})
    before = {s.StaticID for s in items(p.Shapes)}
    with TemporaryDirectory(dir=c.files.root) as tmp:
        file = Path(tmp) / ("asset" + ext)
        file.write_bytes(data)
        c.doc.ActiveLayer.ImportEx(str(file), 802 if ext == ".png" else 1345, None).Finish()
    added = [s for s in items(p.Shapes) if s.StaticID not in before]
    if not added:
        raise Fault("IMPORT", "No imported shapes found.")
    s = added[0] if len(added) == 1 else shape_range(c, added).Group()
    if s.Type == 5 and s.Bitmap.ExternallyLinked:
        raise Fault("IMPORT", "Expected an embedded bitmap.")
    s.SetSize(a.width_mm, a.height_mm)
    place(p, s, a.x_mm, a.y_mm)
    check_size(bounds(p, s)[2:], (a.width_mm, a.height_mm))
    return row(p, s)


def powerclip(c, a):
    """Place artwork inside a separate rectangle, ellipse or curve and center it."""
    s, target = pair(c, a, None, {1, 2, 3})
    s.AddToPowerClip(target, -1)
    return {**row(c.doc.ActivePage, target), "members": [x.StaticID for x in items(target.PowerClip.Shapes)]}


def pair(c, a, src_types, target_types):
    if a.shape_id == a.target_id:
        raise Fault("INVALID", "Select two distinct objects.")
    return shape(c.doc, a.shape_id, src_types), shape(c.doc, a.target_id, target_types)


def add_page(c, a):
    """Append and activate a scratch page of the requested size in mm."""
    if c.doc.Pages.Count >= 12:
        raise Fault("LIMIT", "Test document page limit reached.")
    p = c.doc.AddPages(1)
    p.Activate()
    p.SetSize(a.width_mm, a.height_mm)
    p.Name = a.name
    return {"page": p.Index, "name": p.Name, "size_mm": [p.SizeWidth, p.SizeHeight]}


def activate_page(c, a):
    """Select an explicitly numbered page in this owned document for later operations."""
    if a.page > c.doc.Pages.Count:
        raise Fault("NOT_FOUND", "Page not found.")
    c.doc.Pages.Item(a.page).Activate()
    return {"page": c.doc.ActivePage.Index}


def typography(s, a):
    story = s.Text.Story
    story.Font, story.Size = a.font, a.size_pt
    story.Bold, story.Italic = a.bold, a.italic
    story.Alignment = {"left": 1, "right": 2, "center": 3, "justify": 4}[a.alignment]
    if story.Font.casefold() != a.font.casefold():
        raise Fault("FONT", "Corel substituted a different font.")
    return {"font": story.Font, "size_pt": story.Size, "bold": bool(story.Bold), "italic": bool(story.Italic),
            "alignment": story.Alignment, "overflow": bool(s.Text.Overflow) if not s.Text.IsArtisticText else False}


def create_paragraph(c, a):
    """Create a paragraph text frame with explicit typography and report overflow."""
    p = c.doc.ActivePage
    inside(p, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    x, y = p.LeftX + a.x_mm, p.TopY - a.y_mm
    text = a.text.replace("\r\n", "\r").replace("\n", "\r")
    s = c.doc.ActiveLayer.CreateParagraphText(x, y, x + a.width_mm, y - a.height_mm, text)
    return {**row(p, s), **typography(s, a)}


def format_text(c, a):
    """Set font, size, weight, italic and paragraph alignment on a text object."""
    s = shape(c.doc, a.shape_id, {6})
    appearance = typography(s, a)
    return {**row(c.doc.ActivePage, s), **appearance}


def inspect_nodes(c, a):
    """Read curve subpaths and node coordinates in mm from page top left."""
    p = c.doc.ActivePage
    curve = shape(c.doc, a.shape_id, {3}).Curve
    if curve.Nodes.Count > 4096:
        raise Fault("LIMIT", "Curve exceeds node budget.")
    return {"subpaths": curve.SubPaths.Count, "closed": bool(curve.Closed),
            "nodes": [{"node": i, "x_mm": n.PositionX - p.LeftX, "y_mm": p.TopY - n.PositionY}
                      for i, n in enumerate(items(curve.Nodes, limit=4096), 1)]}


def move_node(c, a):
    """Move a curve node by its one-based index on the owned page."""
    p = c.doc.ActivePage
    curve = shape(c.doc, a.shape_id, {3}).Curve
    if a.node > curve.Nodes.Count:
        raise Fault("NOT_FOUND", "Node not found.")
    inside(p, a.x_mm, a.y_mm)
    n = curve.Nodes.Item(a.node)
    n.SetPosition(p.LeftX + a.x_mm, p.TopY - a.y_mm)
    return {"shape_id": a.shape_id, "node": a.node, "x_mm": n.PositionX - p.LeftX, "y_mm": p.TopY - n.PositionY}


def boolean_shapes(c, a):
    """Create weld, target-minus-source trim, intersection or compound path; preserve both originals."""
    s, t = pair(c, a, {1, 2, 3}, {1, 2, 3})
    if a.operation == "combine":
        result = shape_range(c, [s.Duplicate(0, 0), t.Duplicate(0, 0)]).Combine()
    else:
        fn = {"weld": s.Weld, "trim": s.Trim, "intersect": s.Intersect}[a.operation]
        result = fn(t, True, True)
    if result is None:
        raise Fault("EMPTY_RESULT", "The operation produced no shape.")
    return {**row(c.doc.ActivePage, result), "subpaths": result.Curve.SubPaths.Count}


def offset_contour(c, a):
    """Create a new closed offset curve from a vector shape, preserving its source."""
    s = shape(c.doc, a.shape_id, {1, 2, 3})
    curve = s.DisplayCurve
    if not curve.Closed:
        raise Fault("GEOMETRY", "A closed source is required.")
    path = curve.Contour(a.offset_mm, 0 if a.direction == "inside" else 1)
    if path is None or not path.Nodes.Count:
        raise Fault("EMPTY_RESULT", "Offset produced no curve.")
    result = s.Layer.CreateCurve(path)
    return row(c.doc.ActivePage, result)


def gradient_fill(c, a):
    """Apply a two-stop linear or radial fountain fill and read both endpoint colors."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 6})
    s.Fill.ApplyFountainFill(native_color(c.app, a.start), native_color(c.app, a.end),
                             1 if a.kind == "linear" else 2, a.angle_deg)
    fill = s.Fill.Fountain
    return {"shape_id": s.StaticID, "kind": fill.Type, "angle_deg": fill.Angle,
            "start": color_values(fill.StartColor), "end": color_values(fill.EndColor)}


def set_transparency(c, a):
    """Apply uniform transparency from zero to one hundred percent."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 5, 6})
    s.Transparency.ApplyUniformTransparency(a.percent)
    return {"shape_id": s.StaticID, "percent": s.Transparency.Uniform}


def set_pen_style(c, a):
    """Set outline cap and join styles on an outlined vector shape."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 6})
    pen = s.Outline
    if not pen.Type:
        raise Fault("OUTLINE", "Apply an outline first.")
    pen.LineCaps = {"butt": 0, "round": 1, "square": 2}[a.caps]
    pen.LineJoin = {"miter": 0, "round": 1, "bevel": 2}[a.join]
    return {"shape_id": s.StaticID, "caps": pen.LineCaps, "join": pen.LineJoin}


def rasterize_copy(c, a):
    """Rasterize an independent duplicate at explicit DPI and color mode."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 5, 6, 7})
    preview_size(s.SizeWidth, s.SizeHeight, a.dpi)
    copy = s.Duplicate(0, 0)
    result = copy.ConvertToBitmapEx({"rgb": 4, "cmyk": 5, "grayscale": 2}[a.mode], False, True, a.dpi, 1, True)
    return {**row(c.doc.ActivePage, result), "dpi": [result.Bitmap.ResolutionX, result.Bitmap.ResolutionY],
            "mode": result.Bitmap.Mode}


def bitmap_effect_copy(c, a):
    """Render one bitmap by ID and embed a new RGB bitmap with inverted or posterized pixels and preserved alpha."""
    doc = c.doc
    page = doc.ActivePage
    s = shape(doc, a.shape_id, {5})
    x, y, w, h = bounds(page, s)
    dpi = min(s.Bitmap.ResolutionX, s.Bitmap.ResolutionY)
    dims = preview_size(w, h, dpi)
    before = {item.StaticID for item in items(page.Shapes)}
    selection = items(doc.SelectionRange)
    with TemporaryDirectory(dir=c.files.root) as tmp:
        src, dst = Path(tmp) / "source.png", Path(tmp) / "effect.png"
        try:
            s.CreateSelection()
            selected = doc.SelectionRange
            if selected.Count != 1 or selected.Item(1).StaticID != a.shape_id:
                raise Fault("CONTEXT", "Could not isolate requested bitmap.")
            exporter = doc.ExportBitmap(str(src), 802, 2, 4, *dims, dpi, dpi, 1, False, True, True,
                                        False, 0, None, s.BoundingBox)
            exporter.Finish()
            with Image.open(src) as rendered:
                rgba = rendered.convert("RGBA")
                rgb = rgba.convert("RGB")
                if a.effect == "invert":
                    processed = ImageOps.invert(rgb)
                else:
                    levels = a.levels - 1
                    table = [round(round(v * levels / 255) * 255 / levels) for v in range(256)]
                    processed = rgb.point(table * 3)
                processed.putalpha(rgba.getchannel("A"))
                processed.save(dst, "PNG", dpi=(dpi, dpi))
            s.Layer.ImportEx(str(dst), 802, None).Finish()
            added = [item for item in items(page.Shapes) if item.StaticID not in before]
            if len(added) != 1 or added[0].Type != 5 or added[0].Bitmap.ExternallyLinked:
                raise Fault("IMPORT", "Expected one independent embedded effect bitmap.")
            result = added[0]
            result.SetSize(w, h)
            place(page, result, x, y)
            result.OrderFrontOf(s)
        finally:
            if same(doc, c.app.ActiveDocument):
                doc.ClearSelection()
                if selection:
                    shape_range(c, selection).CreateSelection()
    return {**row(page, result), "effect": a.effect, "dpi": dpi}


def _mm_to_doc(doc, mm):
    if doc.Unit == MM:
        return float(mm)
    return float(doc.Application.ConvertUnits(mm, MM, doc.Unit))


def _doc_to_mm(doc, value):
    if doc.Unit == MM:
        return float(value)
    return float(doc.Application.ConvertUnits(value, doc.Unit, MM))


def _is_dirty(doc):
    try:
        return bool(doc.Dirty)
    except Exception:
        return False


def _restore_dirty(doc, was_dirty):
    try:
        doc.Dirty = was_dirty
    except Exception:
        pass


@contextmanager
def _command_group(doc, label):
    begin = getattr(doc, "BeginCommandGroup", None)
    end = getattr(doc, "EndCommandGroup", None)
    if begin is not None and end is not None:
        begin("CorelX " + label)
        try:
            yield
        finally:
            try:
                end()
            except Exception:
                pass
    else:
        yield


def repeat_shapes(c, a):
    """Step-and-repeat one shape or distinct shapes with signed mm offsets/spacing and optional page-bounds enforcement."""
    p = c.doc.ActivePage
    ids = [a.shape_id] if a.shape_id is not None else list(a.shape_ids)
    sources = [shape(c.doc, sid) for sid in ids]
    per_copy = sum(1 + (sum(1 for _ in walk(s.Shapes)) if s.Type == 7 else 0) for s in sources)
    existing = sum(1 for _ in walk(p.Shapes))
    if existing + per_copy * a.copies > PAGE_SHAPES:
        raise Fault("LIMIT", "Test page shape budget exceeded.")
    if a.keep_within_page:
        boxes = [bounds(p, s) for s in sources]
        min_x = min(b[0] for b in boxes)
        min_y = min(b[1] for b in boxes)
        max_x = max(b[0] + b[2] for b in boxes)
        max_y = max(b[1] + b[3] for b in boxes)
        w0, h0 = max_x - min_x, max_y - min_y
        if a.step_x_mm == 0.0:
            dx = 0.0
        elif a.mode == "offset":
            dx = a.step_x_mm
        else:
            dx = (w0 + abs(a.step_x_mm)) * (1.0 if a.step_x_mm > 0.0 else -1.0)
        if a.step_y_mm == 0.0:
            dy = 0.0
        elif a.mode == "offset":
            dy = a.step_y_mm
        else:
            dy = (h0 + abs(a.step_y_mm)) * (1.0 if a.step_y_mm > 0.0 else -1.0)
        inside(p, min_x + dx * a.copies, min_y + dy * a.copies, w0, h0)
    mode_code = 1 if a.mode == "offset" else 2
    mode_x = 0 if a.step_x_mm == 0.0 else mode_code
    dir_x = 1 if a.step_x_mm >= 0.0 else 0  # cdrRight=1, cdrLeft=0
    mode_y = 0 if a.step_y_mm == 0.0 else mode_code
    dir_y = 3 if a.step_y_mm >= 0.0 else 2  # cdrDown=3, cdrUp=2
    if a.mode == "offset":
        # v26.2 offset mode uses signed native deltas (X right, Y up) and ignores DirectionX/Y.
        dist_x = _mm_to_doc(c.doc, a.step_x_mm)
        dist_y = _mm_to_doc(c.doc, -a.step_y_mm)
    else:
        # v26.2 spacing mode uses unsigned gaps with DirectionX/DirectionY.
        dist_x = _mm_to_doc(c.doc, abs(a.step_x_mm))
        dist_y = _mm_to_doc(c.doc, abs(a.step_y_mm))
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "repeat shapes"):
        if len(sources) == 1:
            created_range = sources[0].StepAndRepeat(a.copies, dist_x, dist_y, mode_x, dir_x, mode_y, dir_y)
        else:
            created_range = shape_range(c, sources).StepAndRepeat(
                a.copies, dist_x, dist_y, mode_x, dir_x, mode_y, dir_y
            )
        created = items(created_range) if created_range is not None else []
        try:
            if len(created) != len(sources) * a.copies:
                raise Fault("VERIFY", "Corel did not create the expected number of repeated copies.")
            if a.keep_within_page:
                for item in created:
                    inside(p, *bounds(p, item))
        except Exception:
            for item in created:
                try:
                    item.Delete()
                except Exception:
                    pass
            _restore_dirty(c.doc, was_dirty)
            raise
    return {
        "source_ids": ids,
        "copies": a.copies,
        "mode": a.mode,
        "step_x_mm": a.step_x_mm,
        "step_y_mm": a.step_y_mm,
        "keep_within_page": a.keep_within_page,
        "shape_ids": [item.StaticID for item in created],
        "created": [row(p, item) for item in created],
    }


def set_rotation_center(c, a):
    """Set a shape's rotation center in mm from page top left and optionally rotate around it via RotateEx."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id)
    inside(p, a.center_x_mm, a.center_y_mm)
    cx = p.LeftX + _mm_to_doc(c.doc, a.center_x_mm)
    cy = p.TopY - _mm_to_doc(c.doc, a.center_y_mm)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "set rotation center"):
        try:
            s.SetRotationCenter(cx, cy)
            if a.angle_deg is not None:
                s.RotateEx(float(a.angle_deg), cx, cy)
        except Exception:
            _restore_dirty(c.doc, was_dirty)
            raise
    rcx = _doc_to_mm(c.doc, s.RotationCenterX - p.LeftX)
    rcy = _doc_to_mm(c.doc, p.TopY - s.RotationCenterY)
    check_size([rcx, rcy], [a.center_x_mm, a.center_y_mm], tolerance=0.05)
    return {
        **row(p, s),
        "rotation_center_mm": [rcx, rcy],
        "rotation_angle_deg": float(s.RotationAngle),
    }
