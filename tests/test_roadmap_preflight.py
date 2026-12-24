"""Offline contract tests for optional detailed preflight."""
import unittest
from types import SimpleNamespace as NS
from corelx.model import Fault, validate
from corelx.preflight_details import side_overflows, detail_report

D = {"doc_id": "a"*32, "revision":0, "minimum_dpi":150}

class Collection:
    def __init__(self, rows):
        self.rows=rows
        self.Count=len(rows)
    def Item(self, n):
        return self.rows[n-1]

def shape(sid, box, **extras):
    x,y,w,h=box
    return NS(StaticID=sid, Type=1, LeftX=x, TopY=100-y, SizeWidth=w, SizeHeight=h,
              Locked=False, Visible=extras.pop('visible',True), **extras)

def layer(name, shapes, visible=True, printable=True):
    return NS(Name=name, Master=False, IsSpecialLayer=False, Visible=visible, Printable=printable,
              Editable=True, Shapes=Collection(shapes))

class DetailPreflight(unittest.TestCase):
    def test_strict_opt_in(self):
        self.assertFalse(validate("preflight_document", D, False).detailed)
        a=validate("preflight_document",{**D,"detailed":True,"bleed_mm":3,"detail_limit":2},False)
        self.assertEqual((a.bleed_mm,a.detail_limit),(3,2))
        for bad in [{"bleed_mm":-1},{"detail_limit":0},{"detailed":"true"}]:
            with self.assertRaises(Fault): validate("preflight_document",{**D,**bad},False)

    def test_side_overflow_respects_trim_and_bleed(self):
        self.assertEqual(side_overflows((-2,-4,105,107),100,100),
                         {"left":2,"top":4,"right":3,"bottom":3})
        self.assertEqual(side_overflows((-2,-4,105,107),100,100,3),
                         {"left":0,"top":1,"right":0,"bottom":0})
        self.assertEqual(side_overflows((0,0,100,100),100,100),dict.fromkeys(("left","top","right","bottom"),0))

    def test_details_count_without_hidden_art_and_limit_rows(self):
        p=NS(Index=1,Name="Sample",SizeWidth=100,SizeHeight=100,LeftX=0,TopY=100,
             Layers=Collection([layer("Print",[shape(1,(-2,3,5,4)),shape(2,(98,3,5,4)),shape(4,(-20,1,1,1),visible=False)]),
                                layer("Hidden",[shape(3,(-10,1,1,1))],False)]))
        doc=NS(Pages=Collection([p]),MasterPage=NS(Layers=Collection([])))
        out=detail_report(doc, 2, 1)
        self.assertEqual(out["pages"][0]["printable_top_level_count"],2)
        self.assertEqual(out["pages"][0]["outside_trim_count"],2)
        self.assertEqual(out["pages"][0]["outside_bleed_count"],1)
        self.assertEqual(out["outside_trim_total"],2)
        self.assertEqual(len(out["objects_outside_trim"]),1)
        self.assertTrue(out["truncated"])
        self.assertFalse(out["pages"][0]["layers"][1]["included_in_extents"])
