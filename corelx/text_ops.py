"""Native v26 typography and text-effect operations on owned CorelDRAW documents."""
from math import isclose

from .draw import same
from .editing import color_values, native_color
from .layout import row, shape
from .model import Fault
from .vectors import _command_group, _is_dirty, _restore_dirty, doc_to_mm, mm_to_doc

_TEXT_TYPE_NAMES = {
    0: "artistic",
    1: "paragraph",
    2: "artistic_fitted",
    3: "paragraph_fitted",
}
_FITTED_ORIENTATIONS = {
    "rotate": 0,
    "vertical_skew": 1,
    "horizontal_skew": 2,
    "upright": 3,
    "transform": 4,
}
_FITTED_ORIENTATION_NAMES = {v: k for k, v in _FITTED_ORIENTATIONS.items()}
_FITTED_PLACEMENTS = {"left": 0, "right": 1, "center": 2}
_FITTED_PLACEMENT_NAMES = {v: k for k, v in _FITTED_PLACEMENTS.items()}
_FITTED_VERT_PLACEMENTS = {
    "custom": 0,
    "baseline": 1,
    "ascender": 2,
    "descender": 3,
    "center": 4,
}
_FITTED_VERT_PLACEMENT_NAMES = {v: k for k, v in _FITTED_VERT_PLACEMENTS.items()}
_FITTED_QUADRANTS = {"left": 0, "right": 1, "top": 2, "bottom": 3}
_FITTED_QUADRANT_NAMES = {v: k for k, v in _FITTED_QUADRANTS.items()}

_FONT_LINES = {
    "none": 0,
    "single_thin": 1,
    "single_thin_word": 2,
    "single_thick": 3,
    "single_thick_word": 4,
    "double_thin": 5,
    "double_thin_word": 6,
}
_FONT_LINE_NAMES = {**{v: k for k, v in _FONT_LINES.items()}, 7: "mixed"}

_FONT_CASES = {"normal": 0, "small_caps": 1, "all_caps": 2}
_FONT_CASE_NAMES = {**{v: k for k, v in _FONT_CASES.items()}, 3: "mixed"}

_FONT_POSITIONS = {"normal": 0, "subscript": 1, "superscript": 2}
_FONT_POSITION_NAMES = {**{v: k for k, v in _FONT_POSITIONS.items()}, 3: "mixed"}

_LINE_SPACING_TYPES = {
    "percent_char_height": 0,
    "pt": 1,
    "percent_point_size": 2,
}
_LINE_SPACING_TYPE_NAMES = {**{v: k for k, v in _LINE_SPACING_TYPES.items()}, 3: "mixed"}

_VERTICAL_ALIGNMENTS = {"top": 0, "center": 1, "bottom": 2, "full": 3}
_VERTICAL_ALIGNMENT_NAMES = {v: k for k, v in _VERTICAL_ALIGNMENTS.items()}

_TEXT_EFFECT_NAMES = {-1: "mixed", 0: "none", 1: "bullet", 2: "drop_cap"}


def _utf16_slice(story, start, end):
    if start < 0 or end <= start or end > len(story):
        raise Fault("RANGE", "Character range [start, end) is outside the story.")
    u16_start = len(story[:start].encode("utf-16-le")) // 2
    u16_end = u16_start + len(story[start:end].encode("utf-16-le")) // 2
    return u16_start, u16_end, story[start:end]


def _paragraph_target(text, paragraph_index):
    story = text.Story
    if paragraph_index is None:
        return story
    paragraphs = story.Paragraphs
    if paragraph_index > paragraphs.Count:
        raise Fault("NOT_FOUND", "Paragraph index not found.")
    return paragraphs.Item(paragraph_index)


def _is_fitted_to_path(s):
    text = s.Text
    if text.Type in (2, 3):
        return True
    if not text.IsArtisticText and bool(text.Frame.IsFittedToPath):
        return True
    if s.Effects.Count and getattr(s.Effects, "TextOnPathEffect", None) is not None:
        return True
    return False


