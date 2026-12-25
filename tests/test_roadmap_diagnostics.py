"""Behavioral tests for the owned-document diagnostic contracts."""
from types import SimpleNamespace as NS
import unittest

from pydantic import ValidationError

from corelx import diagnostics as d
from corelx.model import Fault

KEY = "a" * 32

class Collection:
    def __init__(self, *values):
        self.values = values
        self.Count = len(values)
    def Item(self, i):
        if not 1 <= i <= self.Count:
            raise IndexError(i)
        return self.values[i - 1]

def layer(name="art", **attrs):
    return NS(**(dict(Name=name, Master=False, IsSpecialLayer=False,
                      Visible=True, Printable=True, Editable=True,
                      Shapes=Collection()) | attrs))

def shape(sid, kind, l, x=10, y=10, w=10, h=10, **attrs):
    return NS(**(dict(StaticID=sid, Type=kind, Name=f"object-{sid}", Layer=l,
                      LeftX=x, TopY=100-y, SizeWidth=w, SizeHeight=h,
                      Visible=True, Locked=False, Shapes=Collection(), PowerClip=None)
                 | attrs))

def page(index, shapes=(), layers=(), native=None):
    if native is None:
        native = NS(Left=0, Top=0, Width=0, Height=0, IsEmpty=True)
    return NS(Index=index, Name=f"Page {index}", LeftX=0, TopY=100,
              SizeWidth=100, SizeHeight=100, Bleed=3, Layers=Collection(*layers),
              Shapes=Collection(*shapes),
              GetObjectsBoundingBox=lambda selected, nonprintable: native)

def ctx(*pages, master=()):
    return NS(doc=NS(Pages=Collection(*pages), MasterPage=page(0, layers=master)))

def call(name, doc, **kwargs):
    a = d.MODELS[name].model_validate({"doc_id": KEY, "revision": 0, **kwargs})
    return d.HANDLERS[name](doc, a)

