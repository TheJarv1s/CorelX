"""Smoke new roadmap contracts via CLI and actual loopback REST, separate COM sessions."""
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).absolute().parents[1]
sys.path.insert(0,str(ROOT))
from tests.http_live import local_server
from corelx.storage import Storage
from corelx.model import MODELS, READ, DIAGNOSTIC_MODELS, CDR_EDIT_MODELS
from corelx.catalog import catalog

def cli(args):
    p=subprocess.run([sys.executable,"-B","-m","corelx",*args],cwd=ROOT,
                     capture_output=True,text=True,encoding="utf-8",timeout=180)
    assert p.returncode==0,(p.returncode,p.stdout,p.stderr)
    return json.loads(p.stdout),p.stderr

def main():
    directory=Storage(ROOT/"test-output"/"roadmap-19").directory()
    listing,_=cli(["--list"])
    assert {row["name"] for row in listing}==set(MODELS)
    assert len(listing)==90
    for name in set(DIAGNOSTIC_MODELS)|set(CDR_EDIT_MODELS)|{"impose_grid","preflight_document"}:
        schema,_=cli([name,"--schema"])
        assert schema==MODELS[name].model_json_schema(),name
    before,_=cli(["--activate","health"])
    steps=[
      {"operation":"create_document","args":{"width_mm":80,"height_mm":50}},
      {"operation":"create_rectangle","args":{"doc_id":"@last","x_mm":20,"y_mm":20,"width_mm":5,"height_mm":5,"outline":None,"fill":{"color":{"r":30,"g":40,"b":50}}}},
      {"operation":"inspect_page_extents","args":{"doc_id":"@last","page":1}},
      {"operation":"resize_page","args":{"doc_id":"@last","page":1,"width_mm":90,"height_mm":60}},
      {"operation":"preflight_document","args":{"doc_id":"@last","minimum_dpi":150,"detailed":True}},
      {"operation":"save_as","args":{"doc_id":"@last","stem":"roadmap-cli"}}
    ]
    b=directory/"cli-input.json"
    b.write_text(json.dumps(steps),encoding="utf-8")
    result,log=cli(["--activate","--allow-test-write","--discard-tests","batch","--input",str(b)])
    assert result["ok"] and all(s["ok"] for s in result["steps"])
    (directory/"cli-observed.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    observed=result["steps"][2]["data"]["items"][0]["bounds_mm"]
    assert len(observed)==4 and all(abs(x-y)<.02 for x,y in zip(observed,[20,20,5,5])),observed
    assert result["steps"][3]["data"]["size_mm"]==[90,60]
    assert result["steps"][4]["data"]["details"]["outside_trim_total"]==0
    assert result["steps"][5]["data"]["reopened"]
    (directory/"cli-results.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    (directory/"cli.log").write_text(log,encoding="utf-8")
    after,_=cli(["--activate","health"])
    assert after==before
    http_ledger=[]
    with local_server(True) as c:
        config=c.get("/v1/operations").json()
        assert {o["name"]:o["read_only"] for o in config["operations"]}=={n:n in READ for n in MODELS}
        assert len(config["operations"])==90
        instance=config["instance"]
        def call(op,args,expect=None):
            h={} if op in READ else {"Idempotency-Key":f"roadmap-{len(http_ledger)}","X-CorelX-Instance":instance}
            r=c.post("/v1/jobs",json={"operation":op,"args":args},headers=h)
            assert r.status_code==202,r.text
            deadline=time.monotonic()+120
            while time.monotonic()<deadline:
                status=c.get(r.json()["location"]).json()
                if status["state"] in ("failed","succeeded"): break
                time.sleep(.03)
            else: raise TimeoutError(op)
            http_ledger.append({"operation":op,"result":status})
            assert status["state"]==("failed" if expect else "succeeded"),status
            if expect:
                assert status["error"]["code"]==expect,status
                return None
            return status["data"]
        doc=call("create_document",{"width_mm":80,"height_mm":60})
        def target(r): return {k:r[k] for k in ("doc_id","revision")}
        rect=call("create_rectangle",{**target(doc),"x_mm":5,"y_mm":5,"width_mm":8,"height_mm":9})
        layer=call("create_layer",{**target(rect),"name":"Roadmap"})
        no_print=call("set_layer_state",{**target(layer),"layer_name":"Roadmap","printable":False})
        assert no_print["printable"] is False
        state=call("inspect_layers",{**target(no_print)})
        assert any(row["name"]=="Roadmap" and row["printable"] is False for row in state["items"]),state
        call("inspect_layers",{**target(no_print),"revision":0},"STALE")
        restored=call("set_layer_state",{**target(no_print),"layer_name":"Roadmap","printable":True})
        out=call("save_as",{**target(restored),"stem":"roadmap-http"})
        assert out["reopened"]
    final,_=cli(["--activate","health"])
    assert final==before
    (directory/"http-results.json").write_text(json.dumps(http_ledger,indent=2),encoding="utf-8")
    report={"cli_count":len(listing),"rest_count":len(config["operations"]),"schema_checks":18,
            "cli_steps":len(steps),"http_jobs":len(http_ledger),"initial_final_health":final,
            "directory":str(directory),"complete":True}
    (directory/"transport-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report))

if __name__=="__main__":
    main()
