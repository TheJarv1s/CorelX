"""Native v26 spot/palette color, fountain transparency, and tone-adjustment operations."""
from .layout import row, shape
from .model import Fault
from .vectors import _command_group, _is_dirty, _restore_dirty

PALETTE_IDS = {
    "custom": 0,
    "trumatch": 1,
    "pantone_process": 2,
    "pantone_corel8": 3,
    "uniform": 7,
    "focoltone": 8,
    "spectramaster": 9,
    "toyo": 10,
    "dic": 11,
    "lab": 13,
    "user_inks": 16,
    "hks": 23,
    "web_safe": 25,
    "pantone_metallic": 30,
    "pantone_pastel_coated": 31,
    "pantone_pastel_uncoated": 32,
    "pantone_hex_coated": 33,
    "pantone_hex_uncoated": 34,
    "pantone_matte": 35,
    "pantone_coated": 36,
    "pantone_uncoated": 37,
    "pantone_process_euro": 38,
    "pantone_solid2process_euro": 39,
    "svg": 40,
}

_FOUNTAIN_TYPES = {
    "linear": 1,
    "radial": 2,
    "conical": 3,
    "square": 4,
}
_FOUNTAIN_TYPE_NAMES = {v: k for k, v in _FOUNTAIN_TYPES.items()}

_MERGE_MODES = {
    "normal": 0,
    "and": 1,
    "or": 2,
    "xor": 3,
    "invert": 6,
    "add": 7,
    "subtract": 8,
    "multiply": 9,
    "divide": 10,
    "if_lighter": 11,
    "if_darker": 12,
    "texturize": 13,
    "color": 14,
    "hue": 15,
    "saturation": 16,
    "lightness": 17,
    "red": 18,
    "green": 19,
    "blue": 20,
    "difference": 24,
    "behind": 27,
    "screen": 28,
    "overlay": 29,
    "softlight": 30,
    "hardlight": 31,
    "dodge": 33,
    "burn": 34,
    "exclusion": 36,
}
_MERGE_MODE_NAMES = {v: k for k, v in _MERGE_MODES.items()}

_APPLIED_TO = {
    "fill": 0,
    "outline": 1,
    "both": 2,
}
_APPLIED_TO_NAMES = {v: k for k, v in _APPLIED_TO.items()}