class RoadmapDiagnostics(unittest.TestCase):
    def test_native_extents_signed_overflow_and_empty(self):
        p = page(1, native=NS(Left=-4, Top=102, Width=110, Height=105, IsEmpty=False))
        r = call("inspect_page_extents", ctx(p, page(2)))
        self.assertEqual(r["total"], 2)
        self.assertEqual(r["items"][0]["bounds_mm"], [-4, -2, 110, 105])
        self.assertEqual(r["items"][0]["outside_trim_mm"], dict(left=4, top=2, right=6, bottom=3))
        self.assertEqual(r["items"][0]["outside_bleed_mm"], dict(left=1, top=0, right=3, bottom=0))
        self.assertIsNone(r["items"][1]["bounds_mm"])
        self.assertEqual(call("inspect_page_extents", ctx(p, page(2)), offset=1, limit=1)["items"][0]["page"], 2)

    def test_extents_exclude_hidden_printable_layers_and_master_art(self):
        l_vis = layer("Layer 1", Visible=True, Printable=True)
        l_vis.Shapes = Collection(
            shape(1, 1, l_vis, x=-2, y=10, w=10, h=10),
            shape(2, 1, l_vis, x=95, y=10, w=10, h=10),
            shape(3, 1, l_vis, x=-30, y=10, w=10, h=10, Visible=False),
        )
        l_hid = layer("HiddenButPrintable", Visible=False, Printable=True)
        l_hid.Shapes = Collection(shape(4, 1, l_hid, x=140, y=10, w=10, h=10))
        l_np = layer("NonPrint", Visible=True, Printable=False)
        l_np.Shapes = Collection(shape(5, 1, l_np, x=10, y=110, w=10, h=10))
        l_master = layer("MasterArt", Master=True, Visible=True, Printable=True)
        l_master.Shapes = Collection(shape(6, 1, l_master, x=-50, y=-50, w=10, h=10))
        p1 = page(1, layers=[l_vis, l_hid, l_np, l_master])
        p2 = page(2, layers=[layer("Layer 1"), l_master])
        r_print = call("inspect_page_extents", ctx(p1, p2), include_nonprintable=False)["items"]
        self.assertEqual(r_print[0]["bounds_mm"], [-2, 10, 107, 10])
        self.assertEqual(r_print[0]["outside_trim_mm"], dict(left=2, top=0, right=5, bottom=0))
        self.assertEqual(r_print[0]["outside_bleed_mm"], dict(left=0, top=0, right=2, bottom=0))
        self.assertIsNone(r_print[1]["bounds_mm"])
        r_all = call("inspect_page_extents", ctx(p1, p2), include_nonprintable=True)["items"]
        self.assertEqual(r_all[0]["bounds_mm"], [-30, 10, 180, 110])
        self.assertIsNone(r_all[1]["bounds_mm"])

    def test_layers_distinguish_master_local_and_lock(self):
        local = layer(Visible=False, Editable=False, Printable=True)
        master = layer("master", Master=True)
        doc = ctx(page(1, layers=[local]), master=[master])
        data = call("inspect_layers", doc)["items"]
        self.assertEqual([(r["page"], r["name"], r["master"]) for r in data], [(1,"art",False),(0,"master",True)])
        self.assertEqual((data[0]["visible"],data[0]["printable"],data[0]["locked"]),(False,True,True))

    def test_text_chains_terminal_overflow_has_exact_shape_id(self):
        l=layer(); a=shape(7,6,l); b=shape(8,6,l)
        f1=NS(Index=1, Previous=None, FrameShape=a, Range=NS(Length=3))
        f2=NS(Index=2, Next=None, FrameShape=b, Range=NS(Length=2), Previous=f1)
        f1.Next=f2
        for s,f in [(a,f1),(b,f2)]:
            s.Page=NS(Index=1)
            s.Text=NS(IsArtisticText=False, Overflow=True, Frame=f, Frames=Collection(f1,f2), Story=NS(Length=9))
        r=call("inspect_text_flow",ctx(page(1,[a,b])))
        self.assertEqual(r["items"][0]["next"], {"page":1,"shape_id":8})
        self.assertEqual(r["items"][1]["previous"], {"page":1,"shape_id":7})
        self.assertEqual([x["shape_id"] for x in r["overflow_frames"]], [8])
        self.assertTrue(r["items"][0]["story_overflow"])
        self.assertFalse(r["items"][0]["overflow"])

    def test_nested_powerclips_and_bounds(self):
        l=layer(); leaf=shape(3,3,l,x=7,y=8,w=1,h=2)
        nested=shape(2,1,l,x=5,y=6,w=10,h=20,PowerClip=NS(Shapes=Collection(leaf),ContentsLocked=True))
        outer=shape(1,1,l,PowerClip=NS(Shapes=Collection(nested),ContentsLocked=False))
        r=call("inspect_powerclips",ctx(page(1,[outer])))["items"]
        self.assertEqual([x["shape_id"] for x in r],[1,2])
        self.assertEqual(r[0]["content_bounds_mm"],[5,6,10,20])
        self.assertEqual(r[1]["parent_id"],1)
        self.assertTrue(r[1]["contents_locked"])
        self.assertEqual(r[1]["children"][0]["shape_id"],3)

    def test_color_usage_native_rgb_and_spot_tint(self):
        l=layer()
        rgb=NS(Type=5,IsSpot=False,RGBRed=10,RGBGreen=20,RGBBlue=30)
        spot=NS(Type=1,IsSpot=True,SpotColorName="Spot A",SpotColorID=9,Tint=70)
        s=shape(7,3,l,GetColors=lambda n: (rgb,spot))
        report=call("inspect_color_usage",ctx(page(1,[s])))["items"][0]
        self.assertEqual(report["shape_id"],7)
        self.assertEqual(report["colors"][0]["components"],dict(r=10,g=20,b=30))
        self.assertEqual(report["colors"][1]["spot_name"],"Spot A")
        self.assertEqual(report["colors"][1]["tint_percent"],70)
        self.assertTrue(report["colors"][1]["spot"])

    def test_bitmaps_embedded_and_linked_not_opened(self):
        l=layer()
        a=shape(1,5,l,Bitmap=NS(ExternallyLinked=False,SizeWidth=200,SizeHeight=100,ResolutionX=100,ResolutionY=400,Mode=4))
        b=shape(2,5,l,Bitmap=NS(ExternallyLinked=True,LinkFileName="never-read.png",SizeWidth=600,SizeHeight=600,ResolutionX=300,ResolutionY=300,Mode=4))
        rows=call("inspect_bitmap_links",ctx(page(1,[a,b])),minimum_dpi=300)["items"]
        self.assertEqual(rows[0]["pixels"],[200,100])
        self.assertTrue(rows[0]["below_minimum_dpi"])
        self.assertIsNone(rows[0]["link_name"])
        self.assertEqual(rows[1]["link_name"],"never-read.png")
        self.assertTrue(rows[1]["externally_linked"])

    def test_curve_native_length_closed_area_vs_open_direction(self):
        l=layer()
        subs=Collection(NS(Closed=True,Length=40,Area=100,IsClockwise=True,Nodes=Collection(1,2,3,4)),
                        NS(Closed=False,Length=11,Nodes=Collection(1,2)))
        s=shape(2,3,l,Curve=NS(Closed=False,Length=51,SubPaths=subs))
        r=call("inspect_curve_metrics",ctx(page(1,[s])),shape_id=2,page=1)["items"][0]
        self.assertEqual(r["length_mm"],51)
        self.assertIsNone(r["area_mm2"])
        self.assertEqual(r["subpaths"][0]["area_mm2"],100)
        self.assertEqual(r["subpaths"][0]["clockwise"],True)
        self.assertIsNone(r["subpaths"][1]["clockwise"])
        self.assertIsNone(r["subpaths"][1]["area_mm2"])
        with self.assertRaises(Fault): call("inspect_curve_metrics",ctx(page(1,[s])),shape_id=9)

    def test_find_rules_are_intersection_and_respect_ancestors_and_pagination(self):
        art=layer()
        nested=shape(2,3,art,w=12,h=8)
        group=shape(1,7,art,Locked=True,Visible=False,Shapes=Collection(nested))
        plain=shape(3,3,art,w=14,h=8)
        doc=ctx(page(1,[group,plain]))
        r=call("find_shapes_by_rules",doc,kinds=[3],min_width_mm=11,max_height_mm=9,visible=False,locked=True)
        self.assertEqual([row["shape_id"] for row in r["items"]],[2])
        self.assertEqual(call("find_shapes_by_rules",doc,kinds=[3],recursive=False)["total"],1)
        r=call("find_shapes_by_rules",doc,kinds=[3],offset=1,limit=1)
        self.assertEqual((r["total"],r["items"][0]["shape_id"]),(2,3))

    def test_invalid_args_and_missing_page(self):
        base=dict(doc_id=KEY,revision=0)
        for kwargs in (dict(min_width_mm=10,max_width_mm=2),dict(limit=0),dict(kinds=[3,3]),dict(page=0),dict(extra="reject")):
            with self.assertRaises(ValidationError):
                d.MODELS["find_shapes_by_rules"].model_validate(base | kwargs)
        with self.assertRaises(Fault) as e:
            call("inspect_layers",ctx(page(1)),page=2)
        self.assertEqual(e.exception.code,"NOT_FOUND")

if __name__ == "__main__":
    unittest.main()