def _plain_paragraph_frame(s):
    if s.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Select a paragraph text frame.")
    frame = s.Text.Frame
    if frame.IsInsideContainer or frame.IsFittedToPath:
        raise Fault("FRAME", "Text frame inside a container or fitted to a path is not supported.")
    return frame


def _optional_enum_read(obj, attr, names):
    try:
        raw = int(getattr(obj, attr))
    except Exception:
        return None
    return names.get(raw, raw)


def fit_text_to_path(c, a):
    """Fit editable text to a vector path (rectangle, ellipse, curve or polygon) and configure TextOnPath placement."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    path = shape(c.doc, a.path_id, {1, 2, 3, 4})
    if a.shape_id == a.path_id or same(s, path):
        raise Fault("INVALID", "Select distinct text and path shapes.")
    if s.PowerClip is not None or path.PowerClip is not None:
        raise Fault("CONTEXT", "PowerClip containers cannot be fitted directly.")
    if _is_fitted_to_path(s):
        raise Fault("FRAME", "Text is already fitted to a path.")
    if a.quadrant is not None and path.Type == 3 and not bool(getattr(getattr(path, "Curve", None), "Closed", True)):
        raise Fault("FRAME", "Quadrant is only available when fitting text to a closed path.")
    if not s.Text.IsArtisticText:
        if s.Text.Frames.Count > 1:
            raise Fault("FRAME", "Cannot fit linked multi-frame paragraph text to a path.")
        if s.Text.Frame.IsInsideContainer:
            raise Fault("FRAME", "Cannot fit text inside a container to a path.")
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "fit text to path"):
        effect = s.Text.FitToPath(path)
        if effect is None or effect.Type != 3:
            _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create a native TextOnPath effect.")
        top = effect.TextOnPath
        try:
            if a.distance_from_path_mm is not None:
                top.DistanceFromPath = mm_to_doc(c.doc, a.distance_from_path_mm)
            if a.offset_mm is not None:
                top.Offset = mm_to_doc(c.doc, a.offset_mm)
            if a.orientation is not None:
                top.Orientation = _FITTED_ORIENTATIONS[a.orientation]
            if a.placement is not None:
                top.Placement = _FITTED_PLACEMENTS[a.placement]
            if a.vert_placement is not None:
                top.VertPlacement = _FITTED_VERT_PLACEMENTS[a.vert_placement]
            if a.place_on_other_side is not None:
                top.PlaceOnOtherSide = a.place_on_other_side
            if a.quadrant is not None:
                top.Quadrant = _FITTED_QUADRANTS[a.quadrant]
        except Exception:
            try:
                effect.Clear()
            except Exception:
                pass
            _restore_dirty(c.doc, was_dirty)
            raise
    live_eff = getattr(s.Effects, "TextOnPathEffect", None) or effect
    tp = live_eff.TextOnPath
    fitted = _is_fitted_to_path(s)
    actual_path_id = tp.Path.StaticID if tp.Path is not None else None
    if not fitted or actual_path_id != a.path_id:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "TextOnPath readback does not match the target path.")
    return {
        **row(p, s),
        "text_type": _TEXT_TYPE_NAMES.get(int(s.Text.Type), int(s.Text.Type)),
        "fitted_to_path": fitted,
        "path_id": actual_path_id,
        "distance_from_path_mm": doc_to_mm(c.doc, tp.DistanceFromPath),
        "offset_mm": doc_to_mm(c.doc, tp.Offset),
        "orientation": _optional_enum_read(tp, "Orientation", _FITTED_ORIENTATION_NAMES),
        "placement": _optional_enum_read(tp, "Placement", _FITTED_PLACEMENT_NAMES),
        "vert_placement": _optional_enum_read(tp, "VertPlacement", _FITTED_VERT_PLACEMENT_NAMES),
        "place_on_other_side": bool(tp.PlaceOnOtherSide),
        "quadrant": _optional_enum_read(tp, "Quadrant", _FITTED_QUADRANT_NAMES),
    }


def _normalize_line_breaks(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x0b", "\n")


def convert_text_kind(c, a):
    """Convert standalone editable text between artistic and paragraph kinds, preserving the complete story."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    text = s.Text
    if s.PowerClip is not None:
        raise Fault("CONTEXT", "PowerClip text containers cannot be converted.")
    if _is_fitted_to_path(s):
        raise Fault("FRAME", "Cannot convert text fitted to a path.")
    if not text.IsArtisticText:
        if text.Frames.Count > 1:
            raise Fault("FRAME", "Cannot convert linked multi-frame paragraph text.")
        if text.Frame.IsInsideContainer:
            raise Fault("FRAME", "Cannot convert text inside a container.")
        if a.target == "artistic" and bool(text.Overflow):
            raise Fault("FRAME", "Cannot convert overflowing paragraph text to artistic text without losing content.")
    original = text.Story.Text
    want_artistic = a.target == "artistic"
    if bool(text.IsArtisticText) == want_artistic:
        return {
            **row(p, s),
            "text_type": _TEXT_TYPE_NAMES.get(int(text.Type), int(text.Type)),
            "is_artistic": bool(text.IsArtisticText),
            "text": original,
            "changed": False,
        }
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "convert text kind"):
        if want_artistic:
            text.ConvertToArtistic()
        else:
            text.ConvertToParagraph()
    converted = text.Story.Text
    if bool(text.IsArtisticText) != want_artistic or _normalize_line_breaks(converted) != _normalize_line_breaks(original):
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "Text conversion did not match the requested kind or altered the story.")
    return {
        **row(p, s),
        "text_type": _TEXT_TYPE_NAMES.get(int(text.Type), int(text.Type)),
        "is_artistic": bool(text.IsArtisticText),
        "text": converted,
        "changed": True,
    }


