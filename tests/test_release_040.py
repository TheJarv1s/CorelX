import tempfile
from concurrent.futures import TimeoutError
import unittest
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import Mock

from corelx.assets import Assets, closed_cdr, declared_fonts
from corelx.draw import Draw, verify_profiles
from corelx.tree import inert_marker
from corelx.model import Fault, validate
from corelx.worker import Worker
from corelx.sheet import alphabetical, grid_plan, group_positions, rotated_box


DOC = {"doc_id": "a" * 32, "revision": 0}
MIME = "application/x-vnd.corel.zcf.draw.document+zip"


class CdrApprovalTests(unittest.TestCase):
    def test_operator_grant_and_package_guards(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "approved.cdr"
            for extra, code in [(None, None), ("content/vbaProject.bin", "TEMPLATE_FORMAT"),
                                ("../drawing", "TEMPLATE_FORMAT")]:
                with ZipFile(source, "w") as package:
                    package.writestr("mimetype", MIME)
                    package.writestr("content/root.dat", b"fixture")
                    if extra:
                        package.writestr(extra, b"fixture")
                if code:
                    with self.assertRaises(Fault) as failed:
                        closed_cdr(source)
                    self.assertEqual(failed.exception.code, code)
                else:
                    self.assertEqual(Assets(source).open_cdr["local-cdr"], source)
                    self.assertEqual(closed_cdr(source), source.read_bytes())

    def test_tool_accepts_id_only(self):
        for args in ({"asset": "../original.cdr"}, {"asset": "local-cdr", "path": "original.cdr"}):
            with self.assertRaises(Fault):
                validate("open_template_copy", args, True)


class SheetPlanTests(unittest.TestCase):
    def test_rotated_trim_grid_with_empty_slot_and_next_sheet(self):
        data = validate("impose_grid", {**DOC, "rows": 1, "columns": 2, "width_mm": 84,
                        "height_mm": 60, "margin_x_mm": 5, "margin_y_mm": 5, "gap_x_mm": 4,
                        "slots": [{"page": 2, "rotation_deg": 90}, None, {"page": 1}]}, True)
        plan = grid_plan(data, {1: (32, 30), 2: (42, 30)})
        self.assertEqual([len(sheet) for sheet in plan], [1, 1])
        self.assertEqual(plan[0][0][2], (7.5, 9.0, 30, 42))
        self.assertEqual(plan[1][0][2], (6.5, 15, 32, 30))
        with self.assertRaisesRegex(Fault, "100%"):
            grid_plan(data, {1: (36, 30), 2: (42, 30)})
        with self.assertRaisesRegex(Fault, "does not exist"):
            grid_plan(data, {1: (32, 30)})

    def test_offset_art_rotates_around_its_page(self):
        self.assertEqual(rotated_box(3, 5, 2, 4, 30, 20, 90), (5, 25, 4, 2))
        self.assertEqual(rotated_box(3, 5, 2, 4, 30, 20, 270), (11, 3, 4, 2))

    def test_unicode_collation_and_variable_cell_sizes(self):
        names = ["Яма", "ёлка", " Бор ", "Ель", "аист", "Е\u0308ж"]
        self.assertEqual(sorted(names, key=alphabetical), ["аист", " Бор ", "Ель", "Е\u0308ж", "ёлка", "Яма"])
        self.assertEqual(group_positions([(2, 3), (1, 4), (5, 3)], 2, 1, 2, 2, 3),
                         [(1, 2), (8, 2), (1, 9)])


class SheetWorkerTests(unittest.TestCase):
    def test_running_sheet_request_waits_for_real_result(self):
        for op in ("open_template_copy", "impose_grid", "sort_named_groups", "save_as", "publish_pdf", "document_tree"):
            with self.subTest(op=op):
                worker = Worker.__new__(Worker)
                worker.timeout = 1
                future = Mock()
                future.cancel.return_value = False
                future.result.side_effect = [TimeoutError, {"revision": 1}]
                worker.submit = Mock(return_value=future)
                worker.stop = Mock()
                self.assertEqual(worker.call(op, {}), {"ok": True, "data": {"revision": 1}})
                self.assertEqual(future.result.call_count, 2)
                worker.stop.assert_not_called()


    def test_expired_queued_save_never_starts(self):
        worker = Worker.__new__(Worker)
        worker.timeout = 1
        future = Mock()
        future.cancel.return_value = True
        future.result.side_effect = TimeoutError
        worker.submit = Mock(return_value=future)
        worker.stop = Mock()
        result = worker.call("save_as", {})
        self.assertEqual(result["error"]["code"], "TIMEOUT")
        self.assertIn("cancelled", result["error"]["message"])
        worker.stop.assert_not_called()


class RealCdrRegressions(unittest.TestCase):
    def test_native_baseline_accepts_only_observed_complete_snapshots(self):
        baseline = (1, "layer", 1, ("RGB", "CMYK"), frozenset({b"first", b"second"}))
        observed = (*baseline[:-1], frozenset({b"second"}))
        self.assertTrue(Draw.matches_snapshot(baseline, observed))
        self.assertFalse(Draw.matches_snapshot(baseline, (*baseline[:-1], frozenset({b"changed"}))))
        self.assertFalse(Draw.matches_snapshot(baseline, (2, *observed[1:])))
        self.assertFalse(Draw.matches_snapshot(baseline, (*baseline[:-1], frozenset())))

    def test_recursive_search_missing_objects_requires_full_page_verification(self):
        shapes = Mock(Count=442)
        shapes.FindShapes.return_value.Count = 70
        doc = Mock()
        doc.Pages.Count = 1
        doc.Pages.Item.return_value.Shapes = shapes
        self.assertFalse(Draw.large(doc))

    def test_nested_group_count_selects_native_verification(self):
        shapes = Mock(Count=18)
        shapes.FindShapes.return_value.Count = 386
        doc = Mock()
        doc.Pages.Count = 1
        doc.Pages.Item.return_value.Shapes = shapes
        self.assertTrue(Draw.large(doc))
        shapes.FindShapes.assert_called_once_with("", 0, True)

    def test_profile_verification_rejects_changed_cmyk(self):
        doc = Mock()
        doc.ColorContext.RGBColorProfile = "RGB"
        doc.ColorContext.CMYKColorProfile = "SWOP"
        verify_profiles(doc, ("RGB", "SWOP"))
        with self.assertRaisesRegex(Fault, "CMYK"):
            verify_profiles(doc, ("RGB", "ISO"))

    def test_native_copy_guards_target_and_active_document(self):
        doc = Mock(FullFileName="", Dirty=False)
        draw = Draw.__new__(Draw)
        draw.app = Mock(ActiveDocument=doc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "copy.cdr"
            path.touch()
            with self.assertRaises(Fault):
                draw.save_scratch_copy(doc, path)
            doc.SaveAsCopy.assert_not_called()
            doc.SaveAsCopy.side_effect = lambda *_: setattr(draw.app, "ActiveDocument", Mock())
            with self.assertRaisesRegex(Fault, "changed the working document"):
                draw.save_scratch_copy(doc, path.with_name("new.cdr"))

    def test_new_sheet_uses_clone_for_native_snapshots(self):
        draw = Draw.__new__(Draw)
        doc = Mock()
        draw.created = [doc]
        draw.save_clone = Mock()
        draw.save_scratch_copy = Mock()
        path = Path("snapshot.cdr")
        draw.save_native(doc, path)
        draw.save_clone.assert_called_once_with(doc, path)
        draw.save_scratch_copy.assert_not_called()
        imported = Mock()
        draw.save_native(imported, path)
        draw.save_scratch_copy.assert_called_once_with(imported, path)

    def test_copy_fallback_is_limited_to_detached_owned_document(self):
        doc = Mock(FullFileName="", Dirty=False)
        doc.ColorContext.RGBColorProfile = "RGB"
        doc.ColorContext.CMYKColorProfile = "SWOP"
        draw = Draw.__new__(Draw)
        draw.created = []
        draw.app = Mock(ActiveDocument=doc)
        failure = RuntimeError()
        failure.excepinfo = (0, None, None, None, 0, -2147467259)
        doc.Clone.side_effect = failure
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "copy.cdr"
            draw.save_clone(doc, path)
            options = doc.SaveAsCopy.call_args.args[1]
            self.assertTrue(options.EmbedICCProfile)
            self.assertFalse(options.EmbedVBAProject)
            self.assertFalse(options.Overwrite)
            doc.FullFileName = "original.cdr"
            with self.assertRaisesRegex(Fault, "Document.Clone failed"):
                draw.save_clone(doc, path)
            doc.SaveAsCopy.assert_called_once()

    def test_inert_marker_rejects_printable_or_nontrivial_objects(self):
        marker = Mock(SizeWidth=.0004, SizeHeight=.0004, Name="", Locked=False, PowerClip=None)
        marker.Effects.Count = marker.Fill.Type = marker.Outline.Type = 0
        self.assertTrue(inert_marker(marker))
        marker.Outline.Type = 1
        self.assertFalse(inert_marker(marker))
        marker.Outline.Type = 0
        marker.SizeWidth = 1
        self.assertFalse(inert_marker(marker))

    def test_legacy_requires_opt_in_and_matching_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.cdr"
            raw = b"RIFF" + (8).to_bytes(4, "little") + b"CDRCvrsn"
            path.write_bytes(raw)
            with self.assertRaisesRegex(Fault, "Legacy RIFF"):
                closed_cdr(path)
            self.assertEqual(closed_cdr(path, allow_legacy=True), raw)
            path.write_bytes(raw + b"extra")
            with self.assertRaisesRegex(Fault, "size mismatch"):
                closed_cdr(path, allow_legacy=True)

    def test_declared_font_list_loaded_before_com_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.cdr"
            with ZipFile(path, "w") as package:
                package.writestr("mimetype", MIME)
                package.writestr("content/root.dat", b"fixture")
                package.writestr("META-INF/metadata.xml", '<root xmlns="urn:a"><FontsUsed><li>Arial</li></FontsUsed></root>')
            self.assertEqual(declared_fonts(closed_cdr(path)), {"Arial"})
