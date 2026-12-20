"""Editable column layout and native effects on guarded scratch documents."""
from .draw import bounds, check_size, items, same
from .editing import column_geometry, envelope_points, inside, native_color, shadow_info
from .layout import row, shape
from .model import Fault
from .tree import walk


def set_frame_columns(c, a):
    """Reflow one standalone paragraph frame into equal-width columns with a gutter in mm. One column with gutter 0 restores the full width."""
    s = shape(c.doc, a.shape_id, {6})
    if s.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Select a paragraph frame.")
    f = s.Text.Frame
    if s.Text.Frames.Count != 1 or f.IsInsideContainer or f.IsFittedToPath:
        raise Fault("FRAME", "Select a standalone paragraph frame.")
    old = column_geometry(f)
    total = sum(old["widths_mm"]) + sum(old["gutters_mm"])
    width = (total - a.gutter_mm * (a.columns - 1)) / a.columns
    if width < .1:
        raise Fault("GEOMETRY", "Gutters leave insufficient width for text.")
    original = s.Text.Story.Text
    dimensions = (width,) if a.columns == 1 else (width, a.gutter_mm)
    f.SetColumns(a.columns, True, dimensions)
    result = column_geometry(f)
    check_size(result["widths_mm"], [width] * a.columns)
    check_size(result["gutters_mm"], [a.gutter_mm] * (a.columns - 1))
    if result["columns"] != a.columns or s.Text.Story.Text != original:
        raise Fault("VERIFY", "The column count or story differs from the request.")
    return {**row(c.doc.ActivePage, s), **result, "overflow": bool(s.Text.Overflow)}


def sole_effect(s, kind):
    if s.PowerClip is not None or s.Effects.Count > 1:
        raise Fault("CONTEXT", "Select a plain object or one with only the requested effect.")
    if s.Effects.Count:
        effect = s.Effects.Item(1)
        if effect.Type != kind:
            raise Fault("CONTEXT", "The source has a different live effect.")
        return effect


def change_shadow(app, source, effect, a):
    color = native_color(app, a.color)
    if effect is None:
        effect = source.CreateDropShadow(0, a.opacity, a.feather, a.offset_x_mm, -a.offset_y_mm, color)
    else:
        ds = effect.DropShadow
        if ds.Type != 0:
            raise Fault("CONTEXT", "The existing shadow is not flat.")
        ds.SetOffset(a.offset_x_mm, -a.offset_y_mm)
        ds.Opacity = a.opacity
        ds.Feather = a.feather
        ds.Color = color
    return effect.DropShadow


def set_drop_shadow(c, a):
    """Create or update a native flat drop shadow on a rectangle, ellipse, curve or artistic text. Address the source shape; positive Y is down."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 6})
    if s.Type == 6 and not s.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Select a vector shape or artistic text.")
    effect = sole_effect(s, 5)
    if effect is None and sum(1 for _ in walk(page.Shapes)) >= 100:
        raise Fault("LIMIT", "Test page has reached its object limit.")
    index = next(i for i, member in enumerate(items(page.Shapes), 1) if member.StaticID == a.shape_id)
    state = c.draw.snapshot(c.doc)
    clone = c.doc.Clone()
    if same(clone, c.doc):
        raise Fault("CONTEXT", "Expected an independent measuring copy.")
    try:
        clone.Unit = c.doc.Unit
        p = clone.Pages.Item(page.Index)
        probe = p.Shapes.Item(index)
        if probe.Type != s.Type:
            raise Fault("CONTEXT", "Unexpected shadow measuring source.")
        check_size(bounds(p, probe), bounds(page, s))
        ds = change_shadow(c.app, probe, sole_effect(probe, 5), a)
        inside(p, *bounds(p, ds.ShadowGroup))
    finally:
        clone.Dirty = False
        clone.Close()
    c.draw.guard(c.doc, state)
    change_shadow(c.app, s, effect, a)
    result = shadow_info(page, s.Effects.Item(1).DropShadow)
    inside(page, *result["shadow_bounds_mm"])
    check_size([result["offset_x_mm"], result["offset_y_mm"]], [a.offset_x_mm, a.offset_y_mm])
    if (result["opacity"], result["feather"], result["color"]) != (a.opacity, a.feather, a.color.model_dump()):
        raise Fault("VERIFY", "Corel returned different shadow settings.")
    return {**row(page, s), **result}


def set_envelope(c, a):
    """Map a vector or artistic text into four clockwise page points using a native putty envelope. Calling again edits the same envelope."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 6})
    if s.Type == 6 and not s.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Select a vector shape or artistic text.")
    effect = sole_effect(s, 2)
    if min(s.SizeWidth, s.SizeHeight) <= 0:
        raise Fault("GEOMETRY", "Envelope mapping needs a two-dimensional source.")
    points = [(p.x_mm, p.y_mm) for p in a.corners]
    for x, y in points:
        inside(page, x, y)
    curve = c.doc.CreateCurve()
    x, y = points[0]
    sub = curve.CreateSubPath(page.LeftX + x, page.TopY - y)
    for x, y in points[1:]:
        sub.AppendLineSegment(page.LeftX + x, page.TopY - y)
    sub.Closed = True
    if effect is None:
        s.CreateEnvelopeFromCurve(curve, 2, True, 0)
    else:
        effect.Envelope.CopyFromCurve(curve, 2, True, 0)
    env = s.Effects.Item(1).Envelope
    observed = envelope_points(page, env)
    if len(observed) != 4 or env.Mode != 2 or not env.KeepLines:
        raise Fault("VERIFY", "Expected a native four-corner envelope.")
    # Corel may start the closed container at a different vertex.
    for actual, expected in zip(sorted(observed), sorted(points)):
        check_size(actual, expected)
    inside(page, *bounds(page, s))
    return {**row(page, s), "corners_mm": observed, "mode": "putty", "keep_lines": True}
