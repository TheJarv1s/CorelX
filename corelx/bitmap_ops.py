"""Native v26 embedded-bitmap resampling, color-mode conversion, and PowerTRACE vectorization."""
from math import isclose

from .color_ops import PALETTE_IDS
from .draw import bounds, find_top_level, items
from .layout import row, shape
from .model import Fault, PAGE_SHAPES
from .tree import walk
from .vectors import _command_group, _delete_quietly, _is_dirty, _restore_dirty

MAX_BITMAP_PIXELS = 16_000_000

_BITMAP_MODES = {
    "grayscale": 2,
    "rgb": 4,
    "cmyk": 5,
    "lab": 7,
}
_BITMAP_MODE_NAMES = {v: k for k, v in _BITMAP_MODES.items()}

_TRACE_TYPES = {
    "line_art": 1,
    "logo": 2,
    "detailed_logo": 3,
    "clipart": 4,
    "low_quality_image": 5,
    "high_quality_image": 6,
    "technical": 7,
    "line_drawing": 8,
}

_TRACE_COLOR_MODES = {
    "cmyk": 2,
    "rgb": 5,
    "gray": 9,
    "mixed": 99,
}


def _embedded_bitmap(doc, shape_id):
    s = shape(doc, shape_id, {5})
    if bool(s.Bitmap.ExternallyLinked):
        raise Fault("BITMAP_LINK", "Externally linked bitmaps are not supported; embed the bitmap first.")
    return s


def _check_pixel_budget(cur_w, cur_h, w_mm, h_mm, cur_rx, cur_ry, a):
    if a.width_px > 0 and a.height_px > 0:
        est_w, est_h = a.width_px, a.height_px
    elif a.width_px > 0:
        est_w = a.width_px
        est_h = max(1, round(cur_h * (a.width_px / cur_w))) if cur_w > 0 else cur_h
    elif a.height_px > 0:
        est_h = a.height_px
        est_w = max(1, round(cur_w * (a.height_px / cur_h))) if cur_h > 0 else cur_w
    else:
        est_w, est_h = cur_w, cur_h
    if est_w * est_h > MAX_BITMAP_PIXELS:
        raise Fault("LIMIT", "Resampled bitmap exceeds the 16 million pixel budget.")

    if a.resolution_x_dpi > 0.0 or a.resolution_y_dpi > 0.0:
        rx = a.resolution_x_dpi if a.resolution_x_dpi > 0.0 else (a.resolution_y_dpi or cur_rx)
        ry = a.resolution_y_dpi if a.resolution_y_dpi > 0.0 else (a.resolution_x_dpi or cur_ry)
        dpi_w = max(1, round(w_mm * rx / 25.4))
        dpi_h = max(1, round(h_mm * ry / 25.4))
        if dpi_w * dpi_h > MAX_BITMAP_PIXELS:
            raise Fault("LIMIT", "Resampled bitmap DPI exceeds the 16 million pixel budget.")


def resample_bitmap(c, a):
    """Resample an embedded bitmap in place by pixel dimensions and/or DPI within the 16 MP pixel budget."""
    page = c.doc.ActivePage
    s = _embedded_bitmap(c.doc, a.shape_id)
    bmp = s.Bitmap
    cur_w, cur_h = int(bmp.SizeWidth), int(bmp.SizeHeight)
    cur_rx, cur_ry = float(bmp.ResolutionX), float(bmp.ResolutionY)
    _, _, w_mm, h_mm = bounds(page, s)
    _check_pixel_budget(cur_w, cur_h, w_mm, h_mm, cur_rx, cur_ry, a)
    orig_left, orig_top = s.LeftX, s.TopY
    orig_w_doc, orig_h_doc = s.SizeWidth, s.SizeHeight
    preserve_bounds = (a.width_px > 0 or a.height_px > 0) and a.resolution_x_dpi == 0.0 and a.resolution_y_dpi == 0.0

    was_dirty = _is_dirty(c.doc)
    try:
        with _command_group(c.doc, "resample bitmap"):
            bmp.Resample(
                a.width_px,
                a.height_px,
                bool(a.anti_alias),
                float(a.resolution_x_dpi),
                float(a.resolution_y_dpi),
            )
            if preserve_bounds:
                # CorelDRAW v26 keeps DPI constant when only pixel dimensions are supplied,
                # shrinking or enlarging physical bounds; restore exact page geometry in place.
                s.SetSize(orig_w_doc, orig_h_doc)
                s.SetPosition(orig_left, orig_top)
    except Fault:
        raise
    except Exception:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Bitmap resample failed mid-mutation; inspect document state.") from None

    new_w, new_h = int(s.Bitmap.SizeWidth), int(s.Bitmap.SizeHeight)
    new_rx, new_ry = float(s.Bitmap.ResolutionX), float(s.Bitmap.ResolutionY)
    if new_w <= 0 or new_h <= 0:
        raise Fault("MUTATION_UNCERTAIN", "Bitmap reported non-positive pixel dimensions after resample.")
    if a.width_px > 0 and abs(new_w - a.width_px) > 1:
        raise Fault("MUTATION_UNCERTAIN", "Bitmap width_px did not match requested resample target.")
    if a.height_px > 0 and abs(new_h - a.height_px) > 1:
        raise Fault("MUTATION_UNCERTAIN", "Bitmap height_px did not match requested resample target.")
    if a.resolution_x_dpi > 0.0 and not isclose(new_rx, a.resolution_x_dpi, abs_tol=1.0):
        raise Fault("MUTATION_UNCERTAIN", "Bitmap resolution_x_dpi did not match requested resample target.")
    if a.resolution_y_dpi > 0.0 and not isclose(new_ry, a.resolution_y_dpi, abs_tol=1.0):
        raise Fault("MUTATION_UNCERTAIN", "Bitmap resolution_y_dpi did not match requested resample target.")

    return {
        **row(page, s),
        "size_px": [new_w, new_h],
        "resolution_dpi": [new_rx, new_ry],
        "anti_alias": bool(a.anti_alias),
    }


