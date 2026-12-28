"""Native v26 vector fabrication, curve/laser-cutting edits, and document-local symbols on guarded scratch pages."""
from contextlib import contextmanager
from math import hypot, isclose, isfinite

from .draw import MM, bounds, check_size, items, same
from .editing import color_values, inside, native_color, place
from .layout import row, shape, shape_range
from .model import Fault
from .tree import walk

_NODE_TYPES = {"cusp": 0, "smooth": 1, "symmetrical": 2}
_OFFSET_TYPES = {"absolute": 0, "relative": 1, "param": 2}
_MAX_CURVE_NODES = 4096


def room(page, extra):
    if sum(1 for _ in walk(page.Shapes)) + extra > 100:
        raise Fault("LIMIT", "Test page shape budget exceeded.")


def plain_vector(s):
    if s.Type not in (1, 2, 3, 7) or s.PowerClip is not None or s.Effects.Count:
        raise Fault("SHAPE_TYPE", "Expected plain vector artwork without attached effects or PowerClip.")


def outline_to_object_copy(c, a):
    """Make a filled curve from the stroke of a plain vector, positioned by its new top left in mm. Preserve the original stroke and fill."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {1, 2, 3})
    plain_vector(src)
    if not src.Outline.Type or src.Outline.Width <= 0:
        raise Fault("OUTLINE", "Expected a visible stroke with positive width.")
    _, _, w, h = src.GetBoundingBox(0., 0., 0., 0., True)
    inside(p, a.x_mm, a.y_mm, w, h)
    room(p, 1)
    duplicate = src.Duplicate(0, 0)
    if same(duplicate, src):
        raise Fault("CONTEXT", "Expected an independent stroke copy.")
    duplicate.Fill.ApplyNoFill()
    result = duplicate.Outline.ConvertToObject()
    if result.Type != 3 or result.StaticID == a.shape_id or not result.Fill.Type or result.Outline.Type:
        raise Fault("VERIFY", "Corel did not produce an independent filled stroke curve.")
    result.Name = ""
    place(p, result, a.x_mm, a.y_mm)
    return {**row(p, result), "source_id": a.shape_id, "subpaths": result.Curve.SubPaths.Count}


def break_apart_curve_copy(c, a):
    """Split an independent copy of a compound curve into one top-level curve per subpath. Return part IDs and boxes; keep the compound original."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    count = src.Curve.SubPaths.Count
    if count < 2:
        raise Fault("SUBPATHS", "Expected a compound curve with at least two subpaths.")
    room(p, count)
    duplicate = src.Duplicate(0, 0)
    if same(duplicate, src):
        raise Fault("CONTEXT", "Expected an independent compound copy.")
    parts = items(duplicate.BreakApartEx())
    ids = {s.StaticID for s in parts}
    if len(ids) != count or a.shape_id in ids or any(s.Type != 3 or s.Curve.SubPaths.Count != 1 for s in parts):
        raise Fault("VERIFY", "Corel did not produce one independent curve per subpath.")
    for s in parts:
        s.Name = ""
    return {"source_id": a.shape_id, "parts": [row(p, s) for s in parts]}


def definitions(doc):
    collection = doc.SymbolLibrary.Symbols
    if collection.Count > 64:
        raise Fault("LIMIT", "Document symbol definition budget exceeded.")
    return items(collection)


def local_definition(doc, name):
    found = [d for d in definitions(doc) if d.Name == name]
    if len(found) != 1:
        raise Fault("SYMBOL", "Local symbol name not found.")
    d = found[0]
    if d.Linked or d.HasLinks or d.Nested or not d.Editable:
        raise Fault("SYMBOL", "Expected an editable embedded definition without nested or external symbols.")
    return d


def define_symbol(c, a):
    """Turn a plain vector or all-vector group into the first instance of a new named local symbol. The new instance ID is returned."""
    src = shape(c.doc, a.shape_id, {1, 2, 3, 7})
    plain_vector(src)
    if src.Type == 7:
        for s, *_ in walk(src.Shapes):
            plain_vector(s)
    existing = definitions(c.doc)
    if len(existing) >= 64 or any(d.Name.casefold() == a.name.casefold() for d in existing):
        raise Fault("SYMBOL", "Choose an unused local symbol name within the definition budget.")
    result = src.ConvertToSymbol(a.name)
    d = local_definition(c.doc, a.name)
    if result.Type != 23 or result.Symbol.Definition.Name != a.name or d.InstanceCount != 1:
        raise Fault("VERIFY", "Corel did not create the first local instance.")
    return {**row(c.doc.ActivePage, result), "symbol": d.Name, "instance_count": d.InstanceCount}


