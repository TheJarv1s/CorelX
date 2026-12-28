"""Native, bounded vector effects on an owned page."""
from math import radians, tan

from .draw import bounds, same
from .editing import inside, native_color, place
from .layout import row, shape
from .model import Fault, PAGE_SHAPES
from .tree import walk
from .vectors import _command_group, _is_dirty, _restore_dirty, doc_to_mm, mm_to_doc

_CONTOUR_DIRECTIONS = {"inside": 0, "outside": 1, "to_center": 2}
_CONTOUR_DIRECTION_NAMES = {v: k for k, v in _CONTOUR_DIRECTIONS.items()}
_FOUNTAIN_BLEND_TYPES = {"direct": 0, "rainbow_cw": 1, "rainbow_ccw": 2}
_CONTOUR_END_CAPS = {"butt": 0, "round": 1, "square": 2}
_CONTOUR_END_CAP_NAMES = {v: k for k, v in _CONTOUR_END_CAPS.items()}
_CONTOUR_CORNERS = {
    "bevel": 0,
    "offset_bevel": 1,
    "round": 2,
    "mitered_bevel": 3,
    "mitered_offset_bevel": 4,
    "mitered_round": 5,
}
_CONTOUR_CORNER_NAMES = {v: k for k, v in _CONTOUR_CORNERS.items()}

_LENS_TYPES = {
    "magnify": 0,
    "fish_eye": 1,
    "wireframe": 2,
    "color_limit": 3,
    "color_add": 4,
    "invert": 5,
    "brighten": 6,
    "tinted_grayscale": 7,
    "heat_map": 8,
    "transparency": 9,
    "custom_color_map": 10,
}
_LENS_TYPE_NAMES = {v: k for k, v in _LENS_TYPES.items()}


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


def _sole_effect(s, kind):
    if s.PowerClip is not None or s.Effects.Count > 1:
        raise Fault("CONTEXT", "Select a plain object or one with only the requested effect.")
    if s.Effects.Count:
        effect = s.Effects.Item(1)
        if int(effect.Type) != kind:
            raise Fault("CONTEXT", "The source has a different live effect.")
        return effect
    return None


