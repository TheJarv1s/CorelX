"""Bounded v26 vector operations on the active page of a guarded scratch document."""
from math import isclose

from .draw import bounds, check_size, items, find_top_level
from .model import Cubic, Fault, RGBColor


def inside(page, x, y, w=0, h=0):
    # Corel's document coordinates may round by a fraction of a micron.
    if min(x, y) < -0.0001 or x + w > page.SizeWidth + 0.0001 or y + h > page.SizeHeight + 0.0001:
        raise Fault("BOUNDS", "Geometry exceeds the test page.")


def shape_by_id(doc, shape_id, *, allow_blend=False):
    s = find_top_level(doc.ActivePage, shape_id)
    if s is None:
        raise Fault("NOT_FOUND", "Shape ID does not exist on the owned test page.")
    layer = s.Layer
    if layer.Master or layer.IsSpecialLayer or not layer.Visible or not layer.Editable or s.Locked:
        raise Fault("CONTEXT", "Shape is outside an editable test layer.")
    if s.Type not in (1, 2, 3, 5, 6, 7, 23) and not (allow_blend and s.Type == 10):
        raise Fault("SHAPE_TYPE", "Unsupported editable scratch object.")
    return s


def color_values(c):
    if c.Type == 5:
        return dict(r=c.RGBRed, g=c.RGBGreen, b=c.RGBBlue)
    if c.Type == 2:
        return dict(c=c.CMYKCyan, m=c.CMYKMagenta, y=c.CMYKYellow, k=c.CMYKBlack)
    return {"corel_color_type": c.Type}


def describe(page, s):
    data = {"shape_id": s.StaticID, "type": s.Type, "bounds_mm": bounds(page, s),
            "rotation_deg": s.RotationAngle, "layer": s.Layer.Name, "z_order": s.ZOrder}
    if s.Type == 7:
        return {**data, "members": [child.StaticID for child in items(s.Shapes)]}
    if s.Type == 10:
        return {**data, **blend_info(s)}
    if s.Type == 23:
        definition = s.Symbol.Definition
        return {**data, "symbol": definition.Name, "instance_count": definition.InstanceCount,
                "local": not (definition.Linked or definition.HasLinks)}
    if s.Type == 5:
        return {**data, "dpi": [s.Bitmap.ResolutionX, s.Bitmap.ResolutionY], "mode": s.Bitmap.Mode}
    data.update(fill_type=s.Fill.Type, outline_type=s.Outline.Type,
                overprint_fill=bool(s.OverprintFill), overprint_outline=bool(s.OverprintOutline))
    if data["fill_type"] == 1:
        data["fill"] = color_values(s.Fill.UniformColor)
    if data["outline_type"]:
        data["outline"] = color_values(s.Outline.Color)
        data["outline_width_mm"] = s.Outline.Width
    if s.Type == 6:
        data.update(text=s.Text.Story.Text, size_pt=s.Text.Story.Size, font=s.Text.Story.Font,
                    overflow=False if s.Text.IsArtisticText else bool(s.Text.Overflow))
        if s.Text.IsArtisticText:
            data["tracking"] = s.Text.Story.CharSpacing
        else:
            f = s.Text.Frame
            data.update(frame_index=f.Index, frame_count=s.Text.Frames.Count, frame_text=frame_text(f))
            data.update(column_geometry(f))
    for effect in items(s.Effects):
        if effect.Type == 5:
            data["drop_shadow"] = shadow_info(page,effect.DropShadow)
        elif effect.Type == 2:
            env = effect.Envelope
            data["envelope"] = {"corners_mm":envelope_points(page,env),
                                "mode":env.Mode,"keep_lines":bool(env.KeepLines)}
    if data["fill_type"] == 2:
        data["gradient_points"] = gradient_points(s.Fill.Fountain)
    if s.Type == 3:
        data.update(nodes=s.Curve.Nodes.Count, closed=bool(s.Curve.Closed))
    return data


def frame_text(frame):
    visible = frame.Range
    return visible.Text if visible is not None else ""


def column_geometry(frame):
    n = frame.ColumnCount
    return {"columns": n, "widths_mm": [frame.ColumnWidth(i) for i in range(1, n+1)],
            "gutters_mm": [frame.ColumnGutter(i) for i in range(1, n)]}


def shadow_info(page, ds):
    return {"offset_x_mm": ds.OffsetX, "offset_y_mm": -ds.OffsetY, "opacity": ds.Opacity,
            "feather": ds.Feather, "color": color_values(ds.Color),
            "shadow_id": ds.ShadowGroup.StaticID, "shadow_bounds_mm": bounds(page, ds.ShadowGroup)}


def envelope_points(page, env):
    return [(n.PositionX-page.LeftX,page.TopY-n.PositionY) for n in items(env.Container.Nodes)]


def gradient_points(fill):
    # In 26.2 Count includes both endpoints and the first COM index is zero.
    colors = fill.Colors
    return [{"position": p.Position, "color": color_values(p.Color)}
            for p in (colors.Item(i) for i in range(colors.Count))]


def blend_info(group):
    blend = group.Effect.Blend
    return {"start_id": blend.StartShape.StaticID, "end_id": blend.EndShape.StaticID, "steps": blend.Steps}