def _opt_attr(obj, name, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _read_spot_color(color):
    if color is None:
        return None
    ctype = int(color.Type)
    is_spot = bool(_opt_attr(color, "IsSpot", False))
    info = {
        "color_type": ctype,
        "is_spot": is_spot,
    }
    if is_spot:
        info["spot_color_name"] = str(_opt_attr(color, "SpotColorName", "") or "")
        spot_id = _opt_attr(color, "SpotColorID", None)
        if spot_id is not None:
            info["spot_color_id"] = int(spot_id)
    if bool(_opt_attr(color, "IsTintable", is_spot)):
        tint = _opt_attr(color, "Tint", None)
        if tint is not None:
            info["tint"] = int(tint)
    pid = _opt_attr(color, "PaletteID", None)
    if pid is not None:
        info["palette_id"] = int(pid)
    pidx = _opt_attr(color, "PaletteIndex", None)
    if pidx is not None:
        info["palette_index"] = int(pidx)
    name = _opt_attr(color, "Name", None)
    if callable(name):
        try:
            info["name"] = str(name(False) or "")
        except Exception:
            pass
    elif isinstance(name, str):
        info["name"] = name
    return info


def _validate_created_color(info, a):
    if info is None or info["color_type"] == 0:
        raise Fault("COLOR", "CorelDRAW returned an empty or invalid color.")
    if a.mode == "registration":
        if info["color_type"] != 20:
            raise Fault("COLOR", "CorelDRAW did not return a registration color (type 20).")
        return
    if a.mode == "by_name":
        if not info["is_spot"] or not info.get("spot_color_name", "").strip():
            raise Fault("COLOR", "CorelDRAW returned an empty or non-spot color for the requested palette/name.")
        if info.get("tint") is not None and info["tint"] != a.tint:
            raise Fault("COLOR", "CorelDRAW did not retain the requested spot tint.")
        return
    # fixed mode
    expected_pid = PALETTE_IDS[a.palette_id]
    if expected_pid != 0 and info.get("palette_id", 0) == 0 and not info["is_spot"]:
        raise Fault("COLOR", "CorelDRAW returned an unmapped color for the requested fixed palette.")
    if info.get("tint") is not None and info["tint"] != a.tint:
        raise Fault("COLOR", "CorelDRAW did not retain the requested tint.")


def set_spot_color(c, a):
    """Apply a fixed-palette, named spot, or registration color to fill, outline, or both on a vector or text shape."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 4, 6})
    if a.target in ("outline", "both") and a.outline_width_mm is None and not s.Outline.Type:
        raise Fault("OUTLINE", "Apply an outline first or supply outline_width_mm.")
    try:
        if a.mode == "fixed":
            color = c.app.CreateFixedColor(PALETTE_IDS[a.palette_id], a.palette_index, a.tint)
        elif a.mode == "by_name":
            color = c.app.CreateSpotColorByName(a.palette_identifier, a.spot_color_name, a.tint)
        else:
            color = c.app.CreateRegistrationColor()
    except Fault:
        raise
    except Exception:
        raise Fault("COLOR", "CorelDRAW failed to construct the requested spot or palette color.") from None

    created = _read_spot_color(color)
    _validate_created_color(created, a)

    was_dirty = _is_dirty(c.doc)
    try:
        with _command_group(c.doc, "set spot color"):
            if a.target in ("fill", "both"):
                s.Fill.ApplyUniformFill(color)
            if a.target in ("outline", "both"):
                if a.outline_width_mm is not None:
                    s.Outline.Width = a.outline_width_mm
                s.Outline.Color = color
    except Fault:
        raise
    except Exception:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Spot color application failed mid-mutation; inspect document state.") from None

    readback = {}
    if a.target in ("fill", "both"):
        if int(s.Fill.Type) != 1:
            raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain uniform fill after spot color assignment.")
        fill_info = _read_spot_color(s.Fill.UniformColor)
        try:
            _validate_created_color(fill_info, a)
        except Fault:
            raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain the expected fill spot/palette color.") from None
        readback["fill"] = fill_info
    if a.target in ("outline", "both"):
        if not s.Outline.Type:
            raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain outline after spot color assignment.")
        outline_info = _read_spot_color(s.Outline.Color)
        try:
            _validate_created_color(outline_info, a)
        except Fault:
            raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain the expected outline spot/palette color.") from None
        readback["outline"] = outline_info

    return {
        **row(page, s),
        "mode": a.mode,
        "target": a.target,
        "color": readback.get("fill") or readback.get("outline"),
        "channels": readback,
    }


def set_fountain_transparency(c, a):
    """Apply a native linear, radial, conical, or square fountain transparency with explicit blend mode and target channels."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 4, 5, 6})
    if s.Type == 5 and bool(s.Bitmap.ExternallyLinked):
        raise Fault("BITMAP_LINK", "Externally linked bitmaps cannot be modified.")

    target_type = _FOUNTAIN_TYPES[a.type]
    target_merge = _MERGE_MODES[a.merge_mode]
    target_applied = _APPLIED_TO[a.applied_to]
    was_dirty = _is_dirty(c.doc)
    try:
        with _command_group(c.doc, "set fountain transparency"):
            tr = s.Transparency
            fountain = tr.ApplyFountainTransparency(
                a.start_pct,
                a.end_pct,
                target_type,
                float(a.angle_deg),
                a.steps,
                a.edge_pad,
                a.midpoint,
                float(a.center_offset_x_pct),
                float(a.center_offset_y_pct),
            )
            # CorelDRAW v26 resets MergeMode/AppliedTo during ApplyFountainTransparency; assign strictly after.
            tr.MergeMode = target_merge
            tr.AppliedTo = target_applied
    except Fault:
        raise
    except Exception:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Fountain transparency failed mid-mutation; inspect document state.") from None

    tr = s.Transparency
    actual_tr_type = int(tr.Type)
    actual_merge = int(tr.MergeMode)
    actual_applied = int(tr.AppliedTo)
    if actual_tr_type != 2 or actual_merge != target_merge or actual_applied != target_applied:
        raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain fountain transparency, merge mode, or target channels.")
    ff = fountain if fountain is not None else tr.Fountain
    return {
        **row(page, s),
        "transparency_type": "fountain",
        "type": _FOUNTAIN_TYPE_NAMES.get(int(ff.Type), a.type),
        "start_pct": int(tr.Start),
        "end_pct": int(tr.End),
        "angle_deg": float(ff.Angle),
        "steps": int(ff.Steps),
        "edge_pad": int(ff.EdgePad),
        "midpoint": int(ff.MidPoint),
        "center_offset_x_pct": float(ff.CenterOffsetX),
        "center_offset_y_pct": float(ff.CenterOffsetY),
        "merge_mode": _MERGE_MODE_NAMES.get(actual_merge, a.merge_mode),
        "applied_to": _APPLIED_TO_NAMES.get(actual_applied, a.applied_to),
    }


def adjust_color_tone(c, a):
    """Apply native BCI, HSL, Color Balance, or Gamma color tone adjustment in place on a vector, text, or embedded bitmap shape."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 4, 5, 6})
    if s.Type == 5 and bool(s.Bitmap.ExternallyLinked):
        raise Fault("BITMAP_LINK", "Externally linked bitmaps cannot be modified in place.")

    was_dirty = _is_dirty(c.doc)
    try:
        with _command_group(c.doc, "adjust color tone"):
            if a.mode == "bci":
                b = int(a.brightness or 0)
                ct = int(a.contrast or 0)
                it = int(a.intensity or 0)
                # Strictly positional: VGCoreAuto.tlb v26.2 spells the first parameter "Brighness".
                s.ApplyEffectBCI(b, ct, it)
                params = {"brightness": b, "contrast": ct, "intensity": it}
            elif a.mode == "hsl":
                h = int(a.hue or 0)
                sat = int(a.saturation or 0)
                light = int(a.lightness or 0)
                s.ApplyEffectHSL(h, sat, light)
                params = {"hue": h, "saturation": sat, "lightness": light}
            elif a.mode == "color_balance":
                cr = int(a.cyan_red or 0)
                mg = int(a.magenta_green or 0)
                yb = int(a.yellow_blue or 0)
                s.ApplyEffectColorBalance(
                    cr, mg, yb,
                    bool(a.shadows), bool(a.midtones), bool(a.highlights), bool(a.preserve_luminance),
                )
                params = {
                    "cyan_red": cr,
                    "magenta_green": mg,
                    "yellow_blue": yb,
                    "shadows": bool(a.shadows),
                    "midtones": bool(a.midtones),
                    "highlights": bool(a.highlights),
                    "preserve_luminance": bool(a.preserve_luminance),
                }
            else:
                g = float(a.gamma)
                s.ApplyEffectGamma(g)
                params = {"gamma": g}
    except Fault:
        raise
    except Exception:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Color tone adjustment failed mid-mutation; inspect document state.") from None

    return {
        **row(page, s),
        "mode": a.mode,
        "parameters": params,
    }


HANDLERS = {
    fn.__name__: fn
    for fn in (set_spot_color, set_fountain_transparency, adjust_color_tone)
}
