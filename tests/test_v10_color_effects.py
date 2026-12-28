"""Offline tests for v1.0.0 color, bitmap, and live-effect operations (122 ops)."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import httpx

from corelx.__main__ import batch_input
from corelx.bitmap_ops import convert_bitmap_mode, resample_bitmap, trace_bitmap_copy
from corelx.catalog import catalog
from corelx.color_ops import adjust_color_tone, set_fountain_transparency, set_spot_color
from corelx.draw import MM
from corelx.effects import create_contour_effect, set_lens_effect
from corelx.jobs import Jobs
from corelx.model import COLOR_EFFECT_MODELS, Fault, MODELS, PAGE_SHAPES, READ, validate
from corelx.rest import application
from corelx.service import Service
from corelx.worker import LONG_OPERATIONS, Ticket

ROOT = Path(__file__).resolve().parents[1]
DOC_ID = "a" * 32
V10_OPS = {
    "set_spot_color",
    "set_fountain_transparency",
    "adjust_color_tone",
    "resample_bitmap",
    "convert_bitmap_mode",
    "trace_bitmap_copy",
    "create_contour_effect",
    "set_lens_effect",
}


class _FakeCollection:
    def __init__(self, seq):
        self._seq = list(seq)

    @property
    def Count(self):
        return len(self._seq)

    def Item(self, idx):
        return self._seq[idx - 1]

    def __iter__(self):
        return iter(self._seq)


class _FakeShapes(_FakeCollection):
    def FindShape(self, _name="", _kind=0, sid=0, _rec=False):
        for s in self._seq:
            if s.StaticID == sid:
                return s
        return None


def _make_color(ctype=5, *, is_spot=False, spot_name="", spot_id=0, tint=100, palette_id=0, palette_index=0, name=""):
    return SimpleNamespace(
        Type=ctype,
        IsSpot=is_spot,
        SpotColorName=spot_name,
        SpotColorID=spot_id,
        IsTintable=is_spot or palette_id != 0,
        Tint=tint,
        PaletteID=palette_id,
        PaletteIndex=palette_index,
        Name=lambda _c=False: name,
    )


def _make_shape(sid, *, kind=1, left=10.0, top=90.0, width=40.0, height=30.0,
                linked=False, px=(400, 300), dpi=(300.0, 300.0), bmp_mode=4,
                artistic=True, has_outline=True, effects=None, powerclip=None):
    layer = SimpleNamespace(Name="Layer 1", Master=False, IsSpecialLayer=False, Visible=True, Editable=True, Printable=True)
    log = []

    class _Fill:
        Type = 1
        UniformColor = _make_color(5)

        def ApplyUniformFill(self, col):
            log.append(("ApplyUniformFill", col))
            self.Type = 1
            self.UniformColor = col

    class _Outline:
        Type = 1 if has_outline else 0
        _width = 0.5 if has_outline else 0.0
        _color = _make_color(5)

        @property
        def Width(self):
            return self._width

        @Width.setter
        def Width(self, val):
            log.append(("Outline.Width", val))
            self._width = val
            if val > 0:
                self.Type = 1

        @property
        def Color(self):
            return self._color

        @Color.setter
        def Color(self, val):
            log.append(("Outline.Color", val))
            self._color = val

        def SetProperties(self, width, _style, color):
            raise AssertionError("v26.2 pywin32 rejects Outline.SetProperties with CDispatch Color")

    class _Fountain:
        Type = 1
        Angle = 0.0
        Steps = 0
        EdgePad = 0
        MidPoint = 50
        CenterOffsetX = 0.0
        CenterOffsetY = 0.0

    class _Transparency:
        Type = 0
        Start = 0
        End = 100
        _merge = 0
        _applied = 2
        Fountain = _Fountain()

        def ApplyFountainTransparency(self, start, end, ftype, angle, steps, pad, mid, cx, cy):
            log.append(("ApplyFountainTransparency", start, end, ftype, angle, steps, pad, mid, cx, cy))
            self.Type = 2
            self.Start = start
            self.End = end
            self.Fountain.Type = ftype
            self.Fountain.Angle = angle
            self.Fountain.Steps = steps
            self.Fountain.EdgePad = pad
            self.Fountain.MidPoint = mid
            self.Fountain.CenterOffsetX = cx
            self.Fountain.CenterOffsetY = cy
            # Simulate Corel resetting MergeMode/AppliedTo during ApplyFountainTransparency.
            self._merge = 0
            self._applied = 2
            return self.Fountain

        @property
        def MergeMode(self):
            return self._merge

        @MergeMode.setter
        def MergeMode(self, val):
            log.append(("MergeMode", val))
            self._merge = val

        @property
        def AppliedTo(self):
            return self._applied

        @AppliedTo.setter
        def AppliedTo(self, val):
            log.append(("AppliedTo", val))
            self._applied = val

    class _Bitmap:
        ExternallyLinked = linked
        SizeWidth = px[0]
        SizeHeight = px[1]
        ResolutionX = dpi[0]
        ResolutionY = dpi[1]
        Mode = bmp_mode

        def Resample(self, w, h, aa, rx, ry):
            log.append(("Resample", w, h, aa, rx, ry))
            if w > 0:
                self.SizeWidth = w
            if h > 0:
                self.SizeHeight = h
            if rx > 0:
                self.ResolutionX = rx
            if ry > 0:
                self.ResolutionY = ry

        def ConvertTo(self, mode):
            log.append(("ConvertTo", mode))
            self.Mode = mode

        def Trace(self, *args):
            log.append(("Trace", args))
            return None

    eff_list = list(effects or [])
    s = SimpleNamespace(
        StaticID=sid,
        Type=kind,
        Name="",
        Locked=False,
        Layer=layer,
        LeftX=left,
        TopY=top,
        SizeWidth=width,
        SizeHeight=height,
        RotationAngle=0.0,
        ZOrder=1,
        Fill=_Fill(),
        Outline=_Outline(),
        Transparency=_Transparency(),
        Bitmap=_Bitmap(),
        PowerClip=powerclip,
        Effects=_FakeCollection(eff_list),
        Text=SimpleNamespace(IsArtisticText=artistic),
        _log=log,
        _effects=eff_list,
    )

    def _set_size(w, h):
        log.append(("SetSize", w, h))
        s.SizeWidth = w
        s.SizeHeight = h

    def _set_position(lx, ty):
        log.append(("SetPosition", lx, ty))
        s.LeftX = lx
        s.TopY = ty

    s.SetSize = _set_size
    s.SetPosition = _set_position
    return s


def _make_ctx(shapes, *, page_w=120.0, page_h=100.0, app=None):
    page = SimpleNamespace(
        Index=1,
        LeftX=0.0,
        TopY=page_h,
        SizeWidth=page_w,
        SizeHeight=page_h,
        Shapes=_FakeShapes(shapes),
    )
    doc = SimpleNamespace(
        Unit=MM,
        Dirty=False,
        ActivePage=page,
        Application=SimpleNamespace(ConvertUnits=lambda v, _a, _b: v),
        BeginCommandGroup=Mock(),
        EndCommandGroup=Mock(),
    )
    if app is None:
        app = SimpleNamespace(
            CreateRGBColor=lambda r, g, b: ("RGB", r, g, b),
            CreateCMYKColor=lambda c, m, y, k: ("CMYK", c, m, y, k),
            CreateFixedColor=lambda pid, pidx, tint: _make_color(1, is_spot=True, spot_name=f"PANTONE {pidx}", spot_id=pidx, tint=tint, palette_id=pid, palette_index=pidx),
            CreateSpotColorByName=lambda pal, name, tint: _make_color(25, is_spot=True, spot_name=name, spot_id=101, tint=tint, palette_id=36, name=name),
            CreateRegistrationColor=lambda: _make_color(20, is_spot=False, name="Registration"),
        )
    return SimpleNamespace(app=app, doc=doc), doc, page


class V10SchemaValidationTests(unittest.TestCase):
    def test_valid_and_invalid_schemas_all_8_ops(self):
        self.assertEqual(set(COLOR_EFFECT_MODELS), V10_OPS)
        self.assertTrue(V10_OPS <= LONG_OPERATIONS)

        valid_cases = [
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "fixed", "palette_id": "pantone_coated", "palette_index": 185, "tint": 80, "target": "fill"}),
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "by_name", "palette_identifier": "pantone_c", "spot_color_name": "PANTONE 185 C", "tint": 100, "target": "both", "outline_width_mm": 0.5}),
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "registration", "target": "outline", "outline_width_mm": 0.25}),
            ("set_fountain_transparency", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "start_pct": 10, "end_pct": 90, "type": "radial", "angle_deg": 45.0, "steps": 32, "edge_pad": 5, "midpoint": 55, "center_offset_x_pct": 10.0, "center_offset_y_pct": -10.0, "merge_mode": "multiply", "applied_to": "fill"}),
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "bci", "brightness": 10, "contrast": -5}),
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "hsl", "hue": -45, "saturation": 20}),
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "color_balance", "cyan_red": 15, "shadows": True, "midtones": False, "highlights": False}),
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "gamma", "gamma": 1.4}),
            ("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "width_px": 800, "height_px": 600, "anti_alias": True}),
            ("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "resolution_x_dpi": 300.0, "resolution_y_dpi": 300.0}),
            ("convert_bitmap_mode", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "cmyk"}),
            ("trace_bitmap_copy", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "trace_type": "detailed_logo", "smoothing": 25, "detail_level_percent": 80, "color_mode": "rgb", "color_count": 8}),
            ("create_contour_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "direction": "outside", "offset_mm": 2.5, "steps": 3, "outline_color": {"r": 10, "g": 20, "b": 30}}),
            ("set_lens_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "enabled": True, "lens_type": "magnify", "rate_or_magnification": 2.0}),
            ("set_lens_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "enabled": False}),
        ]
        for op, payload in valid_cases:
            validate(op, payload, True)

        invalid_cases = [
            # extra="forbid"
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "registration", "unknown": 1}),
            # fixed missing palette_index
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "fixed", "palette_id": "pantone_coated"}),
            # by_name with fixed field
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "by_name", "palette_identifier": "p", "spot_color_name": "n", "palette_index": 1}),
            # registration with palette_id
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "registration", "palette_id": "hks"}),
            # outline_width_mm on fill only
            ("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "registration", "target": "fill", "outline_width_mm": 0.5}),
            # strict=True (string instead of int)
            ("set_fountain_transparency", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "start_pct": "10"}),
            # edge_pad > 49
            ("set_fountain_transparency", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "edge_pad": 50}),
            # NaN forbidden
            ("set_fountain_transparency", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "angle_deg": float("nan")}),
            # adjust_color_tone missing params
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "bci"}),
            # adjust_color_tone mixed modes
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "bci", "brightness": 10, "gamma": 1.2}),
            # color_balance all tonal ranges disabled
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "color_balance", "cyan_red": 5, "shadows": False, "midtones": False, "highlights": False}),
            # gamma out of range
            ("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "gamma", "gamma": 0.05}),
            # resample_bitmap all zeros
            ("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1}),
            # convert_bitmap_mode unsupported mode
            ("convert_bitmap_mode", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "paletted"}),
            # trace_bitmap_copy invalid smoothing
            ("trace_bitmap_copy", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "smoothing": -2}),
            # create_contour_effect offset <= 0
            ("create_contour_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "offset_mm": 0.0}),
            # set_lens_effect unknown lens_type
            ("set_lens_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "lens_type": "unknown"}),
        ]
        for op, payload in invalid_cases:
            with self.subTest(op=op, payload=payload):
                with self.assertRaises(Fault) as err:
                    validate(op, payload, True)
                self.assertEqual(err.exception.code, "INVALID")


class V10GuardsAndTemplateTests(unittest.TestCase):
    def test_read_only_not_owned_and_stale_guards_all_8_ops(self):
        minimal = {
            "set_spot_color": {"shape_id": 1, "mode": "registration"},
            "set_fountain_transparency": {"shape_id": 1},
            "adjust_color_tone": {"shape_id": 1, "mode": "gamma", "gamma": 1.2},
            "resample_bitmap": {"shape_id": 1, "width_px": 100},
            "convert_bitmap_mode": {"shape_id": 1, "mode": "rgb"},
            "trace_bitmap_copy": {"shape_id": 1},
            "create_contour_effect": {"shape_id": 1, "offset_mm": 1.0},
            "set_lens_effect": {"shape_id": 1, "enabled": True},
        }
        with tempfile.TemporaryDirectory() as root:
            ro = Service(factory=Mock(), root=root, write=False)
            for op, extra in minimal.items():
                with self.assertRaises(Fault) as err:
                    ro.execute(op, {"doc_id": DOC_ID, "revision": 0, **extra})
                self.assertEqual(err.exception.code, "READ_ONLY", op)

            rw = Service(factory=Mock(), root=root, write=True)
            for op, extra in minimal.items():
                with self.assertRaises(Fault) as err:
                    rw.execute(op, {"doc_id": DOC_ID, "revision": 0, **extra})
                self.assertEqual(err.exception.code, "NOT_OWNED", op)

            created = rw.execute("create_document", {"width_mm": 100, "height_mm": 80})
            for op, extra in minimal.items():
                with self.assertRaises(Fault) as err:
                    rw.execute(op, {"doc_id": created["doc_id"], "revision": 99, **extra})
                self.assertEqual(err.exception.code, "STALE", op)

    def test_check_template_allows_13_and_16_and_preserves_rejections(self):
        def _doc_with(kind, *, linked=False):
            s = _make_shape(10, kind=kind, linked=linked)
            page = SimpleNamespace(Index=1, Layers=_FakeCollection([s.Layer]), Shapes=_FakeCollection([s]))
            master = SimpleNamespace(Index=0, Layers=_FakeCollection([]), Shapes=_FakeCollection([]))
            return SimpleNamespace(
                Unit=MM,
                Application=SimpleNamespace(ConvertUnits=lambda v, _a, _b: v),
                MasterPage=master,
                Pages=_FakeCollection([page]),
            )

        # Newly allowed live effect group types + embedded bitmap.
        Service.check_template(_doc_with(13))
        Service.check_template(_doc_with(16))
        Service.check_template(_doc_with(5, linked=False))

        # External bitmap remains rejected with TEMPLATE_LINK.
        with self.assertRaises(Fault) as link_err:
            Service.check_template(_doc_with(5, linked=True))
        self.assertEqual(link_err.exception.code, "TEMPLATE_LINK")

        # Other unsupported types remain rejected with TEMPLATE_TYPE.
        for bad_kind in (10, 11, 12, 18, 20):
            with self.subTest(bad_kind=bad_kind):
                with self.assertRaises(Fault) as err:
                    Service.check_template(_doc_with(bad_kind))
                self.assertEqual(err.exception.code, "TEMPLATE_TYPE")


class V10MockComTests(unittest.TestCase):
    def test_set_spot_color_rejects_empty_color_without_mutating_shape(self):
        s = _make_shape(1, kind=1)
        bad_app = SimpleNamespace(
            CreateSpotColorByName=lambda _p, _n, _t: _make_color(0, is_spot=False, spot_name=""),
        )
        ctx, doc, _ = _make_ctx([s], app=bad_app)
        a = validate("set_spot_color", {
            "doc_id": DOC_ID, "revision": 0, "shape_id": 1,
            "mode": "by_name", "palette_identifier": "pantone_c", "spot_color_name": "NO_SUCH_COLOR",
        }, True)
        with self.assertRaises(Fault) as err:
            set_spot_color(ctx, a)
        self.assertEqual(err.exception.code, "COLOR")
        self.assertEqual(s._log, [])
        doc.BeginCommandGroup.assert_not_called()

    def test_set_spot_color_fixed_by_name_and_registration(self):
        s = _make_shape(1, kind=1, has_outline=True)
        ctx, _, _ = _make_ctx([s])
        for payload in (
            {"mode": "fixed", "palette_id": "pantone_coated", "palette_index": 185, "tint": 75, "target": "fill"},
            {"mode": "by_name", "palette_identifier": "pantone_c", "spot_color_name": "PANTONE 185 C", "tint": 90, "target": "both", "outline_width_mm": 0.4},
            {"mode": "registration", "target": "outline"},
        ):
            a = validate("set_spot_color", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, **payload}, True)
            out = set_spot_color(ctx, a)
            self.assertEqual(out["mode"], payload["mode"])
            self.assertEqual(out["target"], payload["target"])

    def test_set_spot_color_v26_registration_com_error_and_outline_width(self):
        class _V26RegistrationColor:
            Type = 20
            IsSpot = False
            IsTintable = True
            Tint = 100
            PaletteID = 0
            Name = "unnamed color"

            @property
            def PaletteIndex(self):
                raise RuntimeError("Incompatible color model for this property or method")

            @property
            def SpotColorID(self):
                raise RuntimeError("Incompatible color model for this property or method")

        s = _make_shape(1, kind=1, has_outline=False)
        app = SimpleNamespace(CreateRegistrationColor=lambda: _V26RegistrationColor())
        ctx, _, _ = _make_ctx([s], app=app)
        a = validate("set_spot_color", {
            "doc_id": DOC_ID, "revision": 0, "shape_id": 1,
            "mode": "registration", "target": "outline", "outline_width_mm": 0.8,
        }, True)
        out = set_spot_color(ctx, a)
        self.assertEqual(out["color"]["color_type"], 20)
        self.assertNotIn("palette_index", out["color"])
        self.assertEqual(s._log[0], ("Outline.Width", 0.8))
        self.assertEqual(s._log[1][0], "Outline.Color")

    def test_set_fountain_transparency_sets_merge_and_applied_strictly_after(self):
        s = _make_shape(1, kind=1)
        ctx, _, _ = _make_ctx([s])
        a = validate("set_fountain_transparency", {
            "doc_id": DOC_ID, "revision": 0, "shape_id": 1,
            "start_pct": 5, "end_pct": 95, "type": "conical", "angle_deg": 30.0,
            "merge_mode": "multiply", "applied_to": "fill",
        }, True)
        out = set_fountain_transparency(ctx, a)
        order = [entry[0] for entry in s._log]
        self.assertEqual(order, ["ApplyFountainTransparency", "MergeMode", "AppliedTo"])
        self.assertEqual(out["merge_mode"], "multiply")
        self.assertEqual(out["applied_to"], "fill")
        self.assertEqual(out["type"], "conical")

    def test_adjust_color_tone_positional_bci_and_external_bitmap_rejection(self):
        bci_calls = []
        s = _make_shape(1, kind=1)
        s.ApplyEffectBCI = lambda *args, **kwargs: bci_calls.append((args, kwargs))
        s.ApplyEffectHSL = Mock()
        s.ApplyEffectColorBalance = Mock()
        s.ApplyEffectGamma = Mock()
        ctx, _, _ = _make_ctx([s])

        a_bci = validate("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "bci", "brightness": 12, "contrast": -4}, True)
        out = adjust_color_tone(ctx, a_bci)
        self.assertEqual(bci_calls, [((12, -4, 0), {})])
        self.assertEqual(out["parameters"], {"brightness": 12, "contrast": -4, "intensity": 0})

        # Mid-mutation failure on void method must raise MUTATION_UNCERTAIN.
        s.ApplyEffectGamma = Mock(side_effect=RuntimeError("COM boom"))
        a_gamma = validate("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "gamma", "gamma": 1.5}, True)
        with self.assertRaises(Fault) as err:
            adjust_color_tone(ctx, a_gamma)
        self.assertEqual(err.exception.code, "MUTATION_UNCERTAIN")

        # Externally linked bitmap rejected before mutation.
        ext = _make_shape(2, kind=5, linked=True)
        ctx_ext, _, _ = _make_ctx([ext])
        a_ext = validate("adjust_color_tone", {"doc_id": DOC_ID, "revision": 0, "shape_id": 2, "mode": "gamma", "gamma": 1.2}, True)
        with self.assertRaises(Fault) as err:
            adjust_color_tone(ctx_ext, a_ext)
        self.assertEqual(err.exception.code, "BITMAP_LINK")

    def test_resample_bitmap_limits_external_link_and_readback(self):
        # External link rejected
        ext = _make_shape(1, kind=5, linked=True)
        ctx, _, _ = _make_ctx([ext])
        a = validate("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "width_px": 200}, True)
        with self.assertRaises(Fault) as err:
            resample_bitmap(ctx, a)
        self.assertEqual(err.exception.code, "BITMAP_LINK")

        # 16 MP limit by explicit px
        bmp = _make_shape(2, kind=5, linked=False, px=(400, 300), width=50.0, height=50.0)
        ctx2, _, _ = _make_ctx([bmp])
        a_big_px = validate("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 2, "width_px": 5000, "height_px": 4000}, True)
        with self.assertRaises(Fault) as err:
            resample_bitmap(ctx2, a_big_px)
        self.assertEqual(err.exception.code, "LIMIT")

        # 16 MP limit by DPI * physical size (1000mm x 1000mm @ 200 DPI -> ~61.9 MP)
        huge = _make_shape(3, kind=5, linked=False, px=(200, 200), width=1000.0, height=1000.0)
        ctx3, _, _ = _make_ctx([huge], page_w=1200.0, page_h=1200.0)
        a_big_dpi = validate("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 3, "resolution_x_dpi": 200.0, "resolution_y_dpi": 200.0}, True)
        with self.assertRaises(Fault) as err:
            resample_bitmap(ctx3, a_big_dpi)
        self.assertEqual(err.exception.code, "LIMIT")

        # Happy path (explicit px + DPI -> does not override SetSize/SetPosition)
        a_ok = validate("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 2, "width_px": 600, "height_px": 450, "resolution_x_dpi": 150.0, "resolution_y_dpi": 150.0}, True)
        out = resample_bitmap(ctx2, a_ok)
        self.assertEqual(out["size_px"], [600, 450])
        self.assertEqual(out["resolution_dpi"], [150.0, 150.0])
        self.assertFalse(any(entry[0] == "SetSize" for entry in bmp._log))

        # Pixel-only resample: simulate Corel v26 shrinking physical bounds, verify restore in place
        bmp_px = _make_shape(4, kind=5, linked=False, left=15.0, top=85.0, width=50.0, height=40.0, px=(590, 472), dpi=(300.0, 300.0))
        orig_resample = bmp_px.Bitmap.Resample

        def _shrinking_resample(w, h, aa, rx, ry):
            orig_resample(w, h, aa, rx, ry)
            if (w > 0 or h > 0) and rx == 0.0 and ry == 0.0:
                bmp_px.LeftX = 23.0
                bmp_px.TopY = 78.5
                bmp_px.SizeWidth = 33.9
                bmp_px.SizeHeight = 27.1

        bmp_px.Bitmap.Resample = _shrinking_resample
        ctx4, _, _ = _make_ctx([bmp_px])
        a_px_only = validate("resample_bitmap", {"doc_id": DOC_ID, "revision": 0, "shape_id": 4, "width_px": 400, "height_px": 320}, True)
        out_px = resample_bitmap(ctx4, a_px_only)
        self.assertEqual(out_px["size_px"], [400, 320])
        self.assertEqual(list(out_px["bounds_mm"]), [15.0, 15.0, 50.0, 40.0])
        self.assertIn(("SetSize", 50.0, 40.0), bmp_px._log)
        self.assertIn(("SetPosition", 15.0, 85.0), bmp_px._log)

    def test_convert_bitmap_mode_and_uncertain_on_mismatch(self):
        bmp = _make_shape(1, kind=5, linked=False, bmp_mode=4)
        ctx, _, _ = _make_ctx([bmp])
        a = validate("convert_bitmap_mode", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "cmyk"}, True)
        out = convert_bitmap_mode(ctx, a)
        self.assertEqual(out["previous_mode"], 4)
        self.assertEqual(out["mode"], 5)
        self.assertEqual(out["mode_name"], "cmyk")

        # Silent no-op mismatch -> MUTATION_UNCERTAIN
        bmp.Bitmap.ConvertTo = lambda _m: None
        a2 = validate("convert_bitmap_mode", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "mode": "grayscale"}, True)
        with self.assertRaises(Fault) as err:
            convert_bitmap_mode(ctx, a2)
        self.assertEqual(err.exception.code, "MUTATION_UNCERTAIN")

    def test_trace_bitmap_copy_preserves_source_and_enforces_page_shapes(self):
        bmp = _make_shape(1, kind=5, linked=False)
        traced_curve = _make_shape(20, kind=3)
        traced_curve.Delete = Mock()
        trace_args = []

        def _fake_trace(*args):
            trace_args.append(args)
            return SimpleNamespace(Finish=lambda: _FakeCollection([traced_curve]))

        bmp.Bitmap.Trace = _fake_trace
        ctx, _, page = _make_ctx([bmp])
        a = validate("trace_bitmap_copy", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "trace_type": "logo"}, True)
        out = trace_bitmap_copy(ctx, a)
        # 7th arg (index 6) is DeleteOriginalObject -> strictly False
        self.assertFalse(trace_args[0][6])
        self.assertEqual(out["source_id"], 1)
        self.assertEqual(out["created_ids"], [20])
        self.assertTrue(out["source_preserved"])

        # PAGE_SHAPES overflow triggers cleanup rollback
        many = [_make_shape(1, kind=5, linked=False)] + [_make_shape(i, kind=3) for i in range(2, PAGE_SHAPES + 1)]
        many[0].Bitmap.Trace = _fake_trace
        ctx_full, _, _ = _make_ctx(many)
        with self.assertRaises(Fault) as err:
            trace_bitmap_copy(ctx_full, a)
        self.assertEqual(err.exception.code, "LIMIT")

    def test_create_contour_effect_passes_none_for_omitted_colors(self):
        s = _make_shape(1, kind=1, left=20.0, top=80.0, width=30.0, height=20.0)
        calls = []
        group = _make_shape(99, kind=13, left=18.0, top=82.0, width=34.0, height=24.0)

        def _create_contour(*args):
            calls.append(args)
            contour = SimpleNamespace(
                Direction=args[0], Offset=args[1], Steps=args[2],
                EndCapType=args[9], CornerType=args[10], ContourGroup=group,
            )
            return SimpleNamespace(Type=6, Contour=contour, Clear=Mock())

        s.CreateContour = _create_contour
        ctx, _, _ = _make_ctx([s])
        a = validate("create_contour_effect", {
            "doc_id": DOC_ID, "revision": 0, "shape_id": 1,
            "direction": "outside", "offset_mm": 2.0, "steps": 2,
        }, True)
        out = create_contour_effect(ctx, a)
        # Args 4, 5, 6 are OutlineColor, FillColor, FillColor2 -> must be None, not 0.
        self.assertIsNone(calls[0][4])
        self.assertIsNone(calls[0][5])
        self.assertIsNone(calls[0][6])
        self.assertEqual(out["contour_group_id"], 99)
        self.assertEqual(out["steps"], 2)

    def test_create_contour_effect_to_center_accepts_auto_steps_and_clears_on_mismatch(self):
        # Corel v26 computes Steps automatically for cdrContourToCenter (2).
        s = _make_shape(1, kind=1, left=20.0, top=80.0, width=40.0, height=25.0)
        group = _make_shape(101, kind=13, left=23.0, top=77.0, width=34.0, height=19.0)
        clear_mock = Mock()
        s.CreateContour = lambda *args: SimpleNamespace(
            Type=6,
            Contour=SimpleNamespace(Direction=2, Offset=args[1], Steps=4, EndCapType=args[9], CornerType=args[10], ContourGroup=group),
            Clear=clear_mock,
        )
        ctx, doc, _ = _make_ctx([s])
        a_tc = validate("create_contour_effect", {
            "doc_id": DOC_ID, "revision": 0, "shape_id": 1,
            "direction": "to_center", "offset_mm": 3.0, "steps": 2,
        }, True)
        out = create_contour_effect(ctx, a_tc)
        self.assertEqual(out["direction"], "to_center")
        self.assertEqual(out["steps"], 4)

        # Mismatched steps for outside must clear the effect and restore Dirty.
        s2 = _make_shape(2, kind=1, left=20.0, top=80.0, width=40.0, height=25.0)
        clear_bad = Mock()
        s2.CreateContour = lambda *args: SimpleNamespace(
            Type=6,
            Contour=SimpleNamespace(Direction=1, Offset=args[1], Steps=5, EndCapType=args[9], CornerType=args[10], ContourGroup=group),
            Clear=clear_bad,
        )
        ctx2, doc2, _ = _make_ctx([s2])
        doc2.Dirty = False
        a_bad = validate("create_contour_effect", {
            "doc_id": DOC_ID, "revision": 0, "shape_id": 2,
            "direction": "outside", "offset_mm": 2.0, "steps": 2,
        }, True)
        with self.assertRaises(Fault) as err:
            create_contour_effect(ctx2, a_bad)
        self.assertEqual(err.exception.code, "VERIFY")
        clear_bad.assert_called_once()
        self.assertFalse(doc2.Dirty)

    def test_set_lens_effect_create_update_and_clear(self):
        s = _make_shape(1, kind=1)
        lens_calls = []

        def _create_lens(*args):
            lens_calls.append(args)
            lens = SimpleNamespace(
                Type=args[0], Rate=int(args[1]), Magnification=float(args[1]),
                Color=args[2], FromColor=args[2], ToColor=args[3],
                ColorMapPalette=args[4], Frozen=False,
            )
            eff = SimpleNamespace(Type=9, Lens=lens)
            s._effects.append(eff)
            s.Effects = _FakeCollection(s._effects)
            return eff

        def _clear_effect(kind):
            s._effects[:] = [e for e in s._effects if e.Type != kind]
            s.Effects = _FakeCollection(s._effects)

        s.CreateLens = _create_lens
        s.ClearEffect = _clear_effect
        ctx, _, _ = _make_ctx([s])

        # Create with omitted colors -> must pass None, not 0.
        a1 = validate("set_lens_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "enabled": True, "lens_type": "transparency", "rate_or_magnification": 40.0}, True)
        out1 = set_lens_effect(ctx, a1)
        self.assertIsNone(lens_calls[0][2])
        self.assertIsNone(lens_calls[0][3])
        self.assertEqual(out1["lens_type"], "transparency")

        # Update existing lens (no second CreateLens call).
        a2 = validate("set_lens_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "enabled": True, "lens_type": "magnify", "rate_or_magnification": 2.5}, True)
        out2 = set_lens_effect(ctx, a2)
        self.assertEqual(len(lens_calls), 1)
        self.assertEqual(out2["lens_type"], "magnify")
        self.assertEqual(out2["magnification"], 2.5)

        # Clear lens via enabled=False -> ClearEffect(9).
        a3 = validate("set_lens_effect", {"doc_id": DOC_ID, "revision": 0, "shape_id": 1, "enabled": False}, True)
        out3 = set_lens_effect(ctx, a3)
        self.assertFalse(out3["enabled"])
        self.assertIsNone(out3["lens_type"])
        self.assertEqual(s.Effects.Count, 0)


class FourTransportParityV10Tests(unittest.IsolatedAsyncioTestCase):
    async def test_all_122_operations_match_across_mcp_http_json_cli_and_axi(self):
        core_rows = {op["name"]: op for op in catalog()}
        self.assertEqual(len(core_rows), 122)
        self.assertEqual(len(MODELS), 122)
        self.assertEqual(len(READ), 18)
        self.assertEqual(len(MODELS) - len(READ), 104)
        self.assertTrue(V10_OPS <= set(core_rows))

        # 1. HTTP REST transport (/v1/operations)
        jobs = Jobs(Mock(), write=False)
        jobs.worker.submit.side_effect = lambda *_: Ticket()
        secret = "v10-parity-secret-" * 2
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1",
            transport=httpx.ASGITransport(app=application(jobs, secret), client=("127.0.0.1", 10)),
            headers={"Authorization": "Bearer " + secret},
        ) as client:
            resp = await client.get("/v1/operations")
            self.assertEqual(resp.status_code, 200)
            http_rows = {op["name"]: op for op in resp.json()["operations"]}
        self.assertEqual(set(http_rows), set(core_rows))
        for name, r in core_rows.items():
            self.assertEqual(http_rows[name]["inputSchema"], r["inputSchema"], name)
            self.assertEqual(http_rows[name]["read_only"], r["read_only"], name)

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
        for name, r in core_rows.items():
            self.assertEqual(mcp_tools[name].inputSchema, r["inputSchema"], name)
            self.assertEqual(mcp_tools[name].annotations.readOnlyHint, r["read_only"], name)

        # 3. JSON CLI transport (batch_input including @last shape_id chaining for all 8 ops)
        plan = [
            {"operation": "create_document", "args": {"width_mm": 140, "height_mm": 100}},
            {"operation": "create_rectangle", "args": {"doc_id": "@last", "x_mm": 15.0, "y_mm": 15.0, "width_mm": 40.0, "height_mm": 30.0}},
            {"operation": "set_spot_color", "args": {"doc_id": "@last", "shape_id": "@last", "mode": "registration", "target": "fill"}},
            {"operation": "set_fountain_transparency", "args": {"doc_id": "@last", "shape_id": "@last", "merge_mode": "multiply"}},
            {"operation": "adjust_color_tone", "args": {"doc_id": "@last", "shape_id": "@last", "mode": "bci", "brightness": 10}},
            {"operation": "create_contour_effect", "args": {"doc_id": "@last", "shape_id": "@last", "offset_mm": 2.0, "steps": 2}},
            {"operation": "set_lens_effect", "args": {"doc_id": "@last", "shape_id": "@last", "lens_type": "transparency"}},
            {"operation": "rasterize_copy", "args": {"doc_id": "@last", "shape_id": "@last", "dpi": 150, "mode": "rgb"}},
            {"operation": "resample_bitmap", "args": {"doc_id": "@last", "shape_id": "@last", "resolution_x_dpi": 100.0, "resolution_y_dpi": 100.0}},
            {"operation": "convert_bitmap_mode", "args": {"doc_id": "@last", "shape_id": "@last", "mode": "cmyk"}},
            {"operation": "trace_bitmap_copy", "args": {"doc_id": "@last", "shape_id": "@last", "trace_type": "logo"}},
        ]
        self.assertEqual(len(batch_input(plan, True)), len(plan))

        # 4. AXI CLI transport (paginated operations + schema for all 8 new v1.0 ops)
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
        self.assertEqual(total, 122)
        axi_names = {item["name"]: item["access"] for item in axi_items}
        self.assertEqual(set(axi_names), set(core_rows))
        for name, r in core_rows.items():
            self.assertEqual(axi_names[name], "read" if r["read_only"] else "write", name)
        for op in sorted(V10_OPS):
            sproc = subprocess.run(
                [sys.executable, "-B", "-m", "corelx.axi", "schema", op, "--full", "--format", "json"],
                cwd=ROOT, encoding="utf-8", capture_output=True, timeout=30,
            )
            self.assertEqual(sproc.returncode, 0, sproc.stderr)
            sdata = json.loads(sproc.stdout)
            self.assertEqual(sdata["schema"], core_rows[op]["inputSchema"], op)


if __name__ == "__main__":
    unittest.main()
