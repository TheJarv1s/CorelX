import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from corelx.assets import Assets, svg
from corelx.catalog import catalog
from corelx.graphics import retain_svg_tracking, verify_svg
from corelx.model import ADVANCED, Fault, READ, validate
from corelx.vectors import local_definition


class SixAreaPolicies(unittest.TestCase):
    def test_envelope_requires_four_distinct_clockwise_convex_corners(self):
        target = dict(doc_id="f"*32, revision=0, shape_id=4)
        tl,tr,br,bl = ((1,1),(8,1),(9,9),(0,9))
        def validate_quad(points):
            return validate("set_envelope", {**target,"corners":[dict(x_mm=x,y_mm=y) for x,y in points]}, True)
        self.assertEqual(len(validate_quad([tl,tr,br,bl]).corners),4)
        for bad in ([tl,tr,br], [tl,bl,br,tr], [tl,tr,bl,br], [tl,tr,tr,bl], [tl,tr,(3,3),br]):
            with self.subTest(points=bad), self.assertRaises(Fault):
                validate_quad(bad)

    def test_no_gutter_in_one_column_or_invalid_shadow_opacity(self):
        target = dict(doc_id="f"*32, revision=0, shape_id=4)
        for op, args in [("set_frame_columns",dict(columns=1,gutter_mm=5)),
                         ("set_frame_columns",dict(columns=9,gutter_mm=0)),
                         ("set_drop_shadow",dict(offset_x_mm=5,offset_y_mm=-5,opacity=101,
                                                 feather=10,color=dict(r=0,g=0,b=0)))]:
            with self.subTest(operation=op), self.assertRaises(Fault):
                validate(op,{**target,**args},True)

    def test_svg_tracking_preserves_live_characters_and_rejects_ambiguous_labels(self):
        from xml.etree import ElementTree as ET
        root = '<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="20mm" viewBox="0 0 5000 2000">{}</svg>'
        node = '<text x="20" y="350">TYPE</text>'
        with tempfile.TemporaryDirectory() as tmp:
            svg = Path(tmp)/"test.svg"
            svg.write_text(root.format(node))
            retain_svg_tracking(svg, {"TYPE":.7}, [50,20])
            label, = ET.parse(svg).getroot().findall(".//{*}text")
            self.assertEqual(label.text, "TYPE")
            self.assertEqual([float(v) for v in label.get("dx").split()], [0,70,70,70])
            svg.write_text(root.format(node+node))
            with self.assertRaisesRegex(Fault, "unique plain SVG label"):
                retain_svg_tracking(svg, {"TYPE":.7}, [50,20])

    def test_interior_gradient_stops(self):
        target = dict(doc_id="f"*32, revision=0, shape_id=4)
        color = {"r":10,"g":30,"b":80}
        for positions in ([0], [100], [40,40], [80,20], list(range(1,18))):
            with self.subTest(positions=positions), self.assertRaises(Fault):
                validate("set_gradient_stops", {**target, "stops":[
                    {"position":pos, "color":color} for pos in positions]}, True)
        self.assertEqual(validate("set_gradient_stops", {**target,"stops":[]}, True).stops, [])

    def test_blend_skew_and_ink_arguments(self):
        target = dict(doc_id="f"*32, revision=0, shape_id=4)
        for op, extra in (("skew_shape", {"axis":"vertical","angle_deg":90}),
                          ("create_blend", {"target_id":5,"steps":0}),
                          ("set_blend_steps", {"steps":65}), ("set_overprint", {})):
            with self.subTest(op=op), self.assertRaises(Fault):
                validate(op, {**target, **extra}, True)
        flags = validate("set_overprint", {**target, "fill":False}, True)
        self.assertIs(flags.fill, False)
        self.assertIsNone(flags.outline)

    def test_only_local_unnested_symbols_can_be_addressed(self):
        symbol = Mock(Name="Pulse", Linked=False, HasLinks=False, Nested=False, Editable=True)
        doc = Mock()
        doc.SymbolLibrary.Symbols.Count = 1
        doc.SymbolLibrary.Symbols.Item.return_value = symbol
        self.assertIs(local_definition(doc, "Pulse"), symbol)
        for field in ("Linked", "HasLinks", "Nested", "Editable"):
            with self.subTest(field=field), patch.object(symbol, field, field != "Editable"):
                with self.assertRaises(Fault) as ctx:
                    local_definition(doc, "Pulse")
                self.assertEqual(ctx.exception.code, "SYMBOL")
        symbol.EnterEditMode.assert_not_called()

    def test_exact_word_style_and_svg_inputs(self):
        target = dict(doc_id="f"*32, revision=0, shape_id=1)
        validate("format_word", {**target, "word": "NOVA", "occurrence": 2, "bold": False}, True)
        for args in ({"word": "NOVA"}, {"word": "NOVA CLUB", "bold": True}, {"word": "NOVA", "occurrence": 0, "italic": True}):
            with self.subTest(args=args), self.assertRaises(Fault):
                validate("format_word", {**target, **args}, True)
        with self.assertRaises(Fault):
            validate("export_svg", {**target, "stem": "../sign"}, True)

    def test_svg_viewport_and_embedded_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "proof.svg"
            body = '<svg xmlns="http://www.w3.org/2000/svg" width="18mm" height="18mm" viewBox="0 0 180 180">{}</svg>'
            file.write_text(body.format('<circle r="90" fill="url(#ink)"/>'))
            self.assertEqual(verify_svg(file, [18, 18])["size_mm"], [18, 18])
            with self.assertRaises(Fault):
                verify_svg(file, [120, 80])
            file.write_text(body.format('<image href="photo.png"/>'))
            with self.assertRaises(Fault):
                verify_svg(file, [18, 18])

    def test_registration_and_read_only(self):
        names = {r["name"] for r in catalog()}
        self.assertTrue(names.issuperset(ADVANCED))
        for op in ADVANCED.keys() - READ:
            with self.subTest(op=op), self.assertRaises(Fault) as ctx:
                validate(op, {}, False)
            self.assertEqual(ctx.exception.code, "READ_ONLY")

    def test_shape_ids_must_be_distinct(self):
        with self.assertRaises(Fault):
            validate("group_shapes", dict(doc_id="f"*32, revision=2, shape_ids=[4, 4]), True)

    def test_assets_snapshot_at_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logo = root / "logo.svg"
            logo.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="8" height="4"/></svg>')
            manifest = root / "assets.json"
            manifest.write_text(json.dumps({"logo": logo.name}))
            with patch.dict(os.environ, CORELX_ASSET_MANIFEST=str(manifest)):
                assets = Assets()
            logo.write_bytes(b"changed")
            self.assertIn(b"rect", assets.get("logo", {".svg"})[1])
            with self.assertRaises(Fault):
                assets.get("../logo.svg", {".svg"})

    def test_external_svg_content_is_rejected(self):
        for body in ['<image href="https://invalid.invalid/x"/>', '<script/>',
                     '<rect fill="url(#external)"/>', '<g onload="anything"/>']:
            with self.subTest(body=body), self.assertRaises(ValueError):
                svg(f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>'.encode())

    def test_external_source_path_is_not_an_mcp_argument(self):
        for op in ("open_template_copy", "import_asset"):
            with self.assertRaises(Fault):
                validate(op, {"asset": "../original.cdr"}, True)