def _read_range_fill(text, u16_start, observed):
    if observed.Fill.Type == 1:
        return color_values(observed.Fill.UniformColor)
    raw = observed.Text
    if not any(ch in raw for ch in ("\r", "\n", "\x0b")):
        return None
    colors = []
    offset = 0
    seg_start = None
    for ch in raw:
        ch_len = len(ch.encode("utf-16-le")) // 2
        if ch in ("\r", "\n", "\x0b"):
            if seg_start is not None:
                sub = text.Range(u16_start + seg_start, u16_start + offset)
                if sub.Fill.Type != 1:
                    return None
                colors.append(color_values(sub.Fill.UniformColor))
                seg_start = None
        elif seg_start is None:
            seg_start = offset
        offset += ch_len
    if seg_start is not None:
        sub = text.Range(u16_start + seg_start, u16_start + offset)
        if sub.Fill.Type != 1:
            return None
        colors.append(color_values(sub.Fill.UniformColor))
    if colors and all(c == colors[0] for c in colors):
        return colors[0]
    return None


def format_text_range(c, a):
    """Style a 0-based [start, end) Python character range inside editable text (converted to UTF-16 offsets for COM)."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    original = s.Text.Story.Text
    u16_start, u16_end, expected_text = _utf16_slice(original, a.start, a.end)
    span = s.Text.Range(u16_start, u16_end)
    if span is None or span.Text != expected_text:
        raise Fault("RANGE", "Corel returned a different character range.")
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "format text range"):
        if a.font is not None:
            span.Font = a.font
        if a.size_pt is not None:
            span.Size = float(a.size_pt)
        if a.bold is not None:
            span.Bold = a.bold
        if a.italic is not None:
            span.Italic = a.italic
        if a.underline is not None:
            span.Underline = _FONT_LINES[a.underline]
        if a.strikethru is not None:
            span.Strikethru = _FONT_LINES[a.strikethru]
        if a.case is not None:
            span.Case = _FONT_CASES[a.case]
        if a.position is not None:
            span.Position = _FONT_POSITIONS[a.position]
        if a.char_spacing is not None:
            span.CharSpacing = float(a.char_spacing)
        if a.range_kerning is not None:
            span.RangeKerning = int(a.range_kerning)
        if a.fill is not None:
            span.Fill.ApplyUniformFill(native_color(c.app, a.fill))
    observed = s.Text.Range(u16_start, u16_end)
    fill_out = _read_range_fill(s.Text, u16_start, observed)
    if (
        s.Text.Story.Text != original
        or observed.Text != expected_text
        or (a.font is not None and observed.Font.casefold() != a.font.casefold())
        or (a.size_pt is not None and not isclose(float(observed.Size), a.size_pt, abs_tol=0.02))
        or (a.bold is not None and bool(observed.Bold) != a.bold)
        or (a.italic is not None and bool(observed.Italic) != a.italic)
        or (a.underline is not None and int(observed.Underline) != _FONT_LINES[a.underline])
        or (a.strikethru is not None and int(observed.Strikethru) != _FONT_LINES[a.strikethru])
        or (a.case is not None and int(observed.Case) != _FONT_CASES[a.case])
        or (a.position is not None and int(observed.Position) != _FONT_POSITIONS[a.position])
        or (a.char_spacing is not None and not isclose(float(observed.CharSpacing), a.char_spacing, abs_tol=0.05))
        or (a.range_kerning is not None and int(observed.RangeKerning) != a.range_kerning)
        or (a.fill is not None and fill_out != a.fill.model_dump())
    ):
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "The formatted text range did not match Corel's readback.")
    return {
        **row(p, s),
        "start": a.start,
        "end": a.end,
        "text": observed.Text,
        "font": observed.Font,
        "size_pt": float(observed.Size),
        "bold": bool(observed.Bold),
        "italic": bool(observed.Italic),
        "underline": _FONT_LINE_NAMES.get(int(observed.Underline), int(observed.Underline)),
        "strikethru": _FONT_LINE_NAMES.get(int(observed.Strikethru), int(observed.Strikethru)),
        "case": _FONT_CASE_NAMES.get(int(observed.Case), int(observed.Case)),
        "position": _FONT_POSITION_NAMES.get(int(observed.Position), int(observed.Position)),
        "char_spacing": float(observed.CharSpacing),
        "range_kerning": int(observed.RangeKerning),
        "fill": fill_out,
        "overflow": False if s.Text.IsArtisticText else bool(s.Text.Overflow),
    }


def set_paragraph_spacing(c, a):
    """Set line spacing, before/after paragraph spacing, and mm indents on a whole story or one 1-based paragraph."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    has_indents = any(v is not None for v in (a.first_line_indent_mm, a.left_indent_mm, a.right_indent_mm))
    if has_indents and s.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Paragraph indents require paragraph text.")
    rng = _paragraph_target(s.Text, a.paragraph_index)
    needs_line_call = any(v is not None for v in (a.line_spacing_type, a.line_spacing, a.para_before, a.para_after))
    spacing_type = None
    if needs_line_call:
        if a.line_spacing_type is not None:
            spacing_type = _LINE_SPACING_TYPES[a.line_spacing_type]
        else:
            current = int(rng.LineSpacingType)
            if current not in (0, 1, 2):
                raise Fault("MIXED_SPACING", "LineSpacingType is mixed; specify line_spacing_type explicitly.")
            spacing_type = current
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "set paragraph spacing"):
        if needs_line_call:
            ls = float(a.line_spacing) if a.line_spacing is not None else -1.0
            pb = float(a.para_before) if a.para_before is not None else -1.0
            pa = float(a.para_after) if a.para_after is not None else -1.0
            paragraphs = getattr(rng, "Paragraphs", None) if a.paragraph_index is None else None
            # CorelDRAW v26.2 drops non-sentinel parameters on paragraphs 2..N when
            # Story.SetLineSpacing receives any -1.0 ("unchanged") sentinel.
            if paragraphs is not None and paragraphs.Count > 1 and -1.0 in (ls, pb, pa):
                for i in range(1, paragraphs.Count + 1):
                    paragraphs.Item(i).SetLineSpacing(spacing_type, ls, pb, pa)
            else:
                rng.SetLineSpacing(spacing_type, ls, pb, pa)
        if a.first_line_indent_mm is not None:
            rng.FirstLineIndent = mm_to_doc(c.doc, a.first_line_indent_mm)
        if a.left_indent_mm is not None:
            rng.LeftIndent = mm_to_doc(c.doc, a.left_indent_mm)
        if a.right_indent_mm is not None:
            rng.RightIndent = mm_to_doc(c.doc, a.right_indent_mm)
    obs_type = int(rng.LineSpacingType)
    obs_line = float(rng.LineSpacing)
    obs_before = float(rng.ParaSpacingBefore)
    obs_after = float(rng.ParaSpacingAfter)
    obs_first = None if s.Text.IsArtisticText else doc_to_mm(c.doc, rng.FirstLineIndent)
    obs_left = None if s.Text.IsArtisticText else doc_to_mm(c.doc, rng.LeftIndent)
    obs_right = None if s.Text.IsArtisticText else doc_to_mm(c.doc, rng.RightIndent)
    if (
        (spacing_type is not None and obs_type != spacing_type)
        or (a.line_spacing is not None and not isclose(obs_line, a.line_spacing, abs_tol=0.05))
        or (a.para_before is not None and not isclose(obs_before, a.para_before, abs_tol=0.05))
        or (a.para_after is not None and not isclose(obs_after, a.para_after, abs_tol=0.05))
        or (a.first_line_indent_mm is not None and not isclose(obs_first, a.first_line_indent_mm, abs_tol=0.02))
        or (a.left_indent_mm is not None and not isclose(obs_left, a.left_indent_mm, abs_tol=0.02))
        or (a.right_indent_mm is not None and not isclose(obs_right, a.right_indent_mm, abs_tol=0.02))
    ):
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "Paragraph spacing or indents did not match Corel's readback.")
    return {
        **row(p, s),
        "paragraph_index": a.paragraph_index,
        "line_spacing_type": _LINE_SPACING_TYPE_NAMES.get(obs_type, obs_type),
        "line_spacing": obs_line,
        "para_before": obs_before,
        "para_after": obs_after,
        "first_line_indent_mm": obs_first,
        "left_indent_mm": obs_left,
        "right_indent_mm": obs_right,
        "overflow": False if s.Text.IsArtisticText else bool(s.Text.Overflow),
    }


