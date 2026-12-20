"""Reopen the delivered CDR and check the actual PDF process plates for SHIFT."""
import json
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from PIL import Image, ImageCms
from pypdf import PdfReader

from codex_six_check import ROOT, Storage, write_json
from corelx.draw import Draw, bounds, check_size, items, same
from corelx.editing import color_values
from corelx.model import Preview
from corelx.publication import pdf_fonts
from corelx.worker import Apartment
from verify_codex_six import digest
from verify_nova import identical
from verify_relay import render_svg


def pixel(image, x, y):
    return image.getpixel((round(x * image.width / 150), round(y * image.height / 90)))


def check_vector_overprints(page):
    states = page["/Resources"]["/ExtGState"]
    active, stack = {}, []
    outlines = []
    for operands, operator in page.get_contents().operations:
        if operator == b"q":
            stack.append(active.copy())
        elif operator == b"Q":
            active = stack.pop()
        elif operator == b"gs":
            active.update(states[operands[0]])
        elif operator == b"m":
            x_mm = float(operands[0])*25.4/72
        elif operator in (b"B", b"B*", b"b", b"b*"):
            outlines.append((round(x_mm,2), active["/op"].value, active["/OP"].value, int(active["/OPM"])))
    assert sorted(outlines) == [(26,True,False,1),(78,False,True,1)], outlines


def process_plates(pdf, folder):
    gs = shutil.which("gswin64c") or next(iter(sorted(
        (Path(os.environ["ProgramFiles"]) / "gs").glob("*/bin/gswin64c.exe"), reverse=True)), None)
    if not gs:
        raise RuntimeError("Ghostscript with tiffsep is required to verify process plates.")
    subprocess.run([str(gs), "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=tiffsep",
                    "-r254", f"-sOutputFile={folder/'plates.tif'}", str(pdf)], check=True)
    # Sample the outline outside its path, so the yellow underlay is the only paint behind it.
    probes = {"underlay": (15,70,[0,0,100,0]), "left_fill": (36,69,[100,0,100,0]),
              "left_outline": (36,63.5,[0,100,0,0]), "right_fill": (88,69,[100,0,0,0]),
              "right_outline": (88,63.5,[0,100,100,0])}
    measured = {key: [] for key in probes}
    for channel in ("Cyan","Magenta","Yellow","Black"):
        with Image.open(folder/f"plates({channel}).tif") as img:
            gray = img.convert("L")
            for name,(x,y,_) in probes.items():
                measured[name].append(round(100*(255-pixel(gray,x,y))/255))
    for name,(_,_,expected) in probes.items():
        assert all(abs(n-e)<=2 for n,e in zip(measured[name],expected)), (name,measured,expected)
    return measured


