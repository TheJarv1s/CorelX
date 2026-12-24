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
        self.assertEqual(len(rows),90)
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
