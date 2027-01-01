"""Offline schema, UTF-16, guard, mock-COM, and 4-transport parity tests for v0.9.0 text operations."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from pydantic import ValidationError

from corelx import text_ops
from corelx.__main__ import batch_input
from corelx.advanced import HANDLERS
from corelx.catalog import catalog
from corelx.draw import MM
from corelx.jobs import Jobs
from corelx.model import Fault, MODELS, READ, TEXT_MODELS, validate
from corelx.rest import application
from corelx.service import Service
from corelx.worker import LONG_OPERATIONS, Ticket

ROOT = Path(__file__).resolve().parents[1]
DOC = {"doc_id": "a" * 32, "revision": 0}
TEXT_OPS = {
    "fit_text_to_path",
    "convert_text_kind",
    "format_text_range",
    "set_paragraph_spacing",
    "set_text_frame_alignment",
    "set_opentype_features",
    "set_bullets",
    "set_drop_cap",
}


def valid_args(op):
    return {
        "fit_text_to_path": {
            **DOC, "shape_id": 1, "path_id": 2,
            "distance_from_path_mm": 2.5, "offset_mm": 5.0,
            "orientation": "rotate", "placement": "center",
            "vert_placement": "baseline", "place_on_other_side": False,
            "quadrant": "top",
        },
        "convert_text_kind": {**DOC, "shape_id": 1, "target": "paragraph"},
        "format_text_range": {
            **DOC, "shape_id": 1, "start": 0, "end": 4,
            "bold": True, "italic": False, "underline": "single_thin",
            "strikethru": "none", "font": "Arial", "size_pt": 14.0,
            "case": "all_caps", "position": "normal",
            "char_spacing": 10.0, "range_kerning": 5,
            "fill": {"r": 10, "g": 20, "b": 30},
        },
        "set_paragraph_spacing": {
            **DOC, "shape_id": 1, "paragraph_index": 1,
            "line_spacing_type": "pt", "line_spacing": 16.0,
            "para_before": 4.0, "para_after": 6.0,
            "first_line_indent_mm": 5.0, "left_indent_mm": 2.0, "right_indent_mm": 1.0,
        },
        "set_text_frame_alignment": {**DOC, "shape_id": 1, "alignment": "center"},
        "set_opentype_features": {
            **DOC, "shape_id": 1, "features": {"liga": 1, "smcp": 1}, "start": 0, "end": 4,
        },
        "set_bullets": {
            **DOC, "shape_id": 1, "enabled": True, "paragraph_index": 1,
            "symbol": "\u2022", "font": "Arial", "size_pt": 12.0,
            "baseline_shift_pt": 0.0, "horizontal_position_mm": 4.0, "hanging_indent": True,
        },
        "set_drop_cap": {
            **DOC, "shape_id": 1, "enabled": True, "paragraph_index": 1,
            "lines_dropped": 3, "distance_from_text_mm": 1.5, "hanging_indent": False,
        },
    }[op]


class _FakeCollection:
    def __init__(self, values):
        self._values = list(values)

    @property
    def Count(self):
        return len(self._values)

    def Item(self, index):
        return self._values[index - 1]

    def FindShape(self, _name="", _kind=0, sid=0, _recursive=False):
        for v in self._values:
            if getattr(v, "StaticID", None) == sid:
                return v
        return None


class _FakeColor:
    def __init__(self, r=0, g=0, b=0):
        self.Type = 5
        self.RGBRed = r
        self.RGBGreen = g
        self.RGBBlue = b


class _FakeFill:
    def __init__(self):
        self.Type = 1
        self.UniformColor = _FakeColor(0, 0, 0)

    def ApplyUniformFill(self, color):
        self.Type = 1
        self.UniformColor = color


class _FakeTextRange:
    def __init__(self, text, *, font="Arial", size=12.0, spacing_type=0, line_spacing=100.0):
        self.Text = text
        self.Font = font
        self.Size = size
        self.Bold = False
        self.Italic = False
        self.Underline = 0
        self.Strikethru = 0
        self.Case = 0
        self.Position = 0
        self.CharSpacing = 0.0
        self.RangeKerning = 0
        self.Fill = _FakeFill()
        self.LineSpacingType = spacing_type
        self.LineSpacing = line_spacing
        self.ParaSpacingBefore = 0.0
        self.ParaSpacingAfter = 0.0
        self.FirstLineIndent = 0.0
        self.LeftIndent = 0.0
        self.RightIndent = 0.0
        self.Effect = 0
        self.BulletSymbol = ""
        self.BulletFont = ""
        self.BulletSize = 0.0
        self.BulletBaselineShift = 0.0
        self.BulletHorizontalPosition = 0.0
        self.BulletHangingIndent = False
        self.DropCapLinesDropped = 0
        self.DropCapDistanceFromText = 0.0
        self.DropCapHangingIndent = False
        self._ot = {}
        self.Paragraphs = _FakeCollection([self])
        self.bullet_calls = []
        self.drop_cap_calls = []
        self.no_effect_calls = 0

    def SetLineSpacing(self, stype, line_spacing=-1.0, para_before=-1.0, para_after=-1.0):
        self.LineSpacingType = stype
        if line_spacing >= 0:
            self.LineSpacing = line_spacing
        if para_before >= 0:
            self.ParaSpacingBefore = para_before
        if para_after >= 0:
            self.ParaSpacingAfter = para_after

    def SetOpenTypeFeature(self, tag, state):
        self._ot[tag] = state

    def GetOpenTypeFeature(self, tag):
        return self._ot.get(tag, 0)

    def ApplyBulletEffect(self, symbol, font, size, baseline_shift, horiz_pos, hanging):
        self.bullet_calls.append((symbol, font, size, baseline_shift, horiz_pos, hanging))
        self.Effect = 1
        self.BulletSymbol = symbol
        self.BulletFont = font
        self.BulletSize = size
        self.BulletBaselineShift = baseline_shift
        self.BulletHorizontalPosition = horiz_pos
        self.BulletHangingIndent = hanging

    def ApplyDropCapEffect(self, lines, dist, hanging):
        self.drop_cap_calls.append((lines, dist, hanging))
        self.Effect = 2
        self.DropCapLinesDropped = lines
        self.DropCapDistanceFromText = dist
        self.DropCapHangingIndent = hanging

    def ApplyNoEffect(self):
        self.no_effect_calls += 1
        self.Effect = 0


def _make_text_shape(sid, content="Hello World", *, artistic=False, fitted=False,
                     inside_container=False, overflow=False, frames_count=1,
                     spacing_type=0, locked=False):
    layer = SimpleNamespace(
        Name="Layer 1", Master=False, IsSpecialLayer=False,
        Visible=True, Editable=True, Printable=True,
    )
    story = _FakeTextRange(content, spacing_type=spacing_type)
    # Build UTF-16 sliceable ranges that persist mutations per (u16_start, u16_end).
    spans = {}

    def _u16_slice_str(s, u_start, u_end):
        raw = s.encode("utf-16-le")
        return raw[u_start * 2:u_end * 2].decode("utf-16-le")

    def text_range(u_start, u_end):
        key = (u_start, u_end)
        if key not in spans:
            spans[key] = _FakeTextRange(_u16_slice_str(story.Text, u_start, u_end))
        return spans[key]

    frame = SimpleNamespace(
        VerticalAlignment=0,
        IsFittedToPath=fitted,
        IsInsideContainer=inside_container,
        Path=None,
    )
    effects_obj = SimpleNamespace(Count=0, TextOnPathEffect=None)

    text_obj = SimpleNamespace(
        IsArtisticText=artistic,
        Type=(2 if fitted else 0) if artistic else (3 if fitted else 1),
        Overflow=overflow,
        Story=story,
        Frame=frame,
        Frames=SimpleNamespace(Count=frames_count),
        Range=text_range,
    )

    shape_obj = SimpleNamespace(
        _oleobj_=f"shape-{sid}",
        StaticID=sid,
        Type=6,
        Name="",
        LeftX=10.0,
        TopY=90.0,
        SizeWidth=40.0,
        SizeHeight=15.0,
        Locked=locked,
        PowerClip=None,
        Effects=effects_obj,
        Layer=layer,
        Text=text_obj,
    )

    def fit_to_path(path):
        tp = SimpleNamespace(
            Text=shape_obj,
            Path=path,
            DistanceFromPath=0.0,
            Offset=0.0,
            Orientation=0,
            Placement=0,
            VertPlacement=1,
            PlaceOnOtherSide=False,
            Quadrant=2,
        )
        eff = SimpleNamespace(Type=3, TextOnPath=tp, Clear=Mock())
        effects_obj.Count = 1
        effects_obj.TextOnPathEffect = eff
        frame.IsFittedToPath = True
        frame.Path = path
        text_obj.Type = 2 if text_obj.IsArtisticText else 3
        return eff

    def convert_to_artistic():
        text_obj.IsArtisticText = True
        text_obj.Type = 0

    def convert_to_paragraph():
        text_obj.IsArtisticText = False
        text_obj.Type = 1

    text_obj.FitToPath = fit_to_path
    text_obj.ConvertToArtistic = convert_to_artistic
    text_obj.ConvertToParagraph = convert_to_paragraph
    return shape_obj, spans


def _make_path_shape(sid, kind=3, *, locked=False):
    layer = SimpleNamespace(
        Name="Layer 1", Master=False, IsSpecialLayer=False,
        Visible=True, Editable=True, Printable=True,
    )
    return SimpleNamespace(
        _oleobj_=f"shape-{sid}",
        StaticID=sid,
        Type=kind,
        Name="",
        LeftX=10.0,
        TopY=70.0,
        SizeWidth=60.0,
        SizeHeight=20.0,
        Locked=locked,
        PowerClip=None,
        Effects=SimpleNamespace(Count=0),
        Layer=layer,
    )


def _make_ctx(shapes, *, supported_ot=("liga", "dlig", "smcp", "onum", "tnum", "frac")):
    page = SimpleNamespace(
        Index=1,
        LeftX=0.0,
        TopY=100.0,
        RightX=120.0,
        BottomY=0.0,
        SizeWidth=120.0,
        SizeHeight=100.0,
        Shapes=_FakeCollection(shapes),
    )
    app = SimpleNamespace(
        CreateRGBColor=lambda r, g, b: _FakeColor(r, g, b),
        GetSupportedOpenTypeFeatures=lambda: tuple(supported_ot),
    )
    doc = SimpleNamespace(
        Unit=MM,
        Dirty=False,
        ActivePage=page,
        Application=app,
        BeginCommandGroup=Mock(),
        EndCommandGroup=Mock(),
    )
    return SimpleNamespace(app=app, doc=doc)


class TextSchemaValidationTests(unittest.TestCase):
    def test_registration_and_long_operations(self):
        self.assertEqual(set(TEXT_MODELS), TEXT_OPS)
        self.assertTrue(TEXT_OPS <= set(MODELS))
        self.assertTrue(TEXT_OPS <= set(HANDLERS))
        self.assertTrue(TEXT_OPS <= LONG_OPERATIONS)
        self.assertTrue(TEXT_OPS.isdisjoint(READ))
        for op, model in TEXT_MODELS.items():
            schema = model.model_json_schema()
            self.assertFalse(schema.get("additionalProperties", True), op)
            self.assertIsNotNone(model.model_validate(valid_args(op)), op)

    def test_rejects_extra_nan_inf_and_invalid_constraints(self):
        for op in TEXT_OPS:
            with self.assertRaises(ValidationError, msg=op):
                TEXT_MODELS[op].model_validate({**valid_args(op), "unknown_field": 1})

        # NaN / Inf rejection
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValidationError):
                TEXT_MODELS["fit_text_to_path"].model_validate({**DOC, "shape_id": 1, "path_id": 2, "offset_mm": bad})
            with self.assertRaises(ValidationError):
                TEXT_MODELS["format_text_range"].model_validate({**DOC, "shape_id": 1, "start": 0, "end": 2, "size_pt": bad})
            with self.assertRaises(ValidationError):
                TEXT_MODELS["set_paragraph_spacing"].model_validate({**DOC, "shape_id": 1, "line_spacing": bad})
            with self.assertRaises(ValidationError):
                TEXT_MODELS["set_drop_cap"].model_validate({**DOC, "shape_id": 1, "distance_from_text_mm": bad})

        # fit_text_to_path: same shape_id and path_id
        with self.assertRaises(ValidationError):
            TEXT_MODELS["fit_text_to_path"].model_validate({**DOC, "shape_id": 5, "path_id": 5})

        # format_text_range: empty style, start >= end, size_pt <= 0
        with self.assertRaises(ValidationError):
            TEXT_MODELS["format_text_range"].model_validate({**DOC, "shape_id": 1, "start": 0, "end": 3})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["format_text_range"].model_validate({**DOC, "shape_id": 1, "start": 3, "end": 3, "bold": True})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["format_text_range"].model_validate({**DOC, "shape_id": 1, "start": 0, "end": 3, "size_pt": 0.0})

        # set_paragraph_spacing: empty edits, line_spacing <= 0
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_paragraph_spacing"].model_validate({**DOC, "shape_id": 1})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_paragraph_spacing"].model_validate({**DOC, "shape_id": 1, "line_spacing": 0.0})

        # set_opentype_features: empty features, bad tag length, half range, negative state
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_opentype_features"].model_validate({**DOC, "shape_id": 1, "features": {}})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_opentype_features"].model_validate({**DOC, "shape_id": 1, "features": {"lig": 1}})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_opentype_features"].model_validate({**DOC, "shape_id": 1, "features": {"liga": -1}})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_opentype_features"].model_validate({**DOC, "shape_id": 1, "features": {"liga": 1}, "start": 0})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_opentype_features"].model_validate({**DOC, "shape_id": 1, "features": {"liga": 1}, "start": 4, "end": 2})

        # set_drop_cap: lines_dropped < 1, negative distance
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_drop_cap"].model_validate({**DOC, "shape_id": 1, "lines_dropped": 0})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_drop_cap"].model_validate({**DOC, "shape_id": 1, "distance_from_text_mm": -1.0})

        # set_bullets: negative size_pt or horizontal_position_mm
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_bullets"].model_validate({**DOC, "shape_id": 1, "size_pt": -1.0})
        with self.assertRaises(ValidationError):
            TEXT_MODELS["set_bullets"].model_validate({**DOC, "shape_id": 1, "horizontal_position_mm": -0.5})


class Utf16SliceTests(unittest.TestCase):
    def test_ascii_cyrillic_and_surrogate_pairs(self):
        self.assertEqual(text_ops._utf16_slice("Hello", 1, 4), (1, 4, "ell"))
        # Cyrillic: 1 UTF-16 code unit per BMP char
        self.assertEqual(text_ops._utf16_slice("Привет, мир!", 0, 6), (0, 6, "Привет"))
        self.assertEqual(text_ops._utf16_slice("Привет, мир!", 8, 11), (8, 11, "мир"))
        # Surrogate pairs: each emoji takes 2 UTF-16 code units
        story = "A\U0001F525B\U0001F680C"
        self.assertEqual(text_ops._utf16_slice(story, 0, 2), (0, 3, "A\U0001F525"))
        self.assertEqual(text_ops._utf16_slice(story, 2, 4), (3, 6, "B\U0001F680"))
        self.assertEqual(text_ops._utf16_slice(story, 4, 5), (6, 7, "C"))
        with self.assertRaises(Fault) as ctx:
            text_ops._utf16_slice(story, 0, 6)
        self.assertEqual(ctx.exception.code, "RANGE")


class TextMockComTests(unittest.TestCase):
    def test_fit_text_to_path_success_and_guards(self):
        txt, _ = _make_text_shape(1, "Curved", artistic=True)
        curve = _make_path_shape(2, kind=3)
        ctx = _make_ctx([txt, curve])
        args = TEXT_MODELS["fit_text_to_path"].model_validate(valid_args("fit_text_to_path"))
        res = text_ops.fit_text_to_path(ctx, args)
        self.assertEqual(res["path_id"], 2)
        self.assertTrue(res["fitted_to_path"])
        self.assertEqual(res["text_type"], "artistic_fitted")
        self.assertEqual(res["distance_from_path_mm"], 2.5)
        self.assertEqual(res["offset_mm"], 5.0)
        self.assertEqual(res["orientation"], "rotate")
        self.assertEqual(res["placement"], "center")
        self.assertEqual(res["vert_placement"], "baseline")
        self.assertEqual(res["quadrant"], "top")
        ctx.doc.BeginCommandGroup.assert_called_once()
        ctx.doc.EndCommandGroup.assert_called_once()

        # Already fitted -> rejected
        with self.assertRaises(Fault) as err:
            text_ops.fit_text_to_path(ctx, args)
        self.assertEqual(err.exception.code, "FRAME")

        # Linked multi-frame paragraph -> rejected
        linked, _ = _make_text_shape(3, "Linked", artistic=False, frames_count=2)
        ctx2 = _make_ctx([linked, curve])
        args2 = TEXT_MODELS["fit_text_to_path"].model_validate({**DOC, "shape_id": 3, "path_id": 2})
        with self.assertRaises(Fault) as err:
            text_ops.fit_text_to_path(ctx2, args2)
        self.assertEqual(err.exception.code, "FRAME")

    def test_convert_text_kind_and_guards(self):
        txt, _ = _make_text_shape(1, "Привет", artistic=True)
        ctx = _make_ctx([txt])
        res = text_ops.convert_text_kind(ctx, TEXT_MODELS["convert_text_kind"].model_validate({
            **DOC, "shape_id": 1, "target": "paragraph",
        }))
        self.assertEqual((res["text_type"], res["is_artistic"], res["text"], res["changed"]),
                         ("paragraph", False, "Привет", True))

        # No-op when already paragraph
        res_same = text_ops.convert_text_kind(ctx, TEXT_MODELS["convert_text_kind"].model_validate({
            **DOC, "shape_id": 1, "target": "paragraph",
        }))
        self.assertFalse(res_same["changed"])

        # Back to artistic
        res_art = text_ops.convert_text_kind(ctx, TEXT_MODELS["convert_text_kind"].model_validate({
            **DOC, "shape_id": 1, "target": "artistic",
        }))
        self.assertEqual((res_art["text_type"], res_art["is_artistic"], res_art["changed"]),
                         ("artistic", True, True))

        # Overflowing paragraph -> artistic rejected
        ov, _ = _make_text_shape(2, "Overflowing", artistic=False, overflow=True)
        ctx_ov = _make_ctx([ov])
        with self.assertRaises(Fault) as err:
            text_ops.convert_text_kind(ctx_ov, TEXT_MODELS["convert_text_kind"].model_validate({
                **DOC, "shape_id": 2, "target": "artistic",
            }))
        self.assertEqual(err.exception.code, "FRAME")

    def test_format_text_range_with_cyrillic_and_emoji(self):
        story = "Привет \U0001F525 мир"
        txt, spans = _make_text_shape(1, story, artistic=False)
        ctx = _make_ctx([txt])
        # Target "мир" -> Python indices [9, 12), UTF-16 indices [10, 13) because 🔥 is 2 units
        args = TEXT_MODELS["format_text_range"].model_validate({
            **DOC, "shape_id": 1, "start": 9, "end": 12,
            "bold": True, "underline": "double_thin", "strikethru": "single_thick",
            "font": "Arial", "size_pt": 18.0, "case": "small_caps",
            "position": "superscript", "char_spacing": 5.0, "range_kerning": 10,
            "fill": {"r": 200, "g": 10, "b": 20},
        })
        res = text_ops.format_text_range(ctx, args)
        self.assertIn((10, 13), spans)
        self.assertEqual(res["text"], "мир")
        self.assertEqual((res["bold"], res["underline"], res["strikethru"]), (True, "double_thin", "single_thick"))
        self.assertEqual((res["case"], res["position"], res["fill"]), ("small_caps", "superscript", {"r": 200, "g": 10, "b": 20}))

    def test_set_paragraph_spacing_and_mixed_guard(self):
        para, _ = _make_text_shape(1, "Line 1\rLine 2", artistic=False, spacing_type=0)
        ctx = _make_ctx([para])
        args = TEXT_MODELS["set_paragraph_spacing"].model_validate(valid_args("set_paragraph_spacing"))
        res = text_ops.set_paragraph_spacing(ctx, args)
        self.assertEqual(res["line_spacing_type"], "pt")
        self.assertEqual((res["line_spacing"], res["para_before"], res["para_after"]), (16.0, 4.0, 6.0))
        self.assertEqual((res["first_line_indent_mm"], res["left_indent_mm"], res["right_indent_mm"]), (5.0, 2.0, 1.0))

        # Mixed LineSpacingType without explicit line_spacing_type -> fail-closed
        mixed, _ = _make_text_shape(2, "Mixed", artistic=False, spacing_type=3)
        ctx_m = _make_ctx([mixed])
        with self.assertRaises(Fault) as err:
            text_ops.set_paragraph_spacing(ctx_m, TEXT_MODELS["set_paragraph_spacing"].model_validate({
                **DOC, "shape_id": 2, "line_spacing": 120.0,
            }))
        self.assertEqual(err.exception.code, "MIXED_SPACING")

        # Indents on Artistic text -> rejected
        art, _ = _make_text_shape(3, "Art", artistic=True)
        ctx_a = _make_ctx([art])
        with self.assertRaises(Fault) as err:
            text_ops.set_paragraph_spacing(ctx_a, TEXT_MODELS["set_paragraph_spacing"].model_validate({
                **DOC, "shape_id": 3, "left_indent_mm": 5.0,
            }))
        self.assertEqual(err.exception.code, "SHAPE_TYPE")

    def test_set_text_frame_alignment_and_artistic_rejection(self):
        para, _ = _make_text_shape(1, "Body", artistic=False)
        ctx = _make_ctx([para])
        for name in ("top", "center", "bottom", "full"):
            res = text_ops.set_text_frame_alignment(ctx, TEXT_MODELS["set_text_frame_alignment"].model_validate({
                **DOC, "shape_id": 1, "alignment": name,
            }))
            self.assertEqual(res["vertical_alignment"], name)

        art, _ = _make_text_shape(2, "Art", artistic=True)
        with self.assertRaises(Fault) as err:
            text_ops.set_text_frame_alignment(_make_ctx([art]), TEXT_MODELS["set_text_frame_alignment"].model_validate({
                **DOC, "shape_id": 2, "alignment": "center",
            }))
        self.assertEqual(err.exception.code, "SHAPE_TYPE")

    def test_set_opentype_features_and_unknown_tag_rejection(self):
        txt, _ = _make_text_shape(1, "fi fl 1/2", artistic=True)
        ctx = _make_ctx([txt], supported_ot=("liga", "smcp", "frac"))
        args = TEXT_MODELS["set_opentype_features"].model_validate({
            **DOC, "shape_id": 1, "features": {"liga": 1, "frac": 1}, "start": 0, "end": 5,
        })
        res = text_ops.set_opentype_features(ctx, args)
        self.assertEqual(res["features"], {"liga": 1, "frac": 1})

        # Unknown tag rejected fail-closed
        with self.assertRaises(Fault) as err:
            text_ops.set_opentype_features(ctx, TEXT_MODELS["set_opentype_features"].model_validate({
                **DOC, "shape_id": 1, "features": {"zzzz": 1},
            }))
        self.assertEqual(err.exception.code, "OPENTYPE")

    def test_set_bullets_and_drop_cap_apply_remove_and_guards(self):
        para, _ = _make_text_shape(1, "Item one", artistic=False)
        ctx = _make_ctx([para])
        res_b = text_ops.set_bullets(ctx, TEXT_MODELS["set_bullets"].model_validate(valid_args("set_bullets")))
        self.assertTrue(res_b["enabled"])
        self.assertEqual(res_b["effect"], "bullet")
        self.assertEqual(len(para.Text.Story.bullet_calls), 1)
        self.assertEqual(len(para.Text.Story.bullet_calls[0]), 6)

        res_b_off = text_ops.set_bullets(ctx, TEXT_MODELS["set_bullets"].model_validate({
            **DOC, "shape_id": 1, "enabled": False,
        }))
        self.assertFalse(res_b_off["enabled"])
        self.assertEqual(res_b_off["effect"], "none")

        res_dc = text_ops.set_drop_cap(ctx, TEXT_MODELS["set_drop_cap"].model_validate(valid_args("set_drop_cap")))
        self.assertTrue(res_dc["enabled"])
        self.assertEqual((res_dc["effect"], res_dc["lines_dropped"], res_dc["distance_from_text_mm"]),
                         ("drop_cap", 3, 1.5))

        res_dc_off = text_ops.set_drop_cap(ctx, TEXT_MODELS["set_drop_cap"].model_validate({
            **DOC, "shape_id": 1, "enabled": False,
        }))
        self.assertFalse(res_dc_off["enabled"])
        self.assertEqual(res_dc_off["effect"], "none")

        # Artistic text rejected for both bullets and drop cap
        art, _ = _make_text_shape(2, "Art", artistic=True)
        for op in ("set_bullets", "set_drop_cap"):
            with self.assertRaises(Fault) as err:
                HANDLERS[op](_make_ctx([art]), TEXT_MODELS[op].model_validate({**DOC, "shape_id": 2}))
            self.assertEqual(err.exception.code, "SHAPE_TYPE")


class ServiceGuardV09Tests(unittest.TestCase):
    def test_read_only_not_owned_stale_and_unknown_font(self):
        for op in TEXT_OPS:
            with self.assertRaises(Fault) as err:
                validate(op, valid_args(op), write=False)
            self.assertEqual(err.exception.code, "READ_ONLY")

        with tempfile.TemporaryDirectory() as root:
            svc = Service(factory=Mock(), root=root, write=True)
            for op in TEXT_OPS:
                with self.assertRaises(Fault) as err:
                    svc.execute(op, valid_args(op))
                self.assertEqual(err.exception.code, "NOT_OWNED")

            # Register a dummy document to test STALE and FONT guards
            doc = SimpleNamespace(Name="Doc1", FullFileName="")
            draw = Mock()
            draw.baseline.return_value = ("state",)
            draw.app.FontList = _FakeCollection(["Arial", "Calibri"])
            svc.adapter = draw
            reg = svc.register(doc, Path(root))
            doc_id = reg["doc_id"]

            # STALE revision
            with self.assertRaises(Fault) as err:
                svc.execute("convert_text_kind", {"doc_id": doc_id, "revision": 99, "shape_id": 1, "target": "paragraph"})
            self.assertEqual(err.exception.code, "STALE")

            # Unknown font rejected by Service.execute before COM handler runs
            for op, extra in (
                ("format_text_range", {"start": 0, "end": 2, "font": "NoSuchFont999"}),
                ("set_bullets", {"enabled": True, "font": "NoSuchFont999"}),
            ):
                with self.assertRaises(Fault) as err:
                    svc.execute(op, {"doc_id": doc_id, "revision": 0, "shape_id": 1, **extra})
                self.assertEqual(err.exception.code, "FONT")


class FourTransportParityV09Tests(unittest.IsolatedAsyncioTestCase):
    async def test_all_114_operations_match_across_mcp_http_json_cli_and_axi(self):
        core_rows = {op["name"]: op for op in catalog()}
        self.assertEqual(len(core_rows), 141)
        self.assertEqual(len(MODELS), 141)
        self.assertEqual(len(READ), 21)
        self.assertEqual(len(MODELS) - len(READ), 120)
        self.assertTrue(TEXT_OPS <= set(core_rows))

        # 1. HTTP REST transport (/v1/operations)
        jobs = Jobs(Mock(), write=False)
        jobs.worker.submit.side_effect = lambda *_: Ticket()
        secret = "parity-test-secret-" * 2
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1",
            transport=httpx.ASGITransport(app=application(jobs, secret), client=("127.0.0.1", 10)),
            headers={"Authorization": "Bearer " + secret},
        ) as client:
            resp = await client.get("/v1/operations")
            self.assertEqual(resp.status_code, 200)
            http_rows = {op["name"]: op for op in resp.json()["operations"]}
        self.assertEqual(set(http_rows), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(http_rows[name]["inputSchema"], row["inputSchema"], name)
            self.assertEqual(http_rows[name]["read_only"], row["read_only"], name)

        # 2. MCP transport
        from mcp import types
        mcp_tools = {
            t["name"]: types.Tool(
                name=t["name"],
                description=t["description"],
                inputSchema=t["inputSchema"],
                annotations=types.ToolAnnotations(readOnlyHint=t["read_only"], openWorldHint=False),
            )
            for t in catalog()
        }
        self.assertEqual(set(mcp_tools), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(mcp_tools[name].inputSchema, row["inputSchema"], name)
            self.assertEqual(mcp_tools[name].annotations.readOnlyHint, row["read_only"], name)

        # 3. JSON CLI transport (batch_input including @last shape_id chaining)
        plan = [
            {"operation": "create_document", "args": {"width_mm": 120, "height_mm": 100}},
            {"operation": "create_text", "args": {"doc_id": "@last", "x_mm": 10.0, "y_mm": 15.0, "text": "Hello World"}},
            {"operation": "convert_text_kind", "args": {"doc_id": "@last", "shape_id": "@last", "target": "paragraph"}},
            {"operation": "format_text_range", "args": {"doc_id": "@last", "shape_id": "@last", "start": 0, "end": 5, "bold": True}},
            {"operation": "set_paragraph_spacing", "args": {"doc_id": "@last", "shape_id": "@last", "line_spacing_type": "pt", "line_spacing": 14.0}},
            {"operation": "set_text_frame_alignment", "args": {"doc_id": "@last", "shape_id": "@last", "alignment": "center"}},
            {"operation": "set_opentype_features", "args": {"doc_id": "@last", "shape_id": "@last", "features": {"liga": 1}}},
            {"operation": "set_bullets", "args": {"doc_id": "@last", "shape_id": "@last", "enabled": True}},
            {"operation": "set_drop_cap", "args": {"doc_id": "@last", "shape_id": "@last", "enabled": True}},
            {"operation": "fit_text_to_path", "args": {"doc_id": "@last", "shape_id": "@last", "path_id": 2}},
        ]
        self.assertEqual(len(batch_input(plan, True)), len(plan))

        # 4. AXI CLI transport (paginated operations + schema for all 8 new text ops)
        axi_items = []
        total = None
        for offset in (0, 100):
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "operations", "--offset", str(offset), "--limit", "100", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            page_data = json.loads(proc.stdout)
            total = page_data["total"]
            axi_items.extend(page_data["items"])
        self.assertEqual(total, 141)
        axi_names = {item["name"]: item["access"] for item in axi_items}
        self.assertEqual(set(axi_names), set(core_rows))
        for name, row in core_rows.items():
            self.assertEqual(axi_names[name], "read" if row["read_only"] else "write", name)
        for op in sorted(TEXT_OPS):
            sproc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "schema", op, "--full", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(sproc.returncode, 0, sproc.stderr)
            sdata = json.loads(sproc.stdout)
            self.assertEqual(sdata["schema"], core_rows[op]["inputSchema"], op)


class V26LiveQuirksRegressionTests(unittest.TestCase):
    def test_fit_text_to_path_open_curve_quadrant_unavailable(self):
        txt, _ = _make_text_shape(1, "Дуга", artistic=True)
        open_curve = _make_path_shape(2, kind=3)
        open_curve.Curve = SimpleNamespace(Closed=False)

        class _OpenPathTextOnPath:
            def __init__(self, shape_obj, path_obj):
                self.Text = shape_obj
                self.Path = path_obj
                self.DistanceFromPath = 0.0
                self.Offset = 0.0
                self.Orientation = 0
                self.Placement = 0
                self.VertPlacement = 1
                self.PlaceOnOtherSide = False

            @property
            def Quadrant(self):
                raise RuntimeError("Quadrant parameter is not available for text fitted to an open path")

        def open_fit(path):
            tp = _OpenPathTextOnPath(txt, path)
            eff = SimpleNamespace(Type=3, TextOnPath=tp, Clear=Mock())
            txt.Effects.Count = 1
            txt.Effects.TextOnPathEffect = eff
            txt.Text.Frame.IsFittedToPath = True
            txt.Text.Type = 2
            return eff

        txt.Text.FitToPath = open_fit
        ctx = _make_ctx([txt, open_curve])

        # Explicitly requesting quadrant on an open curve fails pre-flight before COM mutation
        with self.assertRaises(Fault) as err:
            text_ops.fit_text_to_path(ctx, TEXT_MODELS["fit_text_to_path"].model_validate({
                **DOC, "shape_id": 1, "path_id": 2, "quadrant": "top",
            }))
        self.assertEqual(err.exception.code, "FRAME")

        # Omitting quadrant succeeds and reads quadrant as None instead of raising COM error
        res = text_ops.fit_text_to_path(ctx, TEXT_MODELS["fit_text_to_path"].model_validate({
            **DOC, "shape_id": 1, "path_id": 2, "distance_from_path_mm": 2.0, "placement": "center",
        }))
        self.assertIsNone(res["quadrant"])
        self.assertEqual(res["placement"], "center")

    def test_convert_text_kind_normalizes_cr_and_vertical_tab(self):
        txt, _ = _make_text_shape(1, "Строка 1   пробелы\rСтрока 2", artistic=True)

        def v26_to_para():
            txt.Text.IsArtisticText = False
            txt.Text.Type = 1
            txt.Text.Story.Text = txt.Text.Story.Text.replace("\r", "\x0b")

        def v26_to_art():
            txt.Text.IsArtisticText = True
            txt.Text.Type = 0
            txt.Text.Story.Text = txt.Text.Story.Text.replace("\x0b", "\r")

        txt.Text.ConvertToParagraph = v26_to_para
        txt.Text.ConvertToArtistic = v26_to_art
        ctx = _make_ctx([txt])

        r_para = text_ops.convert_text_kind(ctx, TEXT_MODELS["convert_text_kind"].model_validate({
            **DOC, "shape_id": 1, "target": "paragraph",
        }))
        self.assertEqual(r_para["text"], "Строка 1   пробелы\x0bСтрока 2")

        r_art = text_ops.convert_text_kind(ctx, TEXT_MODELS["convert_text_kind"].model_validate({
            **DOC, "shape_id": 1, "target": "artistic",
        }))
        self.assertEqual(r_art["text"], "Строка 1   пробелы\rСтрока 2")

        # Actual text corruption must still fail verification
        def corrupt_to_para():
            txt.Text.IsArtisticText = False
            txt.Text.Type = 1
            txt.Text.Story.Text = "Строка 1"

        txt.Text.ConvertToParagraph = corrupt_to_para
        with self.assertRaises(Fault) as err:
            text_ops.convert_text_kind(ctx, TEXT_MODELS["convert_text_kind"].model_validate({
                **DOC, "shape_id": 1, "target": "paragraph",
            }))
        self.assertEqual(err.exception.code, "VERIFY")

    def test_format_text_range_multiparagraph_fill_readback(self):
        story = "Абзац 1\rАбзац 2"
        txt, spans = _make_text_shape(1, story, artistic=False)
        # Simulate CorelDRAW v26.2: multi-paragraph TextRange returns Fill.Type == 0 even after ApplyUniformFill,
        # while each single-paragraph sub-range reports Fill.Type == 1 with the applied uniform color.
        orig_range = txt.Text.Range

        def v26_range(u_start, u_end):
            rng = orig_range(u_start, u_end)
            if "\r" in rng.Text:
                def apply_multi(color):
                    rng.Fill.Type = 0
                    orig_range(0, 7).Fill.ApplyUniformFill(color)
                    orig_range(8, 15).Fill.ApplyUniformFill(color)
                rng.Fill.ApplyUniformFill = apply_multi
            return rng

        txt.Text.Range = v26_range
        ctx = _make_ctx([txt])
        res = text_ops.format_text_range(ctx, TEXT_MODELS["format_text_range"].model_validate({
            **DOC, "shape_id": 1, "start": 0, "end": len(story), "fill": {"r": 12, "g": 34, "b": 56},
        }))
        self.assertEqual(res["fill"], {"r": 12, "g": 34, "b": 56})

    def test_set_paragraph_spacing_sentinel_applies_per_paragraph(self):
        para, _ = _make_text_shape(1, "P1\rP2", artistic=False, spacing_type=0)
        p1 = _FakeTextRange("P1", spacing_type=0, line_spacing=100.0)
        p2 = _FakeTextRange("P2", spacing_type=0, line_spacing=100.0)
        para.Text.Story.Paragraphs = _FakeCollection([p1, p2])
        # Wrap Story.SetLineSpacing to mirror v26.2 bug if called directly with -1.0
        story_calls = []

        def buggy_story_set(st, ls, pb, pa):
            story_calls.append((st, ls, pb, pa))
            para.Text.Story.LineSpacingType = st
            para.Text.Story.LineSpacing = 1.1754943508222875e-38

        def sync_para_set(target):
            orig = target.SetLineSpacing

            def _wrapped(st, ls, pb, pa):
                orig(st, ls, pb, pa)
                para.Text.Story.LineSpacingType = st
                if ls >= 0:
                    para.Text.Story.LineSpacing = ls
                if pb >= 0:
                    para.Text.Story.ParaSpacingBefore = pb
                if pa >= 0:
                    para.Text.Story.ParaSpacingAfter = pa
            return _wrapped

        para.Text.Story.SetLineSpacing = buggy_story_set
        p1.SetLineSpacing = sync_para_set(p1)
        p2.SetLineSpacing = sync_para_set(p2)

        ctx = _make_ctx([para])
        res = text_ops.set_paragraph_spacing(ctx, TEXT_MODELS["set_paragraph_spacing"].model_validate({
            **DOC, "shape_id": 1, "line_spacing_type": "pt", "line_spacing": 16.0, "para_after": 6.0,
        }))
        self.assertEqual(story_calls, [])
        self.assertEqual(res["line_spacing"], 16.0)
        self.assertEqual(res["para_after"], 6.0)
        self.assertEqual((p1.LineSpacing, p2.LineSpacing), (16.0, 16.0))
        self.assertEqual((p1.ParaSpacingAfter, p2.ParaSpacingAfter), (6.0, 6.0))

    def test_set_bullets_hanging_indent_false_and_mixed_story_effect(self):
        para, _ = _make_text_shape(1, "A\rB\rC", artistic=False)
        p1, p2, p3 = _FakeTextRange("A"), _FakeTextRange("B"), _FakeTextRange("C")
        story = para.Text.Story
        story.Paragraphs = _FakeCollection([p1, p2, p3])

        def v26_apply_bullet(sym, font, size, shift, hpos, _hanging_ignored):
            # Mirror CorelDRAW v26.2: ignores HangingIndent=False and sets Story.Effect == -1 on 3+ paragraphs
            story.Effect = -1
            for p in (p1, p2, p3):
                p.Effect = 1
            story.BulletSymbol = sym
            story.BulletFont = "Bookshelf Symbol 7"
            story.BulletSize = size
            story.BulletBaselineShift = shift
            story.BulletHorizontalPosition = hpos
            story.BulletHangingIndent = True

        def v26_no_effect():
            story.Effect = -1
            for p in (p1, p2, p3):
                p.Effect = 0

        story.ApplyBulletEffect = v26_apply_bullet
        story.ApplyNoEffect = v26_no_effect
        ctx = _make_ctx([para])

        res_on = text_ops.set_bullets(ctx, TEXT_MODELS["set_bullets"].model_validate({
            **DOC, "shape_id": 1, "enabled": True, "hanging_indent": False,
        }))
        self.assertTrue(res_on["enabled"])
        self.assertEqual(res_on["effect"], "bullet")
        self.assertFalse(res_on["hanging_indent"])
        self.assertFalse(story.BulletHangingIndent)

        res_off = text_ops.set_bullets(ctx, TEXT_MODELS["set_bullets"].model_validate({
            **DOC, "shape_id": 1, "enabled": False,
        }))
        self.assertFalse(res_off["enabled"])
        self.assertEqual(res_off["effect"], "none")

    def test_service_installed_fonts_merges_windows_symbol_fonts(self):
        from corelx import service as service_mod
        from corelx.draw import Draw

        class _FakeDraw(Draw):
            def __init__(self):
                self.app = SimpleNamespace(FontList=_FakeCollection(["Arial", "Calibri"]))

        with tempfile.TemporaryDirectory() as root:
            svc = Service(factory=Mock(), root=root, write=False)
            svc.adapter = _FakeDraw()
            with patch.object(service_mod, "_windows_symbol_fonts", return_value=["Bookshelf Symbol 7", "Wingdings", "Arial"]):
                fonts = svc.installed_fonts()
            self.assertEqual(fonts, ["Arial", "Calibri", "Bookshelf Symbol 7", "Wingdings"])


if __name__ == "__main__":
    unittest.main()