def place_symbol(c, a):
    """Insert another linked instance of an existing document-local symbol in a specified box in mm."""
    p = c.doc.ActivePage
    d = local_definition(c.doc, a.name)
    inside(p, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    room(p, 1)
    before = d.InstanceCount
    s = c.doc.ActiveLayer.CreateSymbol(p.LeftX+a.x_mm, p.TopY-a.y_mm, a.name, c.doc.SymbolLibrary)
    if s.Type != 23 or s.Symbol.Definition.Name != a.name or d.InstanceCount != before + 1:
        raise Fault("VERIFY", "Corel did not add an instance to the requested definition.")
    s.SetSize(a.width_mm, a.height_mm)
    place(p, s, a.x_mm, a.y_mm)
    check_size(bounds(p, s)[2:], [a.width_mm, a.height_mm])
    return {**row(p, s), "symbol": d.Name, "instance_count": d.InstanceCount}


def set_symbol_fill(c, a):
    """Recolor all vector components of one local symbol definition with a uniform fill; all its instances update together."""
    d = local_definition(c.doc, a.name)
    before = d.InstanceCount
    page_layers = {(l.Index, l.Name) for l in items(c.doc.ActivePage.Layers)}
    d.EnterEditMode()
    try:
        if not same(c.doc, c.app.ActiveDocument):
            raise Fault("CONTEXT", "Symbol edit mode switched documents.")
        layer = c.doc.ActiveLayer
        if layer.Master or not layer.Editable or (layer.Index, layer.Name) in page_layers:
            raise Fault("CONTEXT", "Unexpected definition edit layer.")
        leaves = []
        for s, _, kind, *_ in walk(layer.Shapes):
            plain_vector(s)
            if s.Locked:
                raise Fault("CONTEXT", "Definition contains locked artwork.")
            if kind != 7:
                leaves.append(s)
        if not leaves:
            raise Fault("SYMBOL", "Definition contains no vector components.")
        color = native_color(c.app, a.color)
        for s in leaves:
            s.Fill.ApplyUniformFill(color)
            if color_values(s.Fill.UniformColor) != a.color.model_dump():
                raise Fault("VERIFY", "Definition fill readback failed.")
    finally:
        d.LeaveEditMode()
    if d.InstanceCount != before or not same(c.doc, c.app.ActiveDocument):
        raise Fault("VERIFY", "Symbol instance count or active document changed.")
    return {"symbol": a.name, "instance_count": before, "components": len(leaves), "fill": a.color.model_dump()}


def mm_to_doc(doc, mm):
    if doc.Unit == MM:
        return float(mm)
    return float(doc.Application.ConvertUnits(mm, MM, doc.Unit))


def doc_to_mm(doc, value):
    if doc.Unit == MM:
        return float(value)
    return float(doc.Application.ConvertUnits(value, doc.Unit, MM))


def doc_area_to_mm2(doc, area):
    if doc.Unit == MM:
        return float(area)
    scale = float(doc.Application.ConvertUnits(1.0, doc.Unit, MM))
    return float(area) * scale * scale


def to_page_xy(doc, page, x_mm, y_mm):
    return page.LeftX + mm_to_doc(doc, x_mm), page.TopY - mm_to_doc(doc, y_mm)


def from_page_xy(doc, page, x, y):
    return doc_to_mm(doc, x - page.LeftX), doc_to_mm(doc, page.TopY - y)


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


def _delete_quietly(obj, doc=None, was_dirty=None):
    try:
        obj.Delete()
    except Exception:
        pass
    if doc is not None and was_dirty is not None:
        _restore_dirty(doc, was_dirty)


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


def _resolve_subpath(curve, subpath_index):
    count = curve.SubPaths.Count
    if subpath_index > count:
        raise Fault("NOT_FOUND", "Subpath index not found.")
    return curve.SubPaths.Item(subpath_index)


def _resolve_segment(curve, segment_index, subpath_index=None):
    container = _resolve_subpath(curve, subpath_index) if subpath_index is not None else curve
    if segment_index > container.Segments.Count:
        raise Fault("NOT_FOUND", "Segment index not found.")
    return container.Segments.Item(segment_index)


def _extract_curve_segments(doc, page, curve):
    if curve.Nodes.Count > _MAX_CURVE_NODES:
        raise Fault("LIMIT", "Curve exceeds node budget.")
    segments = []
    for seg in items(curve.Segments, limit=_MAX_CURVE_NODES):
        p0 = from_page_xy(doc, page, seg.StartNode.PositionX, seg.StartNode.PositionY)
        p3 = from_page_xy(doc, page, seg.EndNode.PositionX, seg.EndNode.PositionY)
        if seg.Type == 1:
            p1 = from_page_xy(doc, page, seg.StartingControlPointX, seg.StartingControlPointY)
            p2 = from_page_xy(doc, page, seg.EndingControlPointX, seg.EndingControlPointY)
            segments.append(("curve", p0, p1, p2, p3))
        else:
            segments.append(("line", p0, p3))
    return segments


def _sample_segments(segments, steps=16):
    points, edges = [], []
    for seg in segments:
        if seg[0] == "curve":
            _, (x0, y0), (x1, y1), (x2, y2), (x3, y3) = seg
            pts = []
            for k in range(steps + 1):
                t = k / steps
                u = 1.0 - t
                x = u * u * u * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t * x3
                y = u * u * u * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y3
                pts.append((x, y))
        else:
            _, (x0, y0), (x3, y3) = seg
            pts = [(x0 + (x3 - x0) * (k / steps), y0 + (y3 - y0) * (k / steps)) for k in range(steps + 1)]
        points.extend(pts)
        for a, b in zip(pts, pts[1:]):
            edges.append((a, b))
    return points, edges


def _point_to_segment_distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-18:
        return hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return hypot(px - (ax + t * dx), py - (ay + t * dy))


def curve_max_deviation_mm(before_segments, after_segments, steps=16):
    """Compute symmetric sampled Hausdorff deviation in mm between two curve segment lists."""
    pts_a, edges_a = _sample_segments(before_segments, steps=steps)
    pts_b, edges_b = _sample_segments(after_segments, steps=steps)
    if not pts_a or not pts_b or not edges_a or not edges_b:
        raise Fault("VERIFY", "Unable to measure curve deviation on empty geometry.")

    def directed(points, edges):
        worst = 0.0
        for px, py in points:
            best = min(_point_to_segment_distance(px, py, ax, ay, bx, by) for (ax, ay), (bx, by) in edges)
            if best > worst:
                worst = best
        return worst

    deviation = max(directed(pts_a, edges_b), directed(pts_b, edges_a))
    if not isfinite(deviation):
        raise Fault("VERIFY", "Measured curve deviation is not finite.")
    return deviation


def reverse_curve(c, a):
    """Reverse winding direction of a curve or one one-based subpath on an owned page."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    curve = src.Curve
    if curve.SubPaths.Count < 1:
        raise Fault("GEOMETRY", "Curve has no subpaths.")
    if a.subpath_index is not None:
        sp = _resolve_subpath(curve, a.subpath_index)
        before = bool(sp.IsClockwise) if sp.Closed else None
        with _command_group(c.doc, "reverse curve"):
            sp.ReverseDirection()
        after = bool(sp.IsClockwise) if sp.Closed else None
    else:
        before = [bool(sp.IsClockwise) if sp.Closed else None for sp in items(curve.SubPaths, limit=_MAX_CURVE_NODES)]
        with _command_group(c.doc, "reverse curve"):
            curve.ReverseDirection()
        after = [bool(sp.IsClockwise) if sp.Closed else None for sp in items(curve.SubPaths, limit=_MAX_CURVE_NODES)]
    return {**row(p, src), "subpath_index": a.subpath_index, "subpaths": curve.SubPaths.Count,
            "clockwise_before": before, "clockwise_after": after}


def join_subpaths(c, a):
    """Join touching open subpaths of a curve within tolerance_mm, optionally reversing subpaths."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    curve = src.Curve
    subpaths_before = curve.SubPaths.Count
    nodes_before = curve.Nodes.Count
    closed_before = bool(curve.Closed)
    tol = mm_to_doc(c.doc, a.tolerance_mm)
    with _command_group(c.doc, "join subpaths"):
        curve.JoinTouchingSubpaths(a.allow_reversals, tol)
    return {**row(p, src), "subpaths_before": subpaths_before, "subpaths_after": curve.SubPaths.Count,
            "nodes_before": nodes_before, "nodes_after": curve.Nodes.Count,
            "closed_before": closed_before, "closed_after": bool(curve.Closed),
            "tolerance_mm": a.tolerance_mm, "allow_reversals": a.allow_reversals}


def reduce_nodes_copy(c, a):
    """Create an independent node-reduced copy of a curve at (0, 0) offset, reporting metrics and enforcing optional max_deviation_mm."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    room(p, 1)
    src_curve = src.Curve
    nodes_before = src_curve.Nodes.Count
    length_before = doc_to_mm(c.doc, src_curve.Length)
    closed_before = bool(src_curve.Closed)
    area_before = doc_area_to_mm2(c.doc, src_curve.Area) if closed_before else None
    before_segments = _extract_curve_segments(c.doc, p, src_curve)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "reduce nodes copy"):
        duplicate = src.Duplicate(0.0, 0.0)
        if same(duplicate, src):
            raise Fault("CONTEXT", "Expected an independent curve copy.")
        try:
            amount = -1.0 if a.amount is None else float(a.amount)
            duplicate.Curve.AutoReduceNodes(amount, False)
            if duplicate.Type != 3 or duplicate.StaticID == a.shape_id or duplicate.Curve.Nodes.Count < 2:
                raise Fault("VERIFY", "Corel did not produce a valid reduced curve copy.")
            after_segments = _extract_curve_segments(c.doc, p, duplicate.Curve)
            deviation = curve_max_deviation_mm(before_segments, after_segments)
            if a.max_deviation_mm is not None and deviation > a.max_deviation_mm:
                raise Fault("DEVIATION", f"Reduced curve deviation {deviation:.4f} mm exceeds limit {a.max_deviation_mm} mm.")
            duplicate.Name = ""
        except Exception:
            _delete_quietly(duplicate, c.doc, was_dirty)
            raise
    after_curve = duplicate.Curve
    closed_after = bool(after_curve.Closed)
    return {**row(p, duplicate), "source_id": a.shape_id,
            "nodes_before": nodes_before, "nodes_after": after_curve.Nodes.Count,
            "length_before_mm": length_before, "length_after_mm": doc_to_mm(c.doc, after_curve.Length),
            "area_before_mm2": area_before,
            "area_after_mm2": doc_area_to_mm2(c.doc, after_curve.Area) if closed_after else None,
            "max_deviation_mm": deviation}


def remove_overlaps_copy(c, a):
    """Create an independent overlap-free copy of a curve via Curve.RemoveOverlaps() at (0, 0) offset, keeping the original untouched."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    room(p, 1)
    src_curve = src.Curve
    subpaths_before = src_curve.SubPaths.Count
    nodes_before = src_curve.Nodes.Count
    length_before = doc_to_mm(c.doc, src_curve.Length)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "remove overlaps copy"):
        duplicate = src.Duplicate(0.0, 0.0)
        if same(duplicate, src):
            raise Fault("CONTEXT", "Expected an independent curve copy.")
        try:
            cleaned = duplicate.Curve.RemoveOverlaps()
            if cleaned is None or cleaned.SubPaths.Count < 1 or cleaned.Nodes.Count < 2:
                raise Fault("EMPTY_RESULT", "RemoveOverlaps produced an empty curve.")
            duplicate.Curve.CopyAssign(cleaned)
            if (duplicate.Type != 3 or duplicate.StaticID == a.shape_id
                    or duplicate.Curve.SubPaths.Count < 1 or duplicate.Curve.Nodes.Count < 2):
                raise Fault("VERIFY", "Corel did not produce a valid overlap-free curve copy.")
            duplicate.Name = ""
        except Exception:
            _delete_quietly(duplicate, c.doc, was_dirty)
            raise
    after_curve = duplicate.Curve
    return {**row(p, duplicate), "source_id": a.shape_id,
            "subpaths_before": subpaths_before, "subpaths_after": after_curve.SubPaths.Count,
            "nodes_before": nodes_before, "nodes_after": after_curve.Nodes.Count,
            "length_before_mm": length_before, "length_after_mm": doc_to_mm(c.doc, after_curve.Length)}