def preflight(doc, op, a):
    page = doc.ActivePage
    if op == "create_ellipse":
        inside(page, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
        return
    if op == "create_path":
        points = [a.start]
        for segment in a.segments:
            points.append(segment.end)
            if isinstance(segment, Cubic):
                points.extend([segment.control1, segment.control2])
        for p in points:
            inside(page, p.x_mm, p.y_mm)
        if all(p == points[0] for p in points):
            raise Fault("GEOMETRY", "Path requires distinct points.")
        return
    s = shape_by_id(doc, a.shape_id)
    x, y, w, h = bounds(page, s)
    if op in ("move_shape", "duplicate_shape"):
        inside(page, a.x_mm, a.y_mm, w, h)
    if op == "rotate_shape":
        inside(page, a.x_mm, a.y_mm)
    if op == "resize_shape":
        inside(page, x, y, a.width_mm, a.height_mm)
        if min(w, h) <= 0:
            raise Fault("GEOMETRY", "A zero-width or zero-height path cannot be resized in both axes.")
    if op in ("set_fill", "set_outline") and s.Type not in (1, 2, 3, 6):
        raise Fault("SHAPE_TYPE", "Select an individual vector or text for coloring.")
    if op == "edit_text" and (s.Type != 6 or not s.Text.IsArtisticText):
        raise Fault("SHAPE_TYPE", "Expected artistic text.")
    return s


def place(page, s, x, y):
    s.LeftX, s.TopY = page.LeftX + x, page.TopY - y
    box = bounds(page, s)
    check_size(box[:2], (x, y))
    inside(page, *box)


def native_color(app, color):
    if isinstance(color, RGBColor):
        return app.CreateRGBColor(color.r, color.g, color.b)
    return app.CreateCMYKColor(color.c, color.m, color.y, color.k)


def set_fill(app, s, color):
    if color is None:
        s.Fill.ApplyNoFill()
    else:
        s.Fill.ApplyUniformFill(native_color(app, color))


def set_outline(s, color, width_mm):
    if color is None:
        s.Outline.SetNoOutline()
    else:
        outline = s.Outline
        outline.Type = 1  # cdrOutline
        outline.Width = width_mm
        if isinstance(color, RGBColor):
            outline.Color.RGBAssign(color.r, color.g, color.b)
        else:
            outline.Color.CMYKAssign(color.c, color.m, color.y, color.k)


def apply_style(app, s, a):
    if "fill" in a.model_fields_set:
        set_fill(app, s, a.fill.color if a.fill else None)
    if "outline" in a.model_fields_set:
        set_outline(s, a.outline.color if a.outline else None, a.outline.width_mm if a.outline else None)


def apply(draw, doc, op, a, s):
    page = doc.ActivePage
    if op == "create_ellipse":
        left, top = page.LeftX + a.x_mm, page.TopY - a.y_mm
        s = doc.ActiveLayer.CreateEllipse(left, top, left + a.width_mm, top - a.height_mm)
        check_size(bounds(page, s), (a.x_mm, a.y_mm, a.width_mm, a.height_mm))
    elif op == "create_path":
        def xy(p):
            return page.LeftX + p.x_mm, page.TopY - p.y_mm
        curve = doc.CreateCurve()
        sub = curve.CreateSubPath(*xy(a.start))
        for seg in a.segments:
            if isinstance(seg, Cubic):
                sub.AppendCurveSegment2(*xy(seg.end), *xy(seg.control1), *xy(seg.control2))
            else:
                sub.AppendLineSegment(*xy(seg.end))
        sub.Closed = a.closed
        s = doc.ActiveLayer.CreateCurve(curve)
    elif op in ("move_shape", "duplicate_shape", "rotate_shape"):
        if op == "duplicate_shape":
            s = s.Duplicate(0, 0)
        elif op == "rotate_shape":
            s.RotationAngle = a.angle_deg
            if not isclose((s.RotationAngle - a.angle_deg + 180) % 360, 180, abs_tol=.01):
                raise Fault("GEOMETRY", "Observed rotation differs.")
        place(page, s, a.x_mm, a.y_mm)
    elif op == "resize_shape":
        x, y, _, _ = bounds(page, s)
        s.SetSize(a.width_mm, a.height_mm)
        place(page, s, x, y)
        check_size(bounds(page, s)[2:], (a.width_mm, a.height_mm))
    elif op == "set_fill":
        set_fill(draw.app, s, a.color)
    elif op == "set_outline":
        set_outline(s, a.color, a.width_mm)
    elif op == "order_shape":
        if a.position == "front":
            s.OrderToFront()
        else:
            s.OrderToBack()
    elif op == "edit_text":
        x, y, _, _ = bounds(page, s)
        s.Text.Story.Text = a.text
        s.Text.Story.Size = a.size_pt
        place(page, s, x, y)
    else:
        raise Fault("UNKNOWN_OPERATION", "Unknown vector operation.")
    if op in {"create_path", "create_ellipse"}:
        apply_style(draw.app, s, a)
    observed = describe(page, s)
    if op in ("set_fill", "set_outline"):
        field = "fill" if op == "set_fill" else "outline"
        expected = a.color.model_dump() if a.color is not None else None
        if observed.get(field) != expected or (expected is None and observed[field + "_type"] != 0):
            raise Fault("VERIFY", "Corel did not apply the requested color.")
        if field == "outline" and expected is not None:
            check_size([observed["outline_width_mm"]], [a.width_mm], tolerance=.001)
    if op == "edit_text":
        if observed["text"] != a.text or not isclose(observed["size_pt"], a.size_pt, abs_tol=.01):
            raise Fault("VERIFY", "Corel did not apply the requested text or size.")
    if op == "create_path" and observed["closed"] != a.closed:
        raise Fault("VERIFY", "Corel returned an unexpected path closure.")
    return observed


EDITS = {"create_ellipse", "create_path", "move_shape", "resize_shape", "rotate_shape",
         "duplicate_shape", "order_shape", "edit_text", "set_fill", "set_outline"}
