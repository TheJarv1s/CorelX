"""End-to-end batch acceptance across standalone CLI and loopback REST, on Windows."""
import json
import subprocess
import sys
import time
from pathlib import Path
from win32com.client import dynamic

ROOT = Path(__file__).absolute().parents[1]
sys.path.insert(0, str(ROOT))
from check_shapes_batch import contours
from tests.http_live import local_server


def main():
    app = dynamic.Dispatch("CorelDRAW.Application")
    before = app.Documents.Count
    shapes = [{**{k: v for k, v in shape.items() if k != "type"}, "kind": shape["type"],
               "apply_fill": True} for shape in contours(1695)]
    ops = [{"operation": "create_document", "args": {"width_mm": 440, "height_mm": 440}},
           {"operation": "create_shapes_batch", "args": {"doc_id": "@last", "revision": 0, "shapes": shapes}}]
    raw = json.dumps(ops).encode()
    started = time.perf_counter()
    run = subprocess.run([sys.executable, "-B", "-m", "corelx", "--activate", "--allow-test-write",
                          "--discard-tests", "batch", "--stdin"], cwd=ROOT, input=raw,
                         capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    data = json.loads(run.stdout)
    assert run.returncode == 0 and data["ok"] and data["steps"][1]["data"]["created_count"] == 1695, data
    print("CLI bytes", len(raw), "seconds process", round(time.perf_counter() - started, 3), "count", 1695)
    assert app.Documents.Count == before, (before, app.Documents.Count, run.stderr.decode(errors="replace"))

    with local_server(True) as client:
        instance = client.get("/v1/operations").json()["instance"]

        def submit(op, args, key):
            return client.post("/v1/jobs", json={"operation": op, "args": args},
                               headers={"Idempotency-Key": key, "X-CorelX-Instance": instance})

        def poll(reply):
            assert reply.status_code in (200, 202), reply.text
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                value = client.get(reply.json()["location"]).json()
                if value["state"] in ("failed", "succeeded"):
                    return value
                time.sleep(.05)
            raise TimeoutError("REST client deadline; outcome unknown.")

        doc = poll(submit("create_document", {"width_mm": 440, "height_mm": 440}, "doc"))
        assert doc["state"] == "succeeded", doc
        args = {"doc_id": doc["data"]["doc_id"], "revision": 0, "shapes": shapes}
        started = time.perf_counter()
        first = submit("create_shapes_batch", args, "batch")
        result = poll(first)
        assert result["state"] == "succeeded" and result["data"]["created_count"] == 1695, result
        replay = submit("create_shapes_batch", args, "batch")
        assert replay.status_code == 200 and replay.json()["id"] == first.json()["id"] and replay.json()["replay"]
        assert poll(replay)["data"]["revision"] == 1
        print("REST seconds", round(time.perf_counter() - started, 3), "count", 1695, "same job replay", True)
    assert app.Documents.Count == before
    print("Open document count preserved", before)


if __name__ == "__main__":
    main()