def convert_bitmap_mode(c, a):
    """Convert an embedded bitmap's color mode in place to grayscale, rgb, cmyk, or lab."""
    page = c.doc.ActivePage
    s = _embedded_bitmap(c.doc, a.shape_id)
    target_mode = _BITMAP_MODES[a.mode]
    previous_mode = int(s.Bitmap.Mode)

    was_dirty = _is_dirty(c.doc)
    try:
        with _command_group(c.doc, "convert bitmap mode"):
            s.Bitmap.ConvertTo(target_mode)
    except Fault:
        raise
    except Exception:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Bitmap mode conversion failed mid-mutation; inspect document state.") from None

    actual_mode = int(s.Bitmap.Mode)
    if actual_mode != target_mode:
        raise Fault("MUTATION_UNCERTAIN", "CorelDRAW did not retain the requested bitmap color mode.")

    return {
        **row(page, s),
        "previous_mode": previous_mode,
        "mode": actual_mode,
        "mode_name": _BITMAP_MODE_NAMES.get(actual_mode, a.mode),
    }


def trace_bitmap_copy(c, a):
    """Vectorize an embedded bitmap into editable curves using PowerTRACE while preserving the original bitmap."""
    page = c.doc.ActivePage
    s = _embedded_bitmap(c.doc, a.shape_id)
    existing_count = sum(1 for _ in walk(page.Shapes))
    if existing_count >= PAGE_SHAPES:
        raise Fault("LIMIT", "Test page shape limit reached.")

    was_dirty = _is_dirty(c.doc)
    created = []
    try:
        with _command_group(c.doc, "trace bitmap copy"):
            settings = s.Bitmap.Trace(
                _TRACE_TYPES[a.trace_type],
                a.smoothing,
                a.detail_level_percent,
                _TRACE_COLOR_MODES[a.color_mode],
                PALETTE_IDS[a.palette_id],
                a.color_count,
                False,  # DeleteOriginalObject is always False
                bool(a.remove_background),
                bool(a.remove_entire_back_color),
            )
            if settings is None:
                _restore_dirty(c.doc, was_dirty)
                raise Fault("EMPTY_RESULT", "CorelDRAW did not return trace settings.")
            traced = settings.Finish()
            created = items(traced) if traced is not None else []
            if not created:
                _restore_dirty(c.doc, was_dirty)
                raise Fault("EMPTY_RESULT", "Bitmap trace produced no vector shapes.")
            try:
                total_after = sum(1 for _ in walk(page.Shapes))
            except Fault:
                total_after = PAGE_SHAPES + 1
            if total_after > PAGE_SHAPES:
                for obj in created:
                    _delete_quietly(obj)
                _restore_dirty(c.doc, was_dirty)
                raise Fault("LIMIT", "Traced result exceeds page shape budget.")
    except Fault:
        raise
    except Exception:
        for obj in created:
            _delete_quietly(obj)
        _restore_dirty(c.doc, was_dirty)
        raise Fault("MUTATION_UNCERTAIN", "Bitmap trace failed mid-mutation; inspect document state.") from None

    created_ids = [obj.StaticID for obj in created]
    if a.shape_id in created_ids or find_top_level(page, a.shape_id) is None:
        raise Fault("MUTATION_UNCERTAIN", "Source bitmap was not preserved during trace.")

    return {
        "source_id": a.shape_id,
        "shape_id": created_ids[0],
        "created_ids": created_ids,
        "created_count": len(created_ids),
        "trace_type": a.trace_type,
        "source_preserved": True,
        "shapes": [row(page, obj) for obj in created[:20]],
    }


HANDLERS = {
    fn.__name__: fn
    for fn in (resample_bitmap, convert_bitmap_mode, trace_bitmap_copy)
}
