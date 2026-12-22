"""High-throughput batched vector shape creation on the active page of an owned document."""
from .draw import items
from .editing import inside, native_color
from .model import BatchEllipse, BatchPath, BatchRect, Cubic, Fault
from .tree import MAX_PAGE_SHAPES

MAX_REPORTED_ERRORS = 20


def _preflight_item(page, item):
    if isinstance(item, (BatchRect, BatchEllipse)):
        inside(page, item.x_mm, item.y_mm, item.width_mm, item.height_mm)
        return
    points = [item.start]
    for seg in item.segments:
        points.append(seg.end)
        if isinstance(seg, Cubic):
            points.extend((seg.control1, seg.control2))
    for p in points:
        inside(page, p.x_mm, p.y_mm)
    if all(p == points[0] for p in points):
        raise Fault("GEOMETRY", "Path requires distinct points.")


def _target_layer(doc, page, layer_name):
    if layer_name is None:
        return doc.ActiveLayer
    for layer in items(page.Layers, limit=32):
        if layer.Name == layer_name:
            if layer.Master or layer.IsSpecialLayer or not layer.Editable or not layer.Visible:
                raise Fault("CONTEXT", "Target layer is not editable.")
            return layer
    raise Fault("NOT_FOUND", "Target layer does not exist on the active page.")


def _apply_style(app, shape, item):
    if item.apply_fill:
        if item.fill is None:
            shape.Fill.ApplyNoFill()
        else:
            shape.Fill.ApplyUniformFill(native_color(app, item.fill))
    elif item.fill is not None:
        shape.Fill.ApplyUniformFill(native_color(app, item.fill))

    if item.outline is not None:
        if item.outline.color is None:
            shape.Outline.SetNoOutline()
        else:
            shape.Outline.Width = item.outline.width_mm
            shape.Outline.Color.CopyAssign(native_color(app, item.outline.color))

    if item.name is not None:
        shape.Name = item.name


def create_shapes_batch(c, a):
    """Create up to 5000 rectangles, ellipses, or Bezier paths in one COM Optimization/CommandGroup transaction with inline fill and outline styles."""
    doc = c.doc
    app = c.app
    page = doc.ActivePage

    layer = _target_layer(doc, page, a.layer_name)
    if page.Shapes.Count + len(a.shapes) > MAX_PAGE_SHAPES:
        raise Fault("LIMIT", "Batch exceeds the active page shape budget.")

    for item in a.shapes:
        _preflight_item(page, item)

    created = 0
    errors = []
    error_count = 0
    shape_ids = [] if a.return_ids else None

    app.Optimization = True
    doc.BeginCommandGroup(a.label)
    try:
        left_x = page.LeftX
        top_y = page.TopY
        for idx, item in enumerate(a.shapes):
            try:
                if isinstance(item, BatchRect):
                    x0 = left_x + item.x_mm
                    y_bot = top_y - item.y_mm - item.height_mm
                    if item.radius_mm > 0:
                        r = min(item.radius_mm, item.width_mm * 0.5, item.height_mm * 0.5)
                        shape = layer.CreateRectangle2(x0, y_bot, item.width_mm, item.height_mm, r, r, r, r)
                    else:
                        shape = layer.CreateRectangle2(x0, y_bot, item.width_mm, item.height_mm)
                elif isinstance(item, BatchEllipse):
                    cx = left_x + item.x_mm + item.width_mm * 0.5
                    cy = top_y - item.y_mm - item.height_mm * 0.5
                    shape = layer.CreateEllipse2(cx, cy, item.width_mm * 0.5, item.height_mm * 0.5)
                elif isinstance(item, BatchPath):
                    crv = app.CreateCurve(doc)
                    sp = crv.CreateSubPath(left_x + item.start.x_mm, top_y - item.start.y_mm)
                    for seg in item.segments:
                        ex = left_x + seg.end.x_mm
                        ey = top_y - seg.end.y_mm
                        if isinstance(seg, Cubic):
                            sp.AppendCurveSegment2(
                                ex, ey,
                                left_x + seg.control1.x_mm, top_y - seg.control1.y_mm,
                                left_x + seg.control2.x_mm, top_y - seg.control2.y_mm,
                            )
                        else:
                            sp.AppendLineSegment(ex, ey)
                    if item.closed:
                        sp.Closed = True
                    shape = layer.CreateCurve(crv)
                else:
                    raise Fault("INVALID", "Unsupported batch shape kind.")

                _apply_style(app, shape, item)
                created += 1
                if shape_ids is not None:
                    shape_ids.append(shape.StaticID)
            except Exception as exc:
                error_count += 1
                if len(errors) < MAX_REPORTED_ERRORS:
                    errors.append({"index": idx, "kind": item.kind, "message": str(exc)[:200]})
    finally:
        doc.EndCommandGroup()
        app.Optimization = False
        app.Refresh()

    result = {
        "created_count": created,
        "error_count": error_count,
        "errors": errors,
        "layer": layer.Name,
        "label": a.label,
    }
    if shape_ids is not None:
        result["shape_ids"] = shape_ids
    return result
