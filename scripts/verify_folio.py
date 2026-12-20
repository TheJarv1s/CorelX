"""Verify the delivered FOLIO files, including actual story flow and rendered columns."""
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


WORDS = "ALPHA BRAVO CHARLIE DELTA ECHO FOXTROT".split()
PALETTE = [(0,(18,44,90)), (30,(22,159,147)), (70,(245,188,61)), (100,(196,67,48))]


def rendered_rows(im, left, right):
    gray = im.convert("L")
    crop = gray.crop((round(left*im.width/150), round(34*im.height/90),
                      round(right*im.width/150), round(72*im.height/90)))
    rows = [crop.crop((0,y,crop.width,y+1)).getextrema()[0] < 128 for y in range(crop.height)]
    return sum(on and (not i or not rows[i-1]) for i,on in enumerate(rows))


def check_render(im, tracked_width):
    im = im.convert("RGB")
    title = im.convert("L").crop((0,0,im.width,round(25*im.height/90))).point(lambda v: 255 if v<180 else 0)
    left, _, right, _ = title.getbbox()
    check_size([(right-left)*150/im.width], [tracked_width], .4)
    rows = [rendered_rows(im,9,71), rendered_rows(im,81,141)]
    assert rows == [2,4], rows
    for pos, color in PALETTE:
        fraction = min(.995, max(.005, pos/100))
        actual = im.getpixel((round((10+130*fraction)*im.width/150),round(79*im.height/90)))
        assert max(abs(a-b) for a,b in zip(actual,color)) <= 18, (pos, actual, color)


def verify(root):
    root = root.resolve(strict=True)
    assert root.parent == ROOT/"test-output"
    records = [json.loads(line) for line in (root/"calls.jsonl").read_text("utf-8").splitlines()]
    ok = [r for r in records if r["server"]=="corelx" and r["result"].get("ok")]
    saved, = [r for r in ok if r["tool"]=="save_as" and r["args"]["stem"]=="folio"]
    doc_id = saved["args"]["doc_id"]
    names = [r["tool"] for r in ok if r["result"]["data"].get("doc_id")==doc_id]
    assert {"set_text_tracking","extend_text_frame","set_gradient_stops","save_as",
            "export_preview","export_svg"} <= set(names)
    cdr, = root.glob("run-*/folio.cdr")
    png, svg, pdf = (cdr.with_suffix(ext) for ext in (".png",".svg",".pdf"))
    xml = ET.parse(svg).getroot()
    assert (xml.get("width"),xml.get("height")) == ("150mm","90mm")
    svg_text = "".join("".join(n.itertext()) for n in xml.findall(".//{*}text"))
    page, = PdfReader(pdf).pages
    check_size([float(v)*25.4/72 for v in (page.mediabox.width,page.mediabox.height)], [150,90])
    for raw in (page.extract_text(),svg_text):
        compact = re.sub(r"\s","",raw)
        assert all(compact.count(word)==1 for word in ["FOLIO",*WORDS]), repr(raw)
    with Apartment(), TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        private = folder/"copy.cdr"
        shutil.copyfile(cdr,private)
        draw = Draw("activate")
        before = items(draw.app.Documents)
        doc = draw.app.OpenDocumentAsCopy(str(private),draw.app.CreateStructOpenOptions())
        assert not doc.FullFileName and not any(same(doc,d) for d in before)
        try:
            doc.Unit = 3
            p, = items(doc.Pages)
            check_size([p.SizeWidth,p.SizeHeight],[150,90])
            shapes = items(p.Shapes)
            assert sorted(s.Type for s in shapes)==[1,6,6,6]
            head, = [s for s in shapes if s.Type==6 and s.Text.IsArtisticText]
            text = head.Text.Story
            assert text.Text=="FOLIO" and text.CharSpacing==40 and text.Font=="Arial" and text.Bold and text.Size==24
            check_size(bounds(p,head)[:2],[10,8],.15)
            first,last = sorted([s for s in shapes if s.Type==6 and not s.Text.IsArtisticText], key=lambda s:s.LeftX)
            check_size(bounds(p,first),[10,35,60,12])
            check_size(bounds(p,last),[82,35,58,35])
            assert first.Text.Frame.Next.FrameShape.StaticID==last.StaticID
            assert last.Text.Frame.Previous.FrameShape.StaticID==first.StaticID
            assert first.Text.Frames.Count==2 and not last.Text.Overflow
            assert first.Text.Story.Text.split()==WORDS and last.Text.Story.Text.split()==WORDS
            for s,words in ((first,WORDS[:2]),(last,WORDS[2:])):
                assert s.Text.Frame.Range.Text.split()==words and s.Text.Story.Font=="Arial" and s.Text.Story.Size==12
            bar, = [s for s in shapes if s.Type==1]
            check_size(bounds(p,bar),[10,75,130,8])
            assert not bar.Outline.Type and bar.Fill.Fountain.Type==1
            colors=bar.Fill.Fountain.Colors
            assert colors.Count==4
            for index,(pos,rgb) in enumerate(PALETTE):
                point=colors.Item(index)
                assert point.Position==pos and color_values(point.Color)==dict(zip("rgb",rgb))
            preview=draw.output(doc,Storage(folder),"export_preview",Preview(doc_id="0"*32,revision=0,stem="reopened",dpi=144))
            px=identical(png,preview["path"])
            check_size(px,[150*144/25.4,90*144/25.4],1)
            tracked=head.SizeWidth
            text.CharSpacing=0
            normal=head.SizeWidth
            assert tracked>normal+2 and text.Size==24
            first.Text.Story.Text="SHORT"
            remaining = last.Text.Frame.Range
            assert last.Text.Story.Text=="SHORT" and (remaining is None or not remaining.Text.strip())
        finally:
            doc.Dirty=False
            doc.Close()
        assert len(before)==draw.app.Documents.Count
        subprocess.run(["pdftoppm","-singlefile","-r","144","-png",str(pdf),str(folder/"pdf")],check=True)
        with Image.open(png) as bitmap, Image.open(folder/"pdf.png") as pdf_image:
            for im in (bitmap,pdf_image,render_svg(svg,folder)):
                check_render(im, tracked)
    report={"files":{f.name:{"path":str(f),"sha256":digest(f)} for f in (cdr,png,svg,pdf)},
            "successful_corelx_calls":names, "words_in_frames":[WORDS[:2],WORDS[2:]],"story_reflows":True,
            "tracking":40,"normal_width_mm":normal,"tracked_width_mm":tracked,"gradient_points":PALETTE,
            "png_px":px,"png_matches_reopened_cdr":True,"pdf_svg_png_render_checks":True}
    out=root/"verified.json"
    if out.exists():
        assert json.loads(out.read_text("utf-8"))==json.loads(json.dumps(report))
    else:
        write_json(out,report)
    print("verified",out,normal,tracked,px)


if __name__=="__main__":
    verify(Path(sys.argv[1]))
