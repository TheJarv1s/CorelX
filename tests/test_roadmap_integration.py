"""Registration, write quarantine and CLI compatibility for roadmap operations."""
import tempfile
import unittest
from unittest.mock import Mock, patch
from corelx.catalog import catalog
from corelx.model import Fault, DIAGNOSTIC_MODELS, CDR_EDIT_MODELS
from corelx.service import Service
from corelx.__main__ import batch_input

class RoadmapIntegration(unittest.TestCase):
    def test_registration_metadata_read_write(self):
        rows={r["name"]:r for r in catalog()}
        self.assertEqual(len(rows),114)
        self.assertEqual(len(DIAGNOSTIC_MODELS),8)
        self.assertEqual(len(CDR_EDIT_MODELS),8)
        for name in DIAGNOSTIC_MODELS:
            self.assertTrue(rows[name]["read_only"])
            self.assertFalse(rows[name]["inputSchema"]["additionalProperties"])
        for name in CDR_EDIT_MODELS:
            self.assertFalse(rows[name]["read_only"])
            self.assertFalse(rows[name]["inputSchema"]["additionalProperties"])

    def test_after_mutation_fault_keeps_document_blocked(self):
        with tempfile.TemporaryDirectory() as root:
            s=Service(factory=Mock(),root=root,write=True)
            data=s.execute("create_document",{"width_mm":50,"height_mm":50})
            a={"doc_id":data["doc_id"],"revision":0,"shape_id":1,"min_size_pt":6}
            with patch.dict("corelx.service.HANDLERS",{"fit_text_to_frame":Mock(side_effect=Fault("MUTATION_UNCERTAIN","post write"))}):
                with self.assertRaises(Fault) as failed:
                    s.execute("fit_text_to_frame",a)
                self.assertEqual(failed.exception.code,"MUTATION_UNCERTAIN")
                self.assertTrue(s.documents[data["doc_id"]].blocked)
                with self.assertRaises(Fault) as stale: s.execute("fit_text_to_frame",a)
                self.assertEqual(stale.exception.code,"STALE")

    def test_fit_frame_shape_alias_available_for_next_cli_step(self):
        create={"operation":"create_document","args":{"width_mm":80,"height_mm":50}}
        paragraph={"operation":"create_paragraph","args":{"doc_id":"@last","x_mm":1,"y_mm":1,
            "width_mm":30,"height_mm":10,"text":"Proof","font":"Arial","size_pt":14,
            "bold":False,"italic":False,"alignment":"left"}}
        fit={"operation":"fit_text_to_frame","args":{"doc_id":"@last","shape_id":"@last","min_size_pt":6}}
        inspect={"operation":"inspect_owned_shape","args":{"doc_id":"@last","shape_id":"@last"}}
        self.assertEqual(len(batch_input([create,paragraph,fit,inspect],True)),4)

    def test_target_switches_between_owned_documents_but_not_external_document(self):
        with tempfile.TemporaryDirectory() as root:
            doc_a, doc_b, doc_ext = Mock(_oleobj_="A"), Mock(_oleobj_="B"), Mock(_oleobj_="EXT")
            draw = Mock()
            draw.app.Documents.Count = 2
            draw.app.ActiveDocument = doc_b
            doc_a.Activate.side_effect = lambda: setattr(draw.app, "ActiveDocument", doc_a)
            def guard(doc, state, active=True):
                if active and draw.app.ActiveDocument._oleobj_ != doc._oleobj_:
                    raise Fault("CONTEXT", "Document was closed, switched, or edited.")
            draw.guard.side_effect = guard
            draw.create.side_effect = [doc_a, doc_b]
            s = Service(factory=Mock(return_value=draw), root=root, write=True)
            a = s.execute("create_document", {"width_mm": 50, "height_mm": 50})
            s.execute("create_document", {"width_mm": 60, "height_mm": 60})
            # Owned doc_b is active -> targeting owned doc_a safely activates doc_a.
            rec = s.target(Mock(doc_id=a["doc_id"], revision=0))
            self.assertIs(rec.doc, doc_a)
            doc_a.Activate.assert_called_once()
            # External unowned doc is active -> must still reject with CONTEXT.
            draw.app.ActiveDocument = doc_ext
            with self.assertRaises(Fault) as failed:
                s.target(Mock(doc_id=a["doc_id"], revision=0))
            self.assertEqual(failed.exception.code, "CONTEXT")
