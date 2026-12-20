"""Native, bounded vector effects on an owned page."""
from math import radians, tan

from .draw import bounds, same
from .editing import inside, place
from .layout import row, shape
from .model import Fault
from .tree import walk


def plain(doc, sid):
    s = shape(doc, sid, {1, 2, 3})
    if s.PowerClip is not None or s.Effects.Count:
        raise Fault("CONTEXT", "Select a plain vector without an attached effect or clip.")
    return s


def skew_shape(c, a):
    """Shear a plain rectangle, ellipse or curve by a relative angle on one axis. Keep the bounding box's top-left position."""
    page = c.doc.ActivePage
    s = plain(c.doc, a.shape_id)
    x, y, w, h = bounds(page, s)
    factor = abs(tan(radians(a.angle_deg)))
    horizontal = a.axis == "horizontal"
    inside(page, x, y, w + (h * factor if horizontal else 0), h + (0 if horizontal else w * factor))
    s.Skew(a.angle_deg if horizontal else 0, 0 if horizontal else a.angle_deg)
    place(page, s, x, y)
    return {**row(page, s), "axis": a.axis, "applied_deg": a.angle_deg, "absolute_skew_deg": s.AbsoluteSkew}


def blend_budget(page, extra_steps, new_group=False):
    objects = list(walk(page.Shapes))
    if new_group and len(objects) >= 100:
        raise Fault("LIMIT", "Test page has reached its object limit.")
    total = sum(s.Effect.Blend.Steps for s, _, kind, _, _ in objects if kind == 10)
    if total + extra_steps > 256:
        raise Fault("LIMIT", "At most 256 intermediate blend steps per page.")


def checked_blend(page, group, steps, endpoints):
    result = row(page, group)
    observed = {result["start_id"], result["end_id"]}
    if observed != endpoints or result["steps"] != steps or group.Shapes.Count != steps:
        raise Fault("VERIFY", "The native blend does not match the requested endpoints and steps.")
    return result


def create_blend(c, a):
    """Create a live straight-line blend between shape_id and target_id on one layer. Return the group ID and Corel's actual start_id and end_id."""
    page = c.doc.ActivePage
    if a.shape_id == a.target_id:
        raise Fault("GEOMETRY", "Select two distinct blend endpoints.")
    start, end = plain(c.doc, a.shape_id), plain(c.doc, a.target_id)
    if not same(start.Layer, end.Layer):
        raise Fault("CONTEXT", "Blend endpoints must share an editable layer.")
    for endpoint in (start, end):
        inside(page, *bounds(page, endpoint))
    blend_budget(page, a.steps, new_group=True)
    # Corel assigns native start/end roles. pywin32 requires an explicit null path.
    effect = end.CreateBlend(start, a.steps, 0, 0, 0, 0, False, None)
    return checked_blend(page, effect.Blend.BlendGroup, a.steps, {a.shape_id, a.target_id})


def set_blend_steps(c, a):
    """Change the number of intermediate shapes in a live blend using the blend group's shape_id."""
    page = c.doc.ActivePage
    group = shape(c.doc, a.shape_id, {10})
    blend = group.Effect.Blend
    start, end = blend.StartShape.StaticID, blend.EndShape.StaticID
    blend_budget(page, a.steps - blend.Steps)
    blend.Steps = a.steps
    result = checked_blend(page, group, a.steps, {start, end})
    if result["start_id"] != start:
        raise Fault("VERIFY", "The blend direction changed while setting its steps.")
    return result


def set_overprint(c, a):
    """Set independent fill and outline overprints on vector artwork or text. False requests knockout. Omitted channels retain their state."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 6})
    if (a.fill and not s.Fill.Type) or (a.outline and not s.Outline.Type):
        raise Fault("NO_PAINT", "A visible paint is required to enable its overprint.")
    fill = bool(s.OverprintFill) if a.fill is None else a.fill
    outline = bool(s.OverprintOutline) if a.outline is None else a.outline
    if a.fill is not None:
        s.OverprintFill = fill
    if a.outline is not None:
        s.OverprintOutline = outline
    actual = bool(s.OverprintFill), bool(s.OverprintOutline)
    if actual != (fill, outline):
        raise Fault("VERIFY", "Corel did not retain the requested overprint flags.")
    return {**row(c.doc.ActivePage, s), "overprint_fill": actual[0], "overprint_outline": actual[1]}