def create_contour_effect(c, a):
    """Create a live interactive contour effect on a plain vector shape or artistic text."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 4, 6})
    if s.Type == 6 and not s.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Select a vector shape or artistic text.")
    if s.PowerClip is not None or s.Effects.Count:
        raise Fault("CONTEXT", "Select a plain shape without an attached effect or PowerClip.")
    if sum(1 for _ in walk(page.Shapes)) >= PAGE_SHAPES:
        raise Fault("LIMIT", "Test page shape limit reached.")

    out_col = native_color(c.app, a.outline_color) if a.outline_color is not None else None
    fill_col = native_color(c.app, a.fill_color) if a.fill_color is not None else None
    fill_col2 = native_color(c.app, a.fill_color2) if a.fill_color2 is not None else None
    offset_doc = mm_to_doc(c.doc, a.offset_mm)
    direction_val = _CONTOUR_DIRECTIONS[a.direction]
    end_cap_val = _CONTOUR_END_CAPS[a.end_cap]
    corner_val = _CONTOUR_CORNERS[a.corner_type]

    was_dirty = _is_dirty(c.doc)
    effect = None
    try:
        with _command_group(c.doc, "create contour effect"):
            effect = s.CreateContour(
                direction_val,
                offset_doc,
                a.steps,
                _FOUNTAIN_BLEND_TYPES[a.blend_type],
                out_col,
                fill_col,
                fill_col2,
                a.spacing_accel,
                a.color_accel,
                end_cap_val,
                corner_val,
                float(a.miter_limit),
            )
            if effect is None or int(effect.Type) != 6:
                raise Fault("VERIFY", "CorelDRAW did not create a live contour effect.")
            contour = effect.Contour
            group = contour.ContourGroup
            if group is None:
                raise Fault("VERIFY", "Contour effect did not produce a contour group.")
            contour_bounds = bounds(page, group)
            if a.direction == "outside":
                try:
                    inside(page, *contour_bounds)
                except Fault:
                    try:
                        effect.Clear()
                    except Exception:
                        pass
                    _restore_dirty(c.doc, was_dirty)
                    raise
    except Fault:
        raise
    except Exception:
        if effect is not None:
            try:
                effect.Clear()
            except Exception:
                pass
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Contour effect creation failed mid-mutation; inspect document state.") from None

    actual_dir = int(contour.Direction)
    actual_steps = int(contour.Steps)
    # In CorelDRAW v26, cdrContourToCenter (2) computes Steps automatically from offset_mm.
    steps_ok = actual_steps >= 1 if a.direction == "to_center" else actual_steps == a.steps
    if actual_dir != direction_val or not steps_ok:
        try:
            effect.Clear()
        except Exception:
            pass
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "CorelDRAW returned different contour direction or step count.")

    return {
        **row(page, s),
        "contour_group_id": group.StaticID,
        "contour_bounds_mm": list(contour_bounds),
        "direction": _CONTOUR_DIRECTION_NAMES.get(int(contour.Direction), a.direction),
        "offset_mm": doc_to_mm(c.doc, contour.Offset),
        "steps": int(contour.Steps),
        "end_cap": _CONTOUR_END_CAP_NAMES.get(int(contour.EndCapType), a.end_cap),
        "corner_type": _CONTOUR_CORNER_NAMES.get(int(contour.CornerType), a.corner_type),
    }


def set_lens_effect(c, a):
    """Create, update, or remove a native live lens effect on a vector shape."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 4})
    existing = _sole_effect(s, 9)
    was_dirty = _is_dirty(c.doc)

    if not a.enabled:
        if existing is None:
            return {**row(page, s), "enabled": False, "lens_type": None}
        try:
            with _command_group(c.doc, "clear lens effect"):
                s.ClearEffect(9)
        except Fault:
            raise
        except Exception:
            _restore_dirty(c.doc, was_dirty)
            raise Fault("MUTATION_UNCERTAIN", "Clearing lens effect failed mid-mutation; inspect document state.") from None
        if _sole_effect(s, 9) is not None:
            raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not clear the lens effect.")
        return {**row(page, s), "enabled": False, "lens_type": None}

    lens_val = _LENS_TYPES[a.lens_type]
    c1 = native_color(c.app, a.color1) if a.color1 is not None else None
    c2 = native_color(c.app, a.color2) if a.color2 is not None else None
    palette_val = _FOUNTAIN_BLEND_TYPES[a.color_map_palette]

    try:
        with _command_group(c.doc, "set lens effect"):
            if existing is None:
                effect = s.CreateLens(
                    lens_val,
                    float(a.rate_or_magnification),
                    c1,
                    c2,
                    palette_val,
                )
            else:
                lens = existing.Lens
                lens.Type = lens_val
                if a.lens_type == "magnify":
                    lens.Magnification = float(a.rate_or_magnification)
                else:
                    lens.Rate = int(round(a.rate_or_magnification))
                if c1 is not None:
                    if a.lens_type == "custom_color_map":
                        lens.FromColor = c1
                    else:
                        lens.Color = c1
                if c2 is not None and a.lens_type == "custom_color_map":
                    lens.ToColor = c2
                if a.lens_type == "custom_color_map":
                    lens.ColorMapPalette = palette_val
                effect = existing
    except Fault:
        raise
    except Exception:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Lens effect update failed mid-mutation; inspect document state.") from None

    if effect is None or int(effect.Type) != 9:
        raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain a live lens effect.")
    lens = effect.Lens
    if int(lens.Type) != lens_val:
        raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain the requested lens type.")

    return {
        **row(page, s),
        "enabled": True,
        "lens_type": _LENS_TYPE_NAMES.get(int(lens.Type), a.lens_type),
        "rate": int(lens.Rate),
        "magnification": float(lens.Magnification),
        "frozen": bool(lens.Frozen),
    }
