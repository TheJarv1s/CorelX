"""Live MCP proof of optional preflight detail, using only synthetic CDR."""
import asyncio
import json
from pathlib import Path
import sys
from mcp_check import ROOT, session, documents
from release_checks import digest, target
sys.path.insert(0,str(ROOT))
from corelx.draw import Draw
from corelx.storage import Storage

def fixture(directory):
    draw=Draw("activate")
    app=draw.app
    prior=app.ActiveDocument if app.Documents.Count else None
    doc=draw.create(100,100)
    try:
        page=doc.ActivePage
        layer=doc.ActiveLayer
        def rect(layer,x,y,w,h):
            return layer.CreateRectangle2(page.LeftX+x,page.TopY-y-h,w,h)
        rect(layer,-2,10,5,4)
        rect(layer,98,20,5,4)
        hidden=page.CreateLayer("Hidden diagnostic")
        rect(hidden,-5,30,8,4)
        hidden.Visible=False
        hidden.Printable=False
        layer.Activate()
        path=directory/"preflight-fixture.cdr"
        draw.save_clone(doc,path)
        return path
    finally:
        doc.Dirty=False
        doc.Close()
        if prior is not None: prior.Activate()
        draw.lease.Close()

async def main():
    directory=Storage(ROOT/"test-output"/"roadmap-19").directory()
    path=fixture(directory)
    source_hash=digest(path)
    outcomes={}
    async with session(False,outcomes) as call:
        before=await documents(call)
        health=await call("health",{})
    async with session(True,outcomes,extra=("--cdr-file",str(path))) as call:
        copied=await call("open_template_copy",{"asset":"local-cdr"})
        a={**target(copied),"minimum_dpi":150}
        old=await call("preflight_document",a)
        assert "details" not in old
        new=await call("preflight_document",{**a,"detailed":True,"bleed_mm":2,"detail_limit":1})
        d=new["details"]
        assert new["revision"]==copied["revision"] and old=={k:v for k,v in new.items() if k!="details"}
        assert d["outside_trim_total"]==2 and d["outside_bleed_total"]==1, d
        assert d["truncated"] and len(d["objects_outside_trim"])==1
        assert any(l["name"]=="Hidden diagnostic" and not l["included_in_extents"] for l in d["pages"][0]["layers"])
        await call("preflight_document",{**a,"detailed":True,"bleed_mm":-1},"INVALID")
        out=await call("save_as",{**target(copied),"stem":"preflight-copy"})
        assert out["reopened"]
    async with session(False,outcomes) as call:
        assert await documents(call)==before
    assert digest(path)==source_hash
    report={"corel":health["version"],"outcomes":outcomes,"details":d,"source_unchanged":True,
            "document_count_restored":True,"source":str(path),"copy":out["path"]}
    (directory/"preflight-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report))

if __name__=="__main__":
    asyncio.run(main())
