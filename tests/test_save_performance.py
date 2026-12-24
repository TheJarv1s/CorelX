"""Regression tests for the full-tree CDR save path."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, PropertyMock

from corelx.draw import Draw
from corelx.model import Fault
from corelx.service import Service, TestDocument
from corelx.storage import Storage


TREE = (("Page 1", 100.0, 100.0, ("Layer 1",),
         ((7, 3, None, "page", "Layer 1", "", 4.0, 5.0, 10.0, 10.0),)),)
STATE = (1, "Layer 1", 1, ("RGB", "CMYK"), TREE)


class SavePerformanceTests(unittest.TestCase):
    def make_draw(self, directory):
        draw = Draw.__new__(Draw)
        doc = Mock()
        doc.ActivePage.SizeWidth = doc.ActivePage.SizeHeight = 100.0
        doc.ColorContext.RGBColorProfile = "RGB"
        doc.ColorContext.CMYKColorProfile = "CMYK"
        doc._oleobj_ = object()
        copy = Mock()
        copy._oleobj_ = object()
        copy.ColorContext.RGBColorProfile = "RGB"
        copy.ColorContext.CMYKColorProfile = "CMYK"
        copy.Pages.Count = 1

        def open_copy(path):
            copy.FullFileName = path
            return copy

        draw.app = Mock()
        draw.app.OpenDocument.side_effect = open_copy
        draw.large = Mock(return_value=False)
        draw.save_clone = Mock(side_effect=lambda _, p: p.write_bytes(b"cdr"))
        draw.page_state = Mock(return_value=TREE)
        draw.guard = Mock()
        return draw, doc, copy, Storage(directory)

    def test_save_uses_guarded_baseline_and_checks_copy_and_original_before_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            draw, doc, copy, storage = self.make_draw(directory)
            dst = Path(directory) / "sheet.cdr"
            draw.guard.side_effect = lambda *_: self.assertFalse(dst.exists())
            result = draw.output(doc, storage, "save_as", SimpleNamespace(stem="sheet"), state=STATE)
            self.assertTrue(result["reopened"])
            self.assertTrue(dst.is_file())
            draw.page_state.assert_called_once_with(copy)
            draw.guard.assert_called_once_with(doc, STATE)
            copy.Close.assert_called_once()

    def test_changed_original_during_save_is_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            draw, doc, copy, storage = self.make_draw(directory)
            draw.guard.side_effect = Fault("CONTEXT", "Document changed")
            with self.assertRaisesRegex(Fault, "Document changed"):
                draw.output(doc, storage, "save_as", SimpleNamespace(stem="sheet"), state=STATE)
            self.assertFalse((Path(directory) / "sheet.cdr").exists())
            copy.Close.assert_called_once()

    def test_changed_reopened_geometry_still_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            draw, doc, copy, storage = self.make_draw(directory)
            page = TREE[0]
            row = page[4][0]
            different = ((page[0], page[1], page[2], page[3], (row[:-1] + (20.0,),)),)
            draw.page_state.side_effect = lambda d: different if d is copy else TREE
            with self.assertRaises(Fault):
                draw.output(doc, storage, "save_as", SimpleNamespace(stem="sheet"), state=STATE)
            self.assertFalse((Path(directory) / "sheet.cdr").exists())
            copy.Close.assert_called_once()

    def test_service_keeps_verified_baseline_after_full_tree_save(self):
        with tempfile.TemporaryDirectory() as directory:
            service = Service(write=True, root=directory)
            service.adapter = Mock()
            service.adapter.output.return_value = {"path": str(Path(directory) / "sheet.cdr"),
                                                  "sha256": "a" * 64}
            record = TestDocument(Mock(), STATE, Storage(directory))
            result = service.change(record, "save_as",
                                    SimpleNamespace(doc_id="a" * 32, revision=0, stem="sheet"))
            self.assertEqual(result["revision"], 1)
            self.assertIs(record.state, STATE)
            self.assertFalse(record.blocked)
            service.adapter.baseline.assert_not_called()

    def test_native_fingerprint_save_keeps_existing_baseline_transition(self):
        with tempfile.TemporaryDirectory() as directory:
            service = Service(write=True, root=directory)
            service.adapter = Mock()
            service.adapter.output.return_value = {"path": str(Path(directory) / "sheet.cdr"),
                                                  "sha256": "a" * 64}
            native = STATE[:-1] + (frozenset({b"verified"}),)
            service.adapter.baseline.return_value = native
            record = TestDocument(Mock(), native, Storage(directory))
            service.change(record, "save_as", SimpleNamespace(doc_id="a" * 32, revision=0, stem="sheet"))
            service.adapter.baseline.assert_called_once_with(record.doc)
            self.assertFalse(record.blocked)

    def test_full_tree_raw_dispatch_preserves_rows_and_caches_interface_ids(self):
        draw = Draw.__new__(Draw)
        doc = Mock(Unit=3)
        doc.Pages.Count = 1
        page = doc.Pages.Item.return_value
        page.Layers.Count = 1
        page.Layers.Item.return_value.Name = "Layer 1"
        page.Name, page.SizeWidth, page.SizeHeight = "Page 1", 100.0, 100.0
        page.LeftX, page.TopY = 2.0, 110.0

        def dispatch(values):
            obj = Mock()
            obj.GetIDsOfNames.side_effect = lambda name: name

            def invoke(name, lcid, flags, result, *args):
                self.assertEqual((lcid, flags, result), (0, 2, True))
                value = values[name]
                return value(*args) if callable(value) and name == "Item" else value

            obj.Invoke.side_effect = invoke
            return obj

        layer = dispatch({"Name": "Layer 1"})

        def shape(i, kind=3, group=None, clip=None):
            data = {"StaticID": i, "Type": kind, "Layer": layer, "Name": "",
                    "LeftX": 6.0 + i, "TopY": 105.0, "SizeWidth": 10.0, "SizeHeight": 10.0,
                    "Shapes": group, "PowerClip": clip}
            return dispatch(data)

        def collection(items):
            return dispatch({"Count": len(items), "Item": lambda i: items[i-1]})

        grouped = shape(2)
        clipped = shape(3)
        group = shape(1, kind=7, group=collection([grouped]),
                      clip=dispatch({"Shapes": collection([clipped])}))
        plain = shape(4)
        top = collection([group, plain])
        page.Shapes._oleobj_ = top
        tree = draw.page_state(doc)
        expected = (("Page 1", 100.0, 100.0, ("Layer 1",),
                      ((1,7,None,"page","Layer 1","",5.0,5.0,10.0,10.0),
                       (2,3,1,"group","Layer 1","",6.0,5.0,10.0,10.0),
                       (3,3,1,"clip","Layer 1","",7.0,5.0,10.0,10.0),
                       (4,3,None,"page","Layer 1","",8.0,5.0,10.0,10.0))),)
        self.assertEqual(tree, expected)
        self.assertEqual(top.Invoke.call_count, 3)
        top.GetIDsOfNames.assert_any_call("Count")
        top.GetIDsOfNames.assert_any_call("Item")
        layer.GetIDsOfNames.assert_called_once_with("Name")
        self.assertEqual(layer.Invoke.call_count, 4)
        # PowerClip is first looked up on the group member because walk visits
        # group children before checking the parent clip. Each property is
        # still resolved only once across the stable IVGShape interface.
        lookups = [call.args[0] for obj in (group, grouped, clipped, plain)
                   for call in obj.GetIDsOfNames.call_args_list]
        self.assertCountEqual(lookups, ("StaticID", "Type", "Layer", "LeftX", "TopY",
                                       "SizeWidth", "SizeHeight", "Name", "Shapes", "PowerClip"))

    def test_raw_tree_retains_page_shape_budget(self):
        draw = Draw.__new__(Draw)
        doc = Mock(Unit=3)
        doc.Pages.Count = 1
        page = doc.Pages.Item.return_value
        page.Layers.Count = 1
        page.Shapes.Count = 5001
        page.Shapes._oleobj_.GetIDsOfNames.return_value = 1
        page.Shapes._oleobj_.Invoke.return_value = 5001
        with self.assertRaisesRegex(Fault, "shape or nesting"):
            draw.page_state(doc)

    def test_guard_detects_external_edit_during_snapshot(self):
        draw = Draw.__new__(Draw)
        doc = Mock()
        doc._oleobj_ = object()
        type(doc).Dirty = PropertyMock(side_effect=[False, True])
        draw.app = Mock(ActiveDocument=doc)
        draw.app.Documents.Count = 1
        draw.snapshot = Mock(return_value=STATE)
        with self.assertRaisesRegex(Fault, "edited"):
            draw.guard(doc, STATE)