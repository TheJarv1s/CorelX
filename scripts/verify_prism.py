"""Verify live PRISM effects on a reopened CDR copy and measure three independent renders."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from PIL import Image
from pypdf import PdfReader

from codex_six_check import ROOT, Storage, write_json
from corelx.draw import Draw, bounds, check_size, items, same
from corelx.editing import color_values
from corelx.model import Preview
from corelx.worker import Apartment
from verify_codex_six import digest
from verify_nova import identical
from verify_relay import render_svg


WORDS = "NORTH EAST SOUTH WEST DAWN DUSK".split()
CORNERS = [(93,14),(121,14),(129,32),(85,32)]


def rendered(im):
    im = im.convert("RGB")
    sx, sy = im.width/150, im.height/90

    def pixel(x,y):
        return im.getpixel((round(x*sx),round(y*sy)))

    def rows(x):
        crop = im.convert("L").crop((round(x*sx),round(53*sy),round((x+55)*sx),round(74*sy)))
        dark = [crop.crop((0,i,crop.width,i+1)).getextrema()[0]<140 for i in range(crop.height)]
        return [i for i,on in enumerate(dark) if on and (not i or not dark[i-1])]

    left, right = rows(11), rows(78)
    assert len(left)==len(right)==3 and max(abs(a-b) for a,b in zip(left,right))<=2, (left,right)
    teal = pixel(24,22)
    assert max(abs(a-b) for a,b in zip(teal,(28,132,120)))<18, teal
    shadow = pixel(56,24)
    assert all(50 < v < 185 for v in shadow) and shadow[2]>shadow[0], shadow
    assert min(pixel(64,24))>=248
    edge = [pixel(x,24)[0] for x in (58,59,60,61)]
    assert min(edge)<185 and max(edge)>245 and any(150<v<248 for v in edge), edge
    widths = []
    for y in (16,30):
        xs = [i for i in range(round(80*sx),round(135*sx))
              if max(abs(a-b) for a,b in zip(im.getpixel((i,round(y*sy))),(230,157,48)))<20]
        assert xs
        width=(max(xs)-min(xs)+1)/sx
        check_size([width],[28+16*(y-14)/18],.65)
        widths.append(round(width,2))
    return {"text_rows":[len(left),len(right)],"shadow_rgb":list(shadow),
            "feather_red_samples":edge,"trapezoid_widths_mm_at_y16_y30":widths}


def verify(root):
    root = root.resolve(strict=True)
    assert root.parent == ROOT/"test-output"
    records = [json.loads(v) for v in (root/"calls.jsonl").read_text("utf-8").splitlines()]
    ok = [c for c in records if c["server"]=="corelx" and c["result"].get("ok")]
    saved, = [c for c in ok if c["tool"]=="save_as" and c["args"]["stem"]=="prism"]
    calls = [c["tool"] for c in ok if c["result"]["data"].get("doc_id")==saved["args"]["doc_id"]]
    assert {"set_frame_columns","set_drop_shadow","set_envelope","export_svg","export_preview"}<=set(calls)
    cdr, = root.glob("run-*/prism.cdr")
    pdf,svg,png = [cdr.with_suffix(ext) for ext in (".pdf",".svg",".png")]
    page, = PdfReader(pdf).pages
    check_size([float(v)*25.4/72 for v in (page.mediabox.width,page.mediabox.height)], [150,90])
    xml = ET.parse(svg).getroot()
    assert (xml.get("width"),xml.get("height"))==("150mm","90mm")
    shadow_image, = xml.findall(".//{*}image")
    reference = shadow_image.get("{http://www.w3.org/1999/xlink}href", shadow_image.get("href",""))
    assert reference.startswith("data:image/png;base64,") and len(xml.findall(".//{*}polygon")) == 1
    svg_nodes = xml.findall(".//{*}text")
    svg_scale = 150/float(xml.get("viewBox").split()[2])
    svg_x = {"".join(n.itertext()).strip():float(n.get("x"))*svg_scale for n in svg_nodes}
    pdf_x = {}

    def position(text, cm, tm, font, size):
        if text.strip() in WORDS:
            pdf_x[text.strip()] = (tm[4]*cm[0]+tm[5]*cm[2]+cm[4])*25.4/72

    for txt in (page.extract_text(visitor_text=position), "".join("".join(n.itertext()) for n in svg_nodes)):
        compact=re.sub(r"\s","",txt)
        assert all(compact.count(w)==1 for w in ["PRISM",*WORDS]), repr(txt)
    for positions in (svg_x,pdf_x):
        check_size([positions[w] for w in WORDS],[12]*3+[79]*3,.1)
    with Apartment(), TemporaryDirectory(dir=root) as tmp:
        folder=Path(tmp)
        private=folder/"check.cdr"
        shutil.copyfile(cdr,private)
        dr=Draw("activate")
        before=items(dr.app.Documents)
        doc=dr.app.OpenDocumentAsCopy(str(private),dr.app.CreateStructOpenOptions())
        assert not doc.FullFileName and not any(same(doc,d) for d in before)
        try:
            doc.Unit=3
            p,=items(doc.Pages)
            check_size([p.SizeWidth,p.SizeHeight],[150,90])
            shapes=items(p.Shapes)
            assert sorted(s.Type for s in shapes)==[1,1,6,6,16]
            head,=[s for s in shapes if s.Type==6 and s.Text.IsArtisticText]
            assert head.Text.Story.Text=="PRISM" and head.Text.Story.Size==16 and head.Text.Story.Bold
            para,=[s for s in shapes if s.Type==6 and not s.Text.IsArtisticText]
            f=para.Text.Frame
            check_size(bounds(p,para),[12,54,126,17])
            assert para.Text.Frames.Count==1 and f.ColumnCount==2 and not para.Text.Overflow
            assert para.Text.Story.Text.split()==WORDS
            check_size([f.ColumnWidth(1),f.ColumnWidth(2),f.ColumnGutter(1)],[59,59,8])
            src,mark=sorted([s for s in shapes if s.Type==1],key=lambda s:s.LeftX)
            assert src.Effects.Count==mark.Effects.Count==1
            assert src.Effects.Item(1).Type==5 and mark.Effects.Item(1).Type==2
            ds=src.Effects.Item(1).DropShadow
            assert (ds.Type,ds.Opacity,ds.Feather)==(0,65,6)
            check_size([ds.OffsetX,ds.OffsetY],[5,-4])
            assert color_values(ds.Color)==dict(r=32,g=46,b=64)
            assert ds.ShadowGroup.StaticID==next(s.StaticID for s in shapes if s.Type==16)
            env=mark.Effects.Item(1).Envelope
            assert env.Mode==2 and env.KeepLines
            for curve in (env.Container,mark.DisplayCurve):
                points=sorted((n.PositionX-p.LeftX,p.TopY-n.PositionY) for n in items(curve.Nodes))
                assert len(points)==4
                for actual,expected in zip(points,sorted(CORNERS)):
                    check_size(actual,expected)
            def preview(stem):
                return dr.output(doc,Storage(folder),"export_preview",Preview(doc_id="0"*32,revision=0,stem=stem,dpi=144))["path"]
            px=identical(png,preview("reopened"))
            check_size(px,[150*144/25.4,90*144/25.4],1)
            # Native edits on the disposable reopened copy. Check that the generated artwork responds.
            f.SetColumns(1,True,(126.,))
            ds.SetOffset(-5,-4)
            cv=doc.CreateCurve()
            sub=cv.CreateSubPath(p.LeftX+85,p.TopY-14)
            for x,y in [(129,14),(129,32),(85,32)]:
                sub.AppendLineSegment(p.LeftX+x,p.TopY-y)
            sub.Closed=True
            env.CopyFromCurve(cv,2,True,0)
            assert f.ColumnCount==1 and para.Text.Overflow and src.Effects.Count==mark.Effects.Count==1
            with Image.open(preview("edited")) as edited:
                def at(x,y):
                    return edited.convert("RGB").getpixel((round(x*px[0]/150),round(y*px[1]/90)))
                assert min(at(56,24))>245 and max(at(11,24))<185 and at(86,15)[0]>200 and at(86,15)[2]<100
        finally:
            doc.Dirty=False
            doc.Close()
        assert dr.app.Documents.Count==len(before)
        subprocess.run(["pdftoppm","-singlefile","-r","144","-png",str(pdf),str(folder/"pdf")],check=True)
        with Image.open(png) as bitmap, Image.open(folder/"pdf.png") as pdf_bitmap:
            renders={k:rendered(im) for k,im in [("png",bitmap),("pdf",pdf_bitmap),("svg",render_svg(svg,folder))]}
    report={"files":{v.name:{"path":str(v),"sha256":digest(v)} for v in (cdr,pdf,svg,png)},
            "calls":calls,"column_widths_mm":[59,59],"gutter_mm":8,"words_by_column":[WORDS[:3],WORDS[3:]],
            "native_shadow":{"offset_right_down_mm":[5,4],"opacity":65,"feather":6},"envelope_mm":CORNERS,
            "reopened_effects_editable":True,"png_matches_reopened_cdr":True,"pixels":px,"renders":renders}
    out=root/"verified.json"
    if out.exists():
        assert json.loads(out.read_text("utf-8"))==json.loads(json.dumps(report))
    else:
        write_json(out,report)
    print("verified",out,renders)


if __name__=="__main__":
    verify(Path(sys.argv[1]))
