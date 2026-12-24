"""Read-only diagnostic acceptance on two previously approved local CDR fixtures."""
import argparse
import asyncio
import json
from hashlib import sha256
from pathlib import Path
import sys
import time
from unittest.mock import patch
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(__file__).absolute().parents[1]
OUT=ROOT/"test-output"/"roadmap-19"
OPS={
    "inspect_page_extents":{},
    "inspect_layers":{},
    "inspect_text_flow":{"limit":5},
    "inspect_powerclips":{"limit":5},
    "inspect_color_usage":{"limit":5},
    "inspect_bitmap_links":{"limit":5},
    "inspect_curve_metrics":{"limit":5,"subpaths_limit":5},
    "find_shapes_by_rules":{"limit":5},
    "preflight_document":{"minimum_dpi":150,"detailed":True,"detail_limit":5},
}
def sha(p): return sha256(p.read_bytes()).hexdigest()

async def scan(p,flags):
    name=p.name
    before=sha(p)
    record={"file":name,"source_sha256":before,"calls":[]}
    params=StdioServerParameters(command=sys.executable,args=["-B","-m","corelx.mcp_server",
        "--activate","--allow-test-write","--discard-tests","--cdr-file",str(p),*flags],cwd=str(ROOT))
    with patch("mcp.client.stdio.PROCESS_TERMINATION_TIMEOUT",60):
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            async def call(op,args):
                t=time.monotonic()
                r=await client.call_tool(op,args)
                result=r.structuredContent
                assert result==json.loads(r.content[0].text)
                row={"operation":op,"seconds":round(time.monotonic()-t,3),"result":result}
                record["calls"].append(row)
                print(name,op,result.get("error","OK"),row["seconds"],flush=True)
                return result
            h=await call("health",{})
            record["initial_health"]=h["data"]
            opened=await call("open_template_copy",{"asset":"local-cdr"})
            if opened["ok"]:
                state={k:opened["data"][k] for k in ("doc_id","revision")}
                tree1=await call("document_tree",state)
                for op,args in OPS.items():
                    r=await call(op,{**state,**args})
                    if r["ok"]: assert r["data"]["revision"]==state["revision"]
                tree2=await call("document_tree",state)
                record["unchanged_tree"]=tree1==tree2 and tree1["ok"]
    record["source_unchanged"]=sha(p)==before
    params=StdioServerParameters(command=sys.executable,args=["-B","-m","corelx.mcp_server","--activate"],cwd=str(ROOT))
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        h=(await client.call_tool("health",{})).structuredContent
        record["final_health"]=h["data"]
    record["restored_document_count"]=record["initial_health"]==record["final_health"]
    return record

async def main():
    parser=argparse.ArgumentParser(description="Diagnose explicitly approved local CDRs without mutating sources.")
    parser.add_argument("files",type=Path,nargs="+")
    parser.add_argument("--allow-legacy",action="store_true")
    args=parser.parse_args()
    report=[]
    flags=("--allow-legacy-cdr",) if args.allow_legacy else ()
    for path in args.files:
        record=await scan(path.resolve(strict=True),flags)
        report.append(record)
        (OUT/"real-cdr-roadmap-diagnostics.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    assert all(r["source_unchanged"] and r["restored_document_count"] and r.get("unchanged_tree") and all(
        c["result"]["ok"] for c in r["calls"]) for r in report), "See real-cdr-roadmap-diagnostics.json for failures"
    print("Approved source CDRs unchanged; diagnostics passed.")

if __name__=="__main__": asyncio.run(main())
