"""Reproduce the installed AXI CLI workflow without third-party artwork."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageChops
from pypdf import PdfReader
import toon_format

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.executable).parent / ("corelx-axi.exe" if os.name == "nt" else "corelx-axi")
OUT = ROOT / "test-output"
OUT.mkdir(exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="axi-live-", dir=OUT))


def invoke(*args, expected=0, fmt="json"):
    start = time.perf_counter()
    argv = [str(BIN), *args, "--format", fmt]
    p = subprocess.run(argv, cwd=WORK, capture_output=True, encoding="utf-8",
                       env={**os.environ, "PYTHONUTF8": "1"}, timeout=240)
    assert p.returncode == expected, (argv, p.returncode, p.stdout, p.stderr)
    data = json.loads(p.stdout) if fmt == "json" else toon_format.loads(p.stdout)
    return data, p.stdout, time.perf_counter() - start


def plan(name, steps):
    path = WORK / name
    path.write_text(json.dumps(steps,ensure_ascii=False),encoding="utf-8")
    return str(path)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def op(name, **args):
    return {"operation":name,"args":args}


def by_op(data, name):
    return next(s["data"] for s in data["steps"] if s["operation"] == name)


def test():
    health, _, _ = invoke("health","--activate")
    initial = health["documents"]
    home, home_toon, _ = invoke("home","--activate",fmt="toon")
    assert home["connection"]["state"] == "connected" and home["operations"] == 122
    ops_json,j, _ = invoke("operations","--limit","100")
    ops_toon,t,_ = invoke("operations","--limit","100",fmt="toon")
    assert ops_json == ops_toon and ops_json["total"] == 122
    assert ops_json["count"] == 100 and ops_json["offset"] == 0 and len(ops_json["items"]) == 100
    ops_page2, _, _ = invoke("operations","--offset","100","--limit","100")
    assert ops_page2["total"] == 122 and ops_page2["count"] == 22 and ops_page2["offset"] == 100
    assert len(ops_page2["items"]) == 22
    assert len({item["name"] for item in ops_json["items"] + ops_page2["items"]}) == 122
    schema, _, _ = invoke("schema","impose_grid","--full")
    assert "bleed_mm" in schema["schema"]["properties"]
    path = plan("geometry.json", [
        op("create_document",width_mm=120,height_mm=80),
        op("create_rectangle",doc_id="@last",x_mm=10,y_mm=15,width_mm=35,height_mm=20,
           fill={"color":{"r":30,"g":100,"b":220}}),
        op("create_text",doc_id="@last",x_mm=10,y_mm=45,text="CorelX AXI proof"),
        op("document_tree",doc_id="@last"),
        op("inspect_page_extents",doc_id="@last"),
        op("export_preview",doc_id="@last",stem="geometry",dpi=96),
        op("save_as",doc_id="@last",stem="geometry"),
        op("export_pdf",doc_id="@last",stem="geometry",preset="synthetic-proof"),
    ])
    preview,_,_ = invoke("batch","--input",path,"--activate")
    assert preview["mode"] == "preview" and preview["count"] == 8
    assert not (WORK/".corelx-axi").exists()
    executed,_,duration = invoke("batch","--input",path,"--activate","--confirm","--request-id","geometry-1","--full")
    assert executed["mode"]=="executed" and executed["count"]==8 and executed["handles_expired"]
    cdr=by_op(executed,"save_as")["path"]
    png=by_op(executed,"export_preview")["path"]
    pdf=by_op(executed,"export_pdf")["path"]
    digest=sha(cdr)
    artifact_paths=[cdr,png,pdf]
    before={p:sha(p) for p in artifact_paths}
    replay,_,replay_duration=invoke("batch","--input",path,"--activate","--confirm","--request-id","geometry-1","--full",fmt="toon")
    assert replay["mode"]=="replayed" and replay["steps"]==executed["steps"]
    assert before=={p:sha(p) for p in artifact_paths}
    assert len(list((WORK/".corelx-axi"/"output").glob("run-*")))==1
    conflict,_,_=invoke("batch","--input",path,"--confirm","--request-id","geometry-1",expected=2)
    assert conflict["error"]["code"]=="KEY_CONFLICT"
    reopen_path=plan("reopen.json",[
        op("open_template_copy",asset="local-cdr"),
        op("document_tree",doc_id="@last"),
        op("inspect_page_extents",doc_id="@last"),
        op("export_preview",doc_id="@last",stem="reopened",dpi=96),
    ])
    reopened,_,_=invoke("batch","--input",reopen_path,"--cdr-file",cdr,"--activate","--confirm","--request-id","reopen-1","--full")
    assert reopened["count"]==4 and sha(cdr)==digest
    with Image.open(png) as first, Image.open(by_op(reopened,"export_preview")["path"]) as second:
        assert first.size==second.size
        assert ImageChops.difference(first.convert("RGB"),second.convert("RGB")).getbbox() is None
        image_size=first.size
    reader=PdfReader(pdf)
    assert len(reader.pages)==1
    media=reader.pages[0].mediabox
    page_size=(float(media.width)*25.4/72,float(media.height)*25.4/72)
    assert abs(page_size[0]-120)<0.2 and abs(page_size[1]-80)<0.2, page_size
    final,_,_=invoke("health","--activate")
    assert final["documents"]==initial,(initial,final)
    report={
        "ok":True,"version":health["version"],"catalog":ops_json["total"],"steps":executed["count"],
        "reopen_steps":reopened["count"],"source_sha_unchanged":True,"replay_unchanged":True,
        "conflict_rejected":True,"image_pixels_equal":True,"image_size":image_size,"pdf_mm":page_size,
        "document_count_before":initial,"document_count_after":final["documents"],
        "catalog_json_bytes":len(j.encode()),"catalog_toon_bytes":len(t.encode()),
        "batch_seconds":round(duration,3),"replay_seconds":round(replay_duration,3),
        "workspace":str(WORK)
    }
    (WORK/"report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    (WORK/"home.toon").write_text(home_toon,encoding="utf-8")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    test()
