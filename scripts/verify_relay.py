"""Verify linked native artwork in the saved CDR and render all three delivery formats locally."""
import base64
import json
import os
from pathlib import Path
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


BLUE, AMBER, TEAL, WHITE = (30, 70, 110), (230, 150, 40), (20, 130, 105), (255, 255, 255)


def render_svg(svg, folder):
    browser = shutil.which("chrome") or str(Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe")
    html = folder / "local.html"
    payload = base64.b64encode(svg.read_bytes()).decode("ascii")
    html.write_text('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'">'
                    '<style>*{margin:0}img{display:block;width:900px;height:540px}</style>'
                    f'<img src="data:image/svg+xml;base64,{payload}">', encoding="utf-8")
    screen = folder / "svg.png"
    subprocess.run([browser, "--headless", "--disable-gpu", "--disable-background-networking", "--no-first-run",
                    "--disable-sync", "--disable-extensions", "--hide-scrollbars", "--force-device-scale-factor=1",
                    "--window-size=980,720", f"--user-data-dir={folder/'profile'}",
                    f"--screenshot={screen}", html.as_uri()], check=True, capture_output=True, timeout=60)
    with Image.open(screen) as im:
        return im.crop((0, 0, 900, 540)).convert("RGB")


def samples(image, probes, tolerance):
    for (x, y), expected in probes:
        rgb = image.getpixel((round(x * image.width / 150), round(y * image.height / 90)))
        assert max(abs(c - e) for c, e in zip(rgb, expected)) <= tolerance, (x, y, rgb, expected)


def verify(root):
    root = root.resolve(strict=True)
    assert root.parent == ROOT / "test-output"
    calls = [json.loads(v) for v in (root/"calls.jsonl").read_text("utf-8").splitlines()]
    ok = [c for c in calls if c["result"].get("ok")]
    names = [c["tool"] for c in ok]
    assert {"outline_to_object_copy", "break_apart_curve_copy", "define_symbol", "set_symbol_fill"} <= set(names)
    assert names.count("place_symbol") == 2 and max(i for i,v in enumerate(names) if v=="place_symbol") < names.index("set_symbol_fill")
    first = names.index("define_symbol")
    source_id = ok[first]["args"]["shape_id"]
    assert any(c["tool"] == "set_fill" and c["args"]["shape_id"] == source_id
               and c["result"]["data"]["fill"] == dict(zip("rgb", AMBER)) for c in ok[:first])
    cdr, = root.glob("run-*/relay.cdr")
    png, svg, pdf = [cdr.with_suffix(ext) for ext in (".png", ".svg", ".pdf")]
    xml = ET.parse(svg).getroot()
    assert xml.get("width") == "150mm" and xml.get("height") == "90mm"
    assert "RELAY" in "".join("".join(n.itertext()) for n in xml.findall(".//{*}text"))
    svg_symbol, = xml.findall(".//{*}symbol")
    assert svg_symbol.get("id") == "Pulse"
    uses = xml.findall(".//{*}use")
    assert len(uses) == 3 and all(u.get("{http://www.w3.org/1999/xlink}href", u.get("href")) == "#Pulse" for u in uses)
    page, = PdfReader(pdf).pages
    assert page.extract_text().strip() == "RELAY"
    check_size([float(v)*25.4/72 for v in (page.mediabox.width, page.mediabox.height)], [150, 90])
    with Apartment(), TemporaryDirectory(dir=root) as tmp:
        f = Path(tmp)
        private = f / "check.cdr"
        private.write_bytes(cdr.read_bytes())
        draw = Draw("activate")
        before = items(draw.app.Documents)
        doc = draw.app.OpenDocumentAsCopy(str(private), draw.app.CreateStructOpenOptions())
        assert not doc.FullFileName and not any(same(doc,d) for d in before)
        try:
            doc.Unit = 3
            p, = items(doc.Pages)
            check_size([p.SizeWidth,p.SizeHeight], [150,90])
            shapes = items(p.Shapes)
            assert sorted(s.Type for s in shapes) == [2,3,3,3,6,23,23,23]
            src, = [s for s in shapes if s.Type == 2]
            assert not src.Fill.Type and abs(src.Outline.Width-2) < .02
            assert color_values(src.Outline.Color) == dict(zip("rgb", BLUE))
            curves = sorted([s for s in shapes if s.Type == 3], key=lambda s:s.LeftX)
            ring, outer, inner = curves
            assert [s.Curve.SubPaths.Count for s in curves] == [2,1,1]
            assert all(s.Curve.Closed and s.Fill.Type == 1 and not s.Outline.Type for s in curves)
            assert all(a.RightX < b.LeftX for a,b in zip([src,ring,outer],[ring,outer,inner]))
            checks = []
            for idx, (s, diameter, color) in enumerate(zip([src,*curves],[18,20,20,16],[BLUE,BLUE,BLUE,AMBER])):
                x,y,w,h = bounds(p,s)
                check_size([w,h], [diameter,diameter])
                if idx:
                    assert color_values(s.Fill.UniformColor) == dict(zip("rgb",color))
                center=(x+w/2,y+h/2)
                checks.append((center, WHITE if idx<2 else color))
                if idx<2:
                    checks.append(((center[0]+9,center[1]),BLUE))
            paths = []
            for sub in items(ring.Curve.SubPaths):
                pts = items(sub.Nodes)
                paths.append(round(max(n.PositionX for n in pts)-min(n.PositionX for n in pts),2))
            assert sorted(paths) == [16,20]
            definition, = items(doc.SymbolLibrary.Symbols)
            instances = sorted([s for s in shapes if s.Type==23], key=lambda s:s.LeftX)
            assert definition.Name == "Pulse" and definition.InstanceCount == 3 and not definition.Linked and not definition.HasLinks
            assert {s.StaticID for s in items(definition.Instances)} == {s.StaticID for s in instances}
            positions = []
            for x,s in zip([12,46,80],instances):
                assert s.Symbol.Definition.Name == "Pulse"
                box = bounds(p,s)
                check_size(box,[x,62,9,9])
                positions.append([round(v,2) for v in box])
                checks.append(((x+4.5,66.5),TEAL))
            def preview(stem):
                return draw.output(doc,Storage(tmp),"export_preview",Preview(doc_id="0"*32,revision=0,stem=stem,dpi=144))["path"]
            px = identical(png,preview("reopened"))
            check_size(px,[150*144/25.4,90*144/25.4],1)
            with Image.open(png) as im:
                samples(im.convert("RGB"), checks, 3)
            # Change only the disposable reopened CDR, then prove the same edit affects all instances.
            definition.EnterEditMode()
            try:
                base, = items(doc.ActiveLayer.Shapes)
                assert base.Type == 1 and not base.Outline.Type and color_values(base.Fill.UniformColor) == dict(zip("rgb",TEAL))
                base.Fill.ApplyUniformFill(draw.app.CreateRGBColor(*AMBER))
            finally:
                definition.LeaveEditMode()
            with Image.open(preview("recolored")) as im:
                samples(im.convert("RGB"), [(point, AMBER if color==TEAL else color) for point,color in checks], 3)
        finally:
            doc.Dirty=False
            doc.Close()
        assert draw.app.Documents.Count == len(before)
        subprocess.run(["pdftoppm","-singlefile","-r","144","-png",str(pdf),str(f/"pdf")],check=True)
        with Image.open(f/"pdf.png") as im:
            samples(im.convert("RGB"), checks, 15)
        samples(render_svg(svg,f), checks, 5)
    report = {"files":{v.name:{"path":str(v),"sha256":digest(v)} for v in (cdr,svg,pdf,png)},
              "successful_calls":names, "source_stroke_mm":2, "ring_subpath_diameters_mm":sorted(paths),
              "independent_disk_diameters_mm":[20,16],"symbol":"Pulse","instance_boxes_mm":positions,
              "all_three_changed_on_definition_edit":True,"pdf_text":"RELAY","png_px":px,
              "png_matches_reopened_cdr":True,"svg_pdf_png_color_samples_each":len(checks)}
    out = root/"verified.json"
    if out.exists():
        assert json.loads(out.read_text("utf-8"))==report
    else:
        write_json(out,report)
    print("verified",out)


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
