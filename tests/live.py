"""Explicit Windows/CorelDRAW integration checks. Run only in an interactive test session."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from corelx.model import Fault
from corelx.service import Service


class CorelIntegration(unittest.TestCase):
    def test_artistic_envelope_and_repeat_shadow_on_ellipse(self):
        created = self.s.execute("create_document", {"width_mm":100, "height_mm":70})
        state = dict(doc_id=created["doc_id"], revision=0)

        def call(op, **fields):
            result = self.s.execute(op, {**state, **fields})
            state["revision"] = result["revision"]
            return result

        title = call("create_text", x_mm=12, y_mm=8, text="PRISM")["shape_id"]
        corners = [{"x_mm":x, "y_mm":y} for x,y in [(10,10),(43,12),(45,27),(8,25)]]
        call("set_envelope", shape_id=title, corners=corners)
        described = call("inspect_owned_shape", shape_id=title)
        self.assertEqual((described["type"],described["text"]), (6,"PRISM"))
        self.assertEqual(len(described["envelope"]["corners_mm"]), 4)
        badge = call("create_ellipse", x_mm=52, y_mm=30, width_mm=20, height_mm=10)["shape_id"]
        call("set_fill", shape_id=badge, color={"r":110,"g":60,"b":40})
        shadow = dict(shape_id=badge, opacity=70, feather=0, offset_x_mm=-3, offset_y_mm=-2,
                      color={"r":35,"g":40,"b":45})
        original = call("set_drop_shadow", **shadow)
        muted = call("set_drop_shadow", **{**shadow, "opacity":0})
        self.assertEqual(muted["opacity"], 0)
        restored = call("set_drop_shadow", **{**shadow,"feather":10})
        self.assertEqual(original["shadow_id"], restored["shadow_id"])
        self.assertEqual(call("inspect_owned_shape",shape_id=badge)["drop_shadow"]["offset_y_mm"], -2)

    def test_tracking_measure_and_recover_after_bounds(self):
        created = self.s.execute("create_document", {"width_mm": 80, "height_mm": 50})
        state = dict(doc_id=created["doc_id"], revision=0)

        def call(op, **fields):
            result = self.s.execute(op, {**state, **fields})
            state["revision"] = result["revision"]
            return result

        sid = call("create_text", x_mm=3, y_mm=8, text="FOLIO")["shape_id"]
        call("format_text", shape_id=sid, font="Arial", size_pt=24, bold=True, italic=False, alignment="left")
        observed = call("inspect_owned_shape", shape_id=sid)
        call("move_shape", shape_id=sid, x_mm=79-observed["bounds_mm"][2], y_mm=8)
        with self.assertRaisesRegex(Fault, "exceeds the test page"):
            call("set_text_tracking", shape_id=sid, spacing=100)
        self.assertEqual(call("inspect_owned_shape", shape_id=sid)["tracking"], observed["tracking"])
        call("move_shape", shape_id=sid, x_mm=3, y_mm=8)
        widened = call("set_text_tracking", shape_id=sid, spacing=40)
        self.assertGreater(widened["bounds_mm"][2], widened["previous_width_mm"]+2)
        restored = call("set_text_tracking", shape_id=sid, spacing=0)
        self.assertAlmostEqual(restored["bounds_mm"][2], observed["bounds_mm"][2], delta=.02)

    def test_shear_and_inverse_on_asymmetric_curve(self):
        created = self.s.execute("create_document", {"width_mm": 80, "height_mm": 60})
        state = dict(doc_id=created["doc_id"], revision=0)
        triangle = self.s.execute("create_path", {**state, "closed":True, "start":{"x_mm":10,"y_mm":10},
            "segments":[{"end":{"x_mm":30,"y_mm":12}}, {"end":{"x_mm":17,"y_mm":25}}]})
        state.update(shape_id=triangle["shape_id"], revision=triangle["revision"])

        def nodes():
            return [(v["x_mm"],v["y_mm"]) for v in self.s.execute("inspect_nodes", state)["nodes"]]

        original = nodes()
        for axis in ("horizontal","vertical"):
            for angle in (30,-30):
                result = self.s.execute("skew_shape", {**state,"axis":axis,"angle_deg":angle})
                state["revision"] = result["revision"]
                if angle == 30:
                    transformed = nodes()
                    fixed = 1 if axis=="horizontal" else 0
                    for a,b in zip(original,transformed):
                        self.assertAlmostEqual(a[fixed],b[fixed],delta=.02)
                    self.assertGreater(max(abs(a[1-fixed]-b[1-fixed]) for a,b in zip(original,transformed)),5)
            for a,b in zip(original,nodes()):
                self.assertAlmostEqual(a[0],b[0],delta=.02)
                self.assertAlmostEqual(a[1],b[1],delta=.02)

    def test_blend_inspection_after_reopening_and_cross_layer_rejection(self):
        created = self.s.execute("create_document", {"width_mm": 80, "height_mm": 60})
        state = dict(doc_id=created["doc_id"], revision=0)

        def call(op, **fields):
            result = self.s.execute(op, {**state, **fields})
            state["revision"] = result["revision"]
            return result

        left, right = [call("create_rectangle", x_mm=x, y_mm=10, width_mm=10, height_mm=10)["shape_id"]
                       for x in (10, 52)]
        call("create_layer", name="Markers")
        call("move_to_layer", shape_id=right, name="Markers")
        with self.assertRaisesRegex(Fault, "share an editable layer"):
            call("create_blend", shape_id=left, target_id=right, steps=4)
        call("move_to_layer", shape_id=left, name="Markers")
        call("create_blend", shape_id=left, target_id=right, steps=4)
        saved = call("save_as", stem="blend")
        copy = self.s.execute("open_template_copy", {"asset":saved["template_asset"]})
        state.update(doc_id=copy["doc_id"], revision=copy["revision"])
        group, = (r for r in call("document_tree")["pages"][0]["shapes"] if r["type"]==10)
        observed = call("inspect_owned_shape", shape_id=group["shape_id"])
        for field in ("start_id","end_id","steps"):
            self.assertEqual(observed[field], group[field])
        self.assertEqual(call("set_blend_steps", shape_id=group["shape_id"], steps=1)["steps"], 1)

    def test_group_symbol_across_pages_and_template_copy(self):
        created = self.s.execute("create_document", {"width_mm": 80, "height_mm": 50})
        args = {"doc_id": created["doc_id"], "revision": 0}

        def call(op, **fields):
            result = self.s.execute(op, {**args, **fields})
            args["revision"] = result["revision"]
            return result

        members = [call("create_rectangle", x_mm=x, y_mm=5, width_mm=5, height_mm=5)["shape_id"] for x in (4, 12)]
        group = call("group_shapes", shape_ids=members)
        call("define_symbol", shape_id=group["shape_id"], name="Pair")
        call("add_page", width_mm=80, height_mm=50, name="Second")
        call("place_symbol", name="Pair", x_mm=20, y_mm=12, width_mm=26, height_mm=10)
        saved = call("save_as", stem="group-symbol")
        copy = self.s.execute("open_template_copy", {"asset":saved["template_asset"]})
        args.update(doc_id=copy["doc_id"], revision=0)
        color = {"r":20, "g":130, "b":105}
        changed = call("set_symbol_fill", name="Pair", color=color)
        self.assertEqual((changed["components"], changed["instance_count"]), (2, 2))
        tree = call("document_tree")
        self.assertEqual([[r["symbol"] for r in page["shapes"]] for page in tree["pages"]], [["Pair"], ["Pair"]])
        report = call("preflight_document", minimum_dpi=120)
        self.assertIn(5, report["color_types"])
        self.assertFalse(report["issues"])

    def test_word_in_paragraph_and_guide_page_scope(self):
        created = self.s.execute("create_document", {"width_mm": 120, "height_mm": 80})
        args = {"doc_id": created["doc_id"], "revision": 0}
        def call(op, **fields):
            result = self.s.execute(op, {**args, **fields})
            args["revision"] = result["revision"]
            return result
        label = call("create_paragraph", x_mm=5, y_mm=5, width_mm=100, height_mm=30,
                     text="Светлый свет, свет!", font="Arial", size_pt=16,
                     bold=False, italic=False, alignment="left")
        formatted = call("format_word", shape_id=label["shape_id"], word="свет", occurrence=2, italic=True)
        self.assertTrue(formatted["italic"])
        doc = self.s.documents[args["doc_id"]].doc
        txt = doc.ActivePage.Shapes.Item(1).Text
        self.assertFalse(txt.Range(8, 12).Italic)
        self.assertTrue(txt.Range(14, 18).Italic)
        call("add_page", width_mm=70, height_mm=40, name="Second")
        call("create_guide", orientation="horizontal", position_mm=13)
        tree = call("document_tree")["pages"]
        guides = [[s for s in p["shapes"] if s["type"] == 9] for p in tree]
        self.assertFalse(guides[0])
        self.assertAlmostEqual(guides[1][0]["position_mm"], 13, places=2)
        self.assertEqual(doc.MasterPage.GuidesLayer.Shapes.Count, 0)
        call("activate_page", page=1)
        svg = call("export_svg", stem="outlined-word", text_as_curves=True)
        import xml.etree.ElementTree as ET
        path = Path(svg["path"])
        self.assertNotIn(b"<!DOCTYPE", path.read_bytes())
        root = ET.parse(path).getroot()
        self.assertIsNone(root.find(".//{*}text"))
        self.assertIsNotNone(root.find(".//{*}path"))

    def setUp(self):
        self.s = Service(activate=True, write=True)
        self.initial = self.s.draw.app.Documents.Count
        self.closed = set()

    def tearDown(self):
        # Only direct handles returned from CreateDocument during this test.
        for key, r in reversed(list(self.s.documents.items())):
            if key not in self.closed and not r.doc.FullFileName:
                r.doc.Dirty = False
                r.doc.Close()
        self.assertEqual(self.s.draw.app.Documents.Count, self.initial)
        self.s.close()

    def test_geometry(self):
        last = {}
        for step in json.loads(Path("examples/geometry.json").read_text()):
            args = step["args"]
            if args.get("doc_id") == "@last":
                args.update(doc_id=last["doc_id"], revision=last["revision"])
            last = self.s.execute(step["operation"], args)
            print(step["operation"], last)
        d = self.s.documents[last["doc_id"]].doc
        a = dict(document_index=d.Index, limit=1, offset=1)
        self.assertEqual(len(self.s.execute("inspect_document", a)["items"]), 1)
        self.assertEqual(self.s.execute("list_shapes", a)["total"], 2)
        pdf = Path(last["path"])
        original_bytes = pdf.read_bytes()
        with self.assertRaisesRegex(Fault, "new output"):
            self.s.execute("export_pdf", dict(doc_id=last["doc_id"], revision=last["revision"],
                                              stem="geometry", preset="synthetic-proof"))
        self.assertEqual(pdf.read_bytes(), original_bytes)

    def test_operator_granted_template_copy(self):
        created = self.s.execute("create_document", {"width_mm": 80, "height_mm": 50})
        rec = self.s.documents[created["doc_id"]]
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "approved.cdr"
            self.s.draw.save_clone(rec.doc, fixture)
            original = fixture.read_bytes()
            manifest = Path(tmp) / "assets.json"
            manifest.write_text(json.dumps({"approved": fixture.name}))
            with patch.dict("os.environ", CORELX_ASSET_MANIFEST=str(manifest)):
                service = Service(write=True, discard=True, root=tmp, factory=lambda _: self.s.draw)
            closed_copy = service.execute("open_template_copy", {"asset":"approved"})
            self.assertEqual(service.documents[closed_copy["doc_id"]].doc.ActivePage.Shapes.Count, 0)
            source = self.s.draw.app.OpenDocument(str(fixture))
            try:
                token = service.execute("open_template_copy", {"asset":"approved"})
                service.execute("create_rectangle", dict(doc_id=token["doc_id"], revision=0, x_mm=1, y_mm=1,
                                                         width_mm=10, height_mm=12))
                self.assertEqual(source.ActivePage.Shapes.Count, 0)
                self.assertFalse(source.Dirty)
                self.assertEqual(original, fixture.read_bytes())
            finally:
                service.close()
                source.Close()

    def test_pdfx1a_and_rejected_icc(self):
        created = self.s.execute("create_document", dict(width_mm=60, height_mm=40))
        target = dict(doc_id=created["doc_id"], revision=0)
        obj = self.s.execute("create_text", {**target, "x_mm": 3, "y_mm": 3, "text": "Test"})
        target["revision"] = obj["revision"]
        report = self.s.execute("preflight_document", {**target, "minimum_dpi": 120})
        profile = dict(color_mode="cmyk", rgb_profile=report["rgb_profile"], cmyk_profile=report["cmyk_profile"],
                       minimum_dpi=120, bleed_mm=1, crop_marks=True, embed_fonts=True, text_as_curves=False,
                       pdf_standard="pdf-x1a", output_icc_profile=report["cmyk_profile"])
        pdf = self.s.execute("publish_pdf", {**target, "profile": profile, "stem": "test-x1a"})
        self.assertIn("PDF/X-1a", pdf["pdfx_marker"] + pdf["pdfx_conformance"])
        target["revision"] = pdf["revision"]
        with self.assertRaises(Fault):
            self.s.execute("publish_pdf", {**target, "profile": {**profile, "output_icc_profile": "other"},
                                         "stem": "wrong-profile"})
        self.assertFalse((Path(created["output_dir"]) / "wrong-profile.pdf").exists())

    def test_partial_series_reports_each_row(self):
        created = self.s.execute("create_document", dict(width_mm=60, height_mm=40))
        target = dict(doc_id=created["doc_id"], revision=0)
        paragraph = self.s.execute("create_paragraph", {**target, "x_mm": 4, "y_mm": 4,
            "width_mm": 45, "height_mm": 12, "text": "Test", "font": "Arial", "size_pt": 12,
            "bold": False, "italic": False, "alignment": "left"})
        target["revision"] = paragraph["revision"]
        named = self.s.execute("name_shape", {**target, "shape_id": paragraph["shape_id"], "name": "Title"})
        target["revision"] = named["revision"]
        audit = self.s.execute("preflight_document", {**target, "minimum_dpi": 120})
        profile = dict(color_mode="native", rgb_profile=audit["rgb_profile"], cmyk_profile=audit["cmyk_profile"],
                       minimum_dpi=120, bleed_mm=0, crop_marks=False, embed_fonts=True, text_as_curves=False)
        result = self.s.execute("publish_series", {**target, "profile": profile, "rows": [
            {"stem": "overflow", "fields": {"Title": "Long text " * 120}},
            {"stem": "fits", "fields": {"Title": "Fits"}}]})
        self.assertFalse(result["complete"])
        self.assertEqual(result["rows"][0]["code"], "PREFLIGHT")
        self.assertFalse((Path(created["output_dir"]) / "overflow.pdf").exists())
        self.assertTrue(result["rows"][1]["ok"])
        self.assertTrue(Path(result["rows"][1]["path"]).is_file())

        target["revision"] = result["revision"]
        conditions = {**profile, "color_mode": "cmyk", "pdf_standard": "pdf-x4",
                      "output_icc_profile": audit["cmyk_profile"], "output_condition": "missing-condition"}
        rejected = self.s.execute("publish_series", {**target, "profile": conditions, "rows": [
            {"stem": "wrong-condition", "fields": {"Title": "Fits"}}]})
        self.assertFalse(rejected["complete"])
        row, = rejected["rows"]
        self.assertEqual(row["code"], "VERIFY")
        self.assertIn("OutputConditionIdentifier", row["message"])
        self.assertIn(audit["cmyk_profile"], row["message"])
        self.assertFalse((Path(created["output_dir"]) / "wrong-condition.pdf").exists())

    def test_mirror_axes_on_asymmetric_triangle(self):
        created = self.s.execute("create_document", {"width_mm": 80, "height_mm": 60})
        args = {"doc_id": created["doc_id"], "revision": 0}
        triangle = self.s.execute("create_path", {**args, "closed": True, "start": {"x_mm": 5, "y_mm": 5},
            "segments": [{"end": {"x_mm": 24, "y_mm": 8}}, {"end": {"x_mm": 9, "y_mm": 18}}]})
        args.update(shape_id=triangle["shape_id"], revision=triangle["revision"])
        expected = [(5, 5), (24, 8), (9, 18)]
        for axis in ("horizontal", "vertical", "both"):
            result = self.s.execute("mirror_shape", {**args, "axis": axis})
            args["revision"] = result["revision"]
            expected = [(29-x if axis in ("horizontal", "both") else x,
                         23-y if axis in ("vertical", "both") else y) for x, y in expected]
            nodes = self.s.execute("inspect_nodes", args)["nodes"]
            self.assertEqual(sorted(expected), sorted((round(n["x_mm"], 2), round(n["y_mm"], 2)) for n in nodes))

    def test_changed_context(self):
        one, two = [self.s.execute("create_document", dict(width_mm=60, height_mm=50)) for _ in range(2)]
        args = dict(doc_id=one["doc_id"], revision=0, x_mm=1, y_mm=2, width_mm=5, height_mm=6)
        with self.assertRaisesRegex(Fault, "switched"):
            self.s.execute("create_rectangle", args)
        d = self.s.documents[one["doc_id"]].doc
        self.assertEqual(self.s.draw.app.ActivePage.Shapes.Count, 0)
        d.Activate()
        d.ActiveLayer.CreateRectangle2(2, 2, 3, 3)
        with self.assertRaisesRegex(Fault, "edited"):
            self.s.execute("create_rectangle", args)
        d.Dirty = False
        d.Close()
        self.closed.add(one["doc_id"])
        with self.assertRaises(Fault):
            self.s.execute("create_rectangle", args)
        self.assertEqual(self.s.draw.app.ActivePage.Shapes.Count, 0)