def set_text_frame_alignment(c, a):
    """Set vertical alignment (top, center, bottom or full) on a plain paragraph text frame."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    frame = _plain_paragraph_frame(s)
    target = _VERTICAL_ALIGNMENTS[a.alignment]
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "set text frame alignment"):
        frame.VerticalAlignment = target
    actual = int(frame.VerticalAlignment)
    if actual != target:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "Text frame vertical alignment did not match Corel's readback.")
    return {
        **row(p, s),
        "vertical_alignment": _VERTICAL_ALIGNMENT_NAMES[actual],
        "overflow": bool(s.Text.Overflow),
    }


def set_opentype_features(c, a):
    """Set 4-character OpenType feature tags on a story or 0-based [start, end) range. Note: CorelDRAW v26.2 validates tags globally via App.GetSupportedOpenTypeFeatures() and does not verify per-font GSUB support."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    raw_supported = c.app.GetSupportedOpenTypeFeatures()
    supported = {str(tag) for tag in (raw_supported or ())}
    for tag in a.features:
        if tag not in supported:
            raise Fault("OPENTYPE", f"Unsupported OpenType feature tag: {tag}.")
    if a.start is not None:
        original = s.Text.Story.Text
        u16_start, u16_end, expected_text = _utf16_slice(original, a.start, a.end)
        rng = s.Text.Range(u16_start, u16_end)
        if rng is None or rng.Text != expected_text:
            raise Fault("RANGE", "Corel returned a different character range.")
    else:
        rng = s.Text.Story
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "set OpenType features"):
        for tag, state in a.features.items():
            rng.SetOpenTypeFeature(tag, int(state))
    observed = {tag: int(rng.GetOpenTypeFeature(tag)) for tag in a.features}
    if any(observed[tag] != int(state) for tag, state in a.features.items()):
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "OpenType feature state readback did not match the requested values.")
    return {
        **row(p, s),
        "start": a.start,
        "end": a.end,
        "font": rng.Font,
        "features": observed,
    }


