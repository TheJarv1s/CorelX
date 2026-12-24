r"""Live MCP proof for the eight read-only diagnostics (CorelDRAW v26).

Run exclusively in an interactive Windows session:
    .venv\Scripts\python.exe -B scripts\check_roadmap_diagnostics.py

No original CDR is used; fixture documents are owned scratch documents. A JSON
ledger is written to test-output/roadmap-19/diagnostics-live-*.json, even on failure.
"""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).absolute().parents[1]
OUT = ROOT / "test-output" / "roadmap-19"
DIAG = {"inspect_page_extents", "inspect_layers", "inspect_text_flow", "inspect_powerclips",
        "inspect_color_usage", "inspect_bitmap_links", "inspect_curve_metrics", "find_shapes_by_rules"}


def close_enough(actual, expected, tolerance=.05):
    assert len(actual) == len(expected) and all(abs(x-y) < tolerance for x,y in zip(actual,expected)), (actual,expected)


async def main(ledger):
    params = StdioServerParameters(command=sys.executable,
        args=["-B","-m","corelx.mcp_server","--activate","--allow-test-write","--discard-tests"],
        cwd=str(ROOT))
    with patch("mcp.client.stdio.PROCESS_TERMINATION_TIMEOUT", 60):
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            info=await client.initialize()
            tools={t.name:t for t in (await client.list_tools()).tools}
            assert DIAG <= tools.keys()
            for name in DIAG:
                assert tools[name].annotations.readOnlyHint and tools[name].inputSchema["additionalProperties"] is False
            ledger["protocol"]=info.protocolVersion
            ledger["catalog_count"]=len(tools)
            ledger["read_only_annotations"]=sorted(DIAG)
            async def call(op, args, expect=None):
                start=time.monotonic()
                r=await client.call_tool(op,args)
                payload=json.loads(r.content[0].text)
                assert payload==r.structuredContent
                ledger["calls"].append({"op":op,"args":args,"seconds":round(time.monotonic()-start,3),"result":payload})
                print(op, "OK" if payload.get("ok") else payload.get("error"), flush=True)
                assert r.isError==bool(expect) and payload["ok"]==(expect is None), (op,payload)
                if expect:
                    assert payload["error"]["code"]==expect,(op,payload)
                return payload.get("data")

            def point(x,y):
                return {"x_mm":x,"y_mm":y}
            first_health=await call("health",{})
            ledger["initial_health"]=first_health
            doc=await call("create_document",{"width_mm":100,"height_mm":100})
            state={key:doc[key] for key in ("doc_id","revision")}
            async def edit(op,**args):
                result=await call(op,state|args)
                assert result["revision"]==state["revision"]+1,(op,result)
                state["revision"]=result["revision"]
                return result
            async def read(op,**args):
                result=await call(op,state|args)
                assert result["revision"]==state["revision"] and result["doc_id"]==state["doc_id"],(op,result)
                return result
            def color(r,g,b):
                return {"r":r,"g":g,"b":b}
            a=await edit("create_rectangle",x_mm=10,y_mm=10,width_mm=20,height_mm=15,
                         fill={"color":color(14,36,72)},outline=None)
            ext=await read("inspect_page_extents",page=1)
            assert ext["total"]==1
            close_enough(ext["items"][0]["bounds_mm"],[10,10,20,15])
            assert not any(ext["items"][0]["outside_trim_mm"].values())
            await edit("create_layer",name="Diagnostics")
            await edit("move_to_layer",shape_id=a["shape_id"],name="Diagnostics")
            path=await edit("create_path",start=point(40,8),segments=[{"end":point(50,8)},
                {"end":point(50,18)},{"end":point(40,18)}],closed=True,outline=None,fill={"color":{"c":3,"m":40,"y":22,"k":1}})
            line=await edit("create_path",start=point(35,25),segments=[{"end":point(55,25)}],closed=False,outline={"color":color(0,0,0),"width_mm":0.2})
            container=await edit("create_rectangle",x_mm=60,y_mm=12,width_mm=25,height_mm=20,outline=None)
            content=await edit("create_ellipse",x_mm=70,y_mm=45,width_mm=10,height_mm=8,outline=None,fill={"color":color(23,55,17)})
            await edit("powerclip",shape_id=content["shape_id"],target_id=container["shape_id"])
            raster=await edit("rasterize_copy",shape_id=a["shape_id"],dpi=144,mode="rgb")
            style=dict(font="Arial",size_pt=16,bold=False,italic=False,alignment="left")
            para=await edit("create_paragraph",x_mm=5,y_mm=55,width_mm=40,height_mm=9,
                            text=" ".join(["Diagnostic"]*100),**style)
            following=await edit("extend_text_frame",shape_id=para["shape_id"],x_mm=50,y_mm=55,width_mm=40,height_mm=10)
            assert following["overflow"]
            await edit("add_page",width_mm=90,height_mm=80,name="Empty test")
            empty=await read("inspect_page_extents",page=2)
            assert empty["total"]==1 and empty["items"][0]["bounds_mm"] is None,empty
            all_ext=await read("inspect_page_extents",limit=1,offset=1)
            assert all_ext["total"]==2 and all_ext["items"][0]["page"]==2
            # Prove diagnostics work without page activation; keep active page 2.
            before=await read("document_tree")
            assert before["active_page"]==2
            layers=await read("inspect_layers")
            assert any(row["page"]==1 and row["name"]=="Diagnostics" and row["visible"] and row["printable"] and not row["locked"] for row in layers["items"]),layers
            assert any(row["page"]==0 and row["master"] for row in layers["items"]),layers
            text=await read("inspect_text_flow")
            rows={row["shape_id"]:row for row in text["items"]}
            assert rows[para["shape_id"]]["next"]=={"page":1,"shape_id":following["shape_id"]}
            assert rows[following["shape_id"]]["previous"]=={"page":1,"shape_id":para["shape_id"]}
            assert [row["shape_id"] for row in text["overflow_frames"]]==[following["shape_id"]],text
            overflow=await read("inspect_text_flow",overflow_only=True)
            assert overflow["total"]==1 and overflow["items"][0]["shape_id"]==following["shape_id"]
            clip=await read("inspect_powerclips")
            assert clip["total"]==1 and clip["items"][0]["shape_id"]==container["shape_id"]
            assert clip["items"][0]["children"][0]["shape_id"]==content["shape_id"]
            close_enough(clip["items"][0]["content_bounds_mm"][2:],[10,8])
            colors=await read("inspect_color_usage")
            rows={row["shape_id"]:row["colors"] for row in colors["items"]}
            assert any(c.get("components")==color(14,36,72) for c in rows[a["shape_id"]]),rows
            assert any(c.get("components")=={"c":3,"m":40,"y":22,"k":1} for c in rows[path["shape_id"]]),rows
            bmp=await read("inspect_bitmap_links",minimum_dpi=300)
            assert bmp["total"]==1
            row=bmp["items"][0]
            assert row["shape_id"]==raster["shape_id"] and row["dpi"]==[144,144] and not row["externally_linked"] and row["below_minimum_dpi"],row
            assert all(n>0 for n in row["pixels"])
            curve=await read("inspect_curve_metrics",shape_id=path["shape_id"])
            row=curve["items"][0]
            assert curve["total"]==1 and row["closed"] and row["subpaths_count"]==1
            close_enough([row["length_mm"],abs(row["area_mm2"])],[40,100])
            assert isinstance(row["subpaths"][0]["clockwise"],bool)
            line_metrics=(await read("inspect_curve_metrics",shape_id=line["shape_id"]))["items"][0]
            close_enough([line_metrics["length_mm"]],[20])
            assert line_metrics["area_mm2"] is None and line_metrics["subpaths"][0]["clockwise"] is None
            matched=await read("find_shapes_by_rules",page=1,kinds=[3],layer_name="Diagnostics",min_width_mm=5,max_width_mm=100,visible=True,locked=False)
            assert {row["shape_id"] for row in matched["items"]}=={path["shape_id"],line["shape_id"]},matched
            paged=await read("find_shapes_by_rules",page=1,kinds=[3],limit=1,offset=1)
            assert paged["total"]==2 and len(paged["items"])==1
            nested=await read("find_shapes_by_rules",kinds=[2])
            assert any(row["parent_id"]==container["shape_id"] and row["shape_id"]==content["shape_id"] for row in nested["items"]),nested
            await call("inspect_layers",state|{"page":3},"NOT_FOUND")
            await call("find_shapes_by_rules",state|{"min_width_mm":10,"max_width_mm":2},"INVALID")
            await call("inspect_curve_metrics",state|{"shape_id":0},"INVALID")
            await call("inspect_page_extents",state|{"revision":state["revision"]-1},"STALE")
            after=await read("document_tree")
            assert after==before,(before,after)
            output=await edit("save_as",stem="diagnostics-proof")
            path=Path(output["path"])
            assert output["reopened"] and path.is_file() and sha256(path.read_bytes()).hexdigest()==output["sha256"]
            ledger["cdr"]=output
            ledger["all_eight_verified"]=sorted(DIAG)
    # Verify the temporary server's cleanup from a separate read-only session.
    params=StdioServerParameters(command=sys.executable,args=["-B","-m","corelx.mcp_server","--activate"],cwd=str(ROOT))
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        result=await client.call_tool("health",{})
        ledger["final_health"]=result.structuredContent
        assert result.structuredContent["ok"],result.structuredContent
        assert result.structuredContent["data"]["documents"]==first_health["documents"], (first_health,result.structuredContent)


if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    file=OUT/("diagnostics-live-"+time.strftime("%Y%m%d-%H%M%S")+".json")
    ledger={"calls":[],"passed":False}
    try:
        asyncio.run(main(ledger))
        ledger["passed"]=True
    except BaseException as exc:
        ledger["failure"]=repr(exc)
        raise
    finally:
        file.write_text(json.dumps(ledger,indent=2,ensure_ascii=False),encoding="utf-8")
        print(file,flush=True)