def verify(root):
    root = root.resolve(strict=True)
    assert root.parent == ROOT/"test-output"
    calls = [json.loads(v) for v in (root/"calls.jsonl").read_text("utf-8").splitlines()]
    ok = [c for c in calls if c["server"] == "corelx" and c["result"].get("ok")]
    by_name = {c["tool"]:c for c in ok}
    required = {"skew_shape","create_blend","set_blend_steps","set_overprint","save_as",
                "export_svg","export_preview","publish_pdf"}
    assert required <= by_name.keys()
    initial = by_name["create_blend"]["result"]["data"]
    update = by_name["set_blend_steps"]["result"]["data"]
    assert initial["shape_id"] == update["shape_id"] and (initial["steps"],update["steps"]) == (3,5)
    cdr, = root.glob("run-*/shift.cdr")
    png, svg, pdf = [cdr.with_suffix(ext) for ext in (".png",".svg",".pdf")]
    xml = ET.parse(svg).getroot()
    assert (xml.get("width"),xml.get("height")) == ("150mm","90mm")
    assert "SHIFT" in "".join("".join(n.itertext()) for n in xml.findall(".//{*}text"))
    reader = PdfReader(pdf)
    page, = reader.pages
    assert page.extract_text().strip() == "SHIFT" and reader.metadata["/GTS_PDFXVersion"] == "PDF/X-4"
    check_vector_overprints(page)
    intent, = reader.trailer["/Root"]["/OutputIntents"]
    profile = intent.get_object()["/DestOutputProfile"]
    assert profile["/N"] == 4 and ImageCms.getProfileDescription(
        ImageCms.ImageCmsProfile(BytesIO(profile.get_data()))).strip() == "ISO Coated v2 (ECI)"
    fonts = pdf_fonts(reader.pages)
    assert fonts and all(fonts.values())
    check_size([float(v)*25.4/72 for v in (page.mediabox.width,page.mediabox.height)], [150,90])
    with Apartment(), TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        plates = process_plates(pdf, folder)
        copy = folder/"copy.cdr"
        shutil.copyfile(cdr, copy)
        draw = Draw("activate")
        before = items(draw.app.Documents)
        doc = draw.app.OpenDocumentAsCopy(str(copy),draw.app.CreateStructOpenOptions())
        assert not doc.FullFileName and not any(same(doc,d) for d in before)
        try:
            doc.Unit = 3
            p, = items(doc.Pages)
            check_size([p.SizeWidth,p.SizeHeight],[150,90])
            shapes = items(p.Shapes)
            skew, = [s for s in shapes if s.Type==1 and bounds(p,s)[1]<20]
            check_size([skew.AbsoluteSkew], [25])
            box = list(bounds(p,skew))
            check_size(box, [10,10,25.5957,12])
            group, = [s for s in shapes if s.Type==10]
            b = group.Effect.Blend
            assert (b.StartShape.Type,b.EndShape.Type,b.Steps,group.Shapes.Count)==(1,2,5,5)
            centers = []
            for s in [b.StartShape,*sorted(items(group.Shapes),key=lambda obj:obj.LeftX),b.EndShape]:
                x,y,w,h = bounds(p,s)
                centers.append((x+w/2,y+h/2))
            assert all(a[0]<b_[0] for a,b_ in zip(centers,centers[1:]))
            check_size(bounds(p,b.StartShape),[10,34,8,8])
            check_size(bounds(p,b.EndShape),[124,32,12,12])
            controls = sorted([s for s in shapes if s.Type==1 and abs(bounds(p,s)[1]-64)<.02],
                              key=lambda s:s.LeftX)
            assert len(controls)==2
            flags = []
            for s,x in zip(controls,[26,78]):
                check_size(bounds(p,s),[x,64,20,10])
                check_size([s.Outline.Width],[2])
                assert color_values(s.Fill.UniformColor)==dict(c=100,m=0,y=0,k=0)
                assert color_values(s.Outline.Color)==dict(c=0,m=100,y=0,k=0)
                flags.append([bool(s.OverprintFill),bool(s.OverprintOutline)])
            assert flags==[[True,False],[False,True]]
            preview=draw.output(doc,Storage(folder),"export_preview",Preview(doc_id="0"*32,revision=0,stem="reopened",dpi=144))
            px=identical(png,preview["path"])
            check_size(px,[150*144/25.4,90*144/25.4],1)
            b.Steps=2
            assert group.Shapes.Count==2 and b.StartShape.Type==1 and b.EndShape.Type==2
        finally:
            doc.Dirty=False
            doc.Close()
        assert draw.app.Documents.Count == len(before)
        subprocess.run(["pdftoppm","-singlefile","-r","144","-png",str(pdf),str(folder/"pdf")],check=True)
        # All three renders must have seven separate marks with ink evolving from cyan to magenta.
        with Image.open(png) as raster, Image.open(folder/"pdf.png") as pdf_raster:
            for im in (raster.convert("RGB"),pdf_raster.convert("RGB"),render_svg(svg,folder)):
                colors=[pixel(im,x,y) for x,y in centers]
                assert len(set(colors))==7 and all(min(rgb)<180 for rgb in colors), colors
                assert colors[0][1]>colors[0][0]+50 and colors[-1][0]>colors[-1][1]+50, colors
                for a,z in zip(centers,centers[1:]):
                    assert min(pixel(im,(a[0]+z[0])/2,38))>245
    report={"files":{f.name:{"path":str(f),"sha256":digest(f)} for f in (cdr,png,svg,pdf)},
            "successful_corelx_calls":[c["tool"] for c in ok],"skew_deg":25,"skew_bounds_mm":box,
            "native_intermediates":5,"reopened_blend_editable":True,"overprint_fill_outline":flags,
            "pdf_standard":"PDF/X-4","pdf_fonts_embedded":fonts,"plate_percent_CMYK":plates,"png_px":px,
            "png_matches_reopened_cdr":True,"seven_blend_colors_in_svg_pdf_png":True}
    out=root/"verified.json"
    if out.exists():
        assert json.loads(out.read_text("utf-8"))==report
    else:
        write_json(out,report)
    print("verified",out,plates,px)


if __name__=="__main__":
    verify(Path(sys.argv[1]))