def insert_curve_node(c, a):
    """Insert a node on a one-based subpath or segment at an absolute (mm), relative, or parametric offset."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    curve = src.Curve
    if curve.Nodes.Count >= _MAX_CURVE_NODES:
        raise Fault("LIMIT", "Curve exceeds node budget.")
    if a.segment_index is not None:
        target = _resolve_segment(curve, a.segment_index, a.subpath_index)
    else:
        target = _resolve_subpath(curve, a.subpath_index)
    offset_code = _OFFSET_TYPES[a.offset_type]
    if a.offset_type == "absolute":
        offset_value = mm_to_doc(c.doc, a.offset)
        if offset_value >= target.Length:
            raise Fault("GEOMETRY", "Absolute offset must be strictly less than target length.")
    else:
        offset_value = float(a.offset)
    nodes_before = curve.Nodes.Count
    with _command_group(c.doc, "insert curve node"):
        node = target.AddNodeAt(offset_value, offset_code)
    if node is None or curve.Nodes.Count != nodes_before + 1:
        raise Fault("VERIFY", "Corel did not insert a curve node.")
    nx, ny = from_page_xy(c.doc, p, node.PositionX, node.PositionY)
    return {**row(p, src), "subpath_index": a.subpath_index, "segment_index": a.segment_index,
            "offset_type": a.offset_type, "nodes_before": nodes_before, "nodes_after": curve.Nodes.Count,
            "node_x_mm": nx, "node_y_mm": ny}


def set_bezier_handles(c, a):
    """Set cubic Bezier control handles (mm from page top left) and/or endpoint node types on a one-based segment."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    seg = _resolve_segment(src.Curve, a.segment_index, a.subpath_index)
    if a.start_handle is not None:
        inside(p, a.start_handle.x_mm, a.start_handle.y_mm)
    if a.end_handle is not None:
        inside(p, a.end_handle.x_mm, a.end_handle.y_mm)
    with _command_group(c.doc, "set bezier handles"):
        if a.start_handle is not None or a.end_handle is not None:
            if seg.Type != 1:
                seg.Type = 1
        if a.start_node_type is not None:
            seg.StartNode.Type = _NODE_TYPES[a.start_node_type]
        if a.end_node_type is not None:
            seg.EndNode.Type = _NODE_TYPES[a.end_node_type]
        if a.start_handle is not None:
            sx, sy = to_page_xy(c.doc, p, a.start_handle.x_mm, a.start_handle.y_mm)
            seg.SetStartingControlPointPosition(sx, sy)
        if a.end_handle is not None:
            ex, ey = to_page_xy(c.doc, p, a.end_handle.x_mm, a.end_handle.y_mm)
            seg.SetEndingControlPointPosition(ex, ey)
    start_mm = list(from_page_xy(c.doc, p, seg.StartingControlPointX, seg.StartingControlPointY))
    end_mm = list(from_page_xy(c.doc, p, seg.EndingControlPointX, seg.EndingControlPointY))
    return {**row(p, src), "subpath_index": a.subpath_index, "segment_index": a.segment_index,
            "segment_type": seg.Type, "start_handle_mm": start_mm, "end_handle_mm": end_mm,
            "start_node_type": seg.StartNode.Type, "end_node_type": seg.EndNode.Type}