def _read_effect(rng, paragraph_index):
    eff = int(rng.Effect)
    # CorelDRAW v26.2 can report Story.Effect == -1 (mixed) on 3+ paragraph stories
    # even when every paragraph shares the exact same uniform effect.
    if eff == -1 and paragraph_index is None:
        paragraphs = getattr(rng, "Paragraphs", None)
        if paragraphs is not None and paragraphs.Count > 0:
            vals = {int(paragraphs.Item(i).Effect) for i in range(1, paragraphs.Count + 1)}
            if len(vals) == 1:
                return next(iter(vals))
    return eff


def set_bullets(c, a):
    """Apply or remove paragraph bullet effects on a whole story or one 1-based paragraph frame."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    _plain_paragraph_frame(s)
    rng = _paragraph_target(s.Text, a.paragraph_index)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "set bullets"):
        if not a.enabled:
            rng.ApplyNoEffect()
        else:
            bullet_font = a.font if a.font is not None else (rng.Font or s.Text.Story.Font or "")
            rng.ApplyBulletEffect(
                a.symbol,
                bullet_font,
                float(a.size_pt),
                float(a.baseline_shift_pt),
                mm_to_doc(c.doc, a.horizontal_position_mm),
                bool(a.hanging_indent),
            )
            # CorelDRAW v26.2 ignores HangingIndent=False in ApplyBulletEffect; assign the property explicitly.
            rng.BulletHangingIndent = bool(a.hanging_indent)
    eff = _read_effect(rng, a.paragraph_index)
    expected_eff = 1 if a.enabled else 0
    if eff != expected_eff or (eff == 1 and bool(rng.BulletHangingIndent) != bool(a.hanging_indent)):
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "Bullet effect state did not match Corel's readback.")
    return {
        **row(p, s),
        "paragraph_index": a.paragraph_index,
        "enabled": eff == 1,
        "effect": _TEXT_EFFECT_NAMES.get(eff, eff),
        "symbol": rng.BulletSymbol if eff == 1 else None,
        "font": rng.BulletFont if eff == 1 else None,
        "size_pt": float(rng.BulletSize) if eff == 1 else None,
        "baseline_shift_pt": float(rng.BulletBaselineShift) if eff == 1 else None,
        "horizontal_position_mm": doc_to_mm(c.doc, rng.BulletHorizontalPosition) if eff == 1 else None,
        "hanging_indent": bool(rng.BulletHangingIndent) if eff == 1 else None,
        "overflow": bool(s.Text.Overflow),
    }


def set_drop_cap(c, a):
    """Apply or remove paragraph drop-cap effects on a whole story or one 1-based paragraph frame."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    _plain_paragraph_frame(s)
    rng = _paragraph_target(s.Text, a.paragraph_index)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "set drop cap"):
        if not a.enabled:
            rng.ApplyNoEffect()
        else:
            rng.ApplyDropCapEffect(
                int(a.lines_dropped),
                mm_to_doc(c.doc, a.distance_from_text_mm),
                bool(a.hanging_indent),
            )
    eff = _read_effect(rng, a.paragraph_index)
    expected_eff = 2 if a.enabled else 0
    if eff != expected_eff:
        _restore_dirty(c.doc, was_dirty)
        raise Fault("VERIFY", "Drop cap effect state did not match Corel's readback.")
    return {
        **row(p, s),
        "paragraph_index": a.paragraph_index,
        "enabled": eff == 2,
        "effect": _TEXT_EFFECT_NAMES.get(eff, eff),
        "lines_dropped": int(rng.DropCapLinesDropped) if eff == 2 else None,
        "distance_from_text_mm": doc_to_mm(c.doc, rng.DropCapDistanceFromText) if eff == 2 else None,
        "hanging_indent": bool(rng.DropCapHangingIndent) if eff == 2 else None,
        "overflow": bool(s.Text.Overflow),
    }


HANDLERS = {
    fn.__name__: fn
    for fn in (
        fit_text_to_path,
        convert_text_kind,
        format_text_range,
        set_paragraph_spacing,
        set_text_frame_alignment,
        set_opentype_features,
        set_bullets,
        set_drop_cap,
    )
}