def round_curve_corners(c, a):
    """Apply fillet, scallop, or chamfer corner rounding to a whole curve or explicit one-based node indices."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    curve = src.Curve
    nodes_before = curve.Nodes.Count
    length_before = float(curve.Length)
    if a.mode in ("fillet", "scallop"):
        radius = mm_to_doc(c.doc, a.radius_mm)
    else:
        dist_a = mm_to_doc(c.doc, a.distance_a_mm)
        dist_b = mm_to_doc(c.doc, a.distance_a_mm if a.distance_b_mm is None else a.distance_b_mm)
    was_dirty = _is_dirty(c.doc)
    if a.node_indices is not None:
        if any(idx > nodes_before for idx in a.node_indices):
            raise Fault("NOT_FOUND", "Node index not found.")
        applied = 0
        with _command_group(c.doc, "round curve corners"):
            # CorelDRAW IVGNode handles are index-bound; rounding a lower index inserts
            # nodes before higher indices and shifts them. Always process descending.
            for idx in sorted(a.node_indices, reverse=True):
                node = curve.Nodes.Item(idx)
                prev_nodes = curve.Nodes.Count
                prev_length = float(curve.Length)
                if a.mode == "fillet":
                    ok = bool(node.Fillet(radius, a.combine_smooth_segments))
                elif a.mode == "scallop":
                    ok = bool(node.Scallop(radius, a.combine_smooth_segments))
                else:
                    ok = bool(node.Chamfer(dist_a, dist_b, a.combine_smooth_segments))
                changed = (curve.Nodes.Count != prev_nodes
                           or not isclose(float(curve.Length), prev_length, abs_tol=1e-6))
                if not ok or not changed:
                    if applied > 0:
                        raise Fault("MUTATION_UNCERTAIN", f"Corner {a.mode} failed at node {idx} after modifying earlier nodes.")
                    _restore_dirty(c.doc, was_dirty)
                    raise Fault("GEOMETRY", f"Corel could not apply {a.mode} to node {idx}.")
                applied += 1
    else:
        with _command_group(c.doc, "round curve corners"):
            if a.mode == "fillet":
                src.Fillet(radius, a.combine_smooth_segments)
            elif a.mode == "scallop":
                src.Scallop(radius, a.combine_smooth_segments)
            else:
                src.Chamfer(dist_a, dist_b, a.combine_smooth_segments)
            changed = (src.Curve.Nodes.Count != nodes_before
                       or not isclose(float(src.Curve.Length), length_before, abs_tol=1e-6))
            if not changed:
                _restore_dirty(c.doc, was_dirty)
                raise Fault("GEOMETRY", f"Corel could not apply {a.mode} with the requested radius or distance.")
    return {**row(p, src), "mode": a.mode, "nodes_before": nodes_before,
            "nodes_after": src.Curve.Nodes.Count, "node_indices": a.node_indices}


def create_boundary_copy(c, a):
    """Create a closed boundary curve copy around one or more editable shapes with DeleteSource hardcoded False."""
    p = c.doc.ActivePage
    ids = [a.shape_id] if a.shape_id is not None else list(a.shape_ids)
    sources = [shape(c.doc, sid, {1, 2, 3, 4, 6, 7}) for sid in ids]
    room(p, 1)
    dx = mm_to_doc(c.doc, a.offset_x_mm)
    dy = -mm_to_doc(c.doc, a.offset_y_mm)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create boundary copy"):
        if len(sources) == 1:
            result = sources[0].CreateBoundary(0.0, 0.0, a.place_on_top, False)
        else:
            result = shape_range(c, sources).CreateBoundary(0.0, 0.0, a.place_on_top, False)
        if result is None:
            raise Fault("EMPTY_RESULT", "CreateBoundary produced no shape.")
        if result.Type != 3 or result.StaticID in set(ids) or result.Curve.Nodes.Count < 2:
            _delete_quietly(result, c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not produce an independent boundary curve copy.")
        if a.place_on_top:
            same_layer = [s for s in sources if s.Layer.Name == result.Layer.Name]
            if any(s.ZOrder < result.ZOrder for s in same_layer):
                _delete_quietly(result, c.doc, was_dirty)
                raise Fault("VERIFY", "Corel did not place the boundary copy on top of the source shapes.")
        if dx != 0.0 or dy != 0.0:
            result.Move(dx, dy)
        result.Name = ""
    return {**row(p, result), "source_ids": ids, "place_on_top": a.place_on_top,
            "z_order": result.ZOrder, "nodes": result.Curve.Nodes.Count,
            "subpaths": result.Curve.SubPaths.Count}
