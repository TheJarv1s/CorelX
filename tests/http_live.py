"""Explicit loopback socket -> STA -> installed CorelDRAW acceptance test."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
import json
import secrets
import socket
import subprocess
import sys
import threading
import time
import unittest

import httpx
import uvicorn

from corelx.jobs import Jobs
from corelx.rest import application
from corelx.service import Service
from corelx.worker import Worker


@contextmanager
def local_server(write, activate=True):
    token = secrets.token_urlsafe(32)
    w = Worker(partial(Service, write=write, activate=activate, discard=True))
    jobs = Jobs(w, write=write, unknown_after=0.005)
    app = application(jobs, token)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, proxy_headers=False, ws="none", log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("HTTP startup failed")
                time.sleep(0.02)
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                              headers={"Authorization": "Bearer " + token}) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join(30)
            w.close()
            if thread.is_alive():
                raise RuntimeError("HTTP shutdown is incomplete")


class HttpLive(unittest.TestCase):
    def poll(self, c, reply, states=None, timeout=60):
        self.assertIn(reply.status_code, [200, 202])
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = c.get(reply.json()["location"]).json()
            if states is not None:
                states.add(status["state"])
            if status["state"] in {"succeeded", "failed"}:
                return status
            time.sleep(min(timeout, 0.03))
        raise TimeoutError("Client deadline elapsed. Outcome unknown.")

    def test_roundtrip(self):
        def read(c, op, args=None):
            result = self.poll(c, c.post("/v1/jobs", json={"operation": op, "args": args or {}}))
            self.assertEqual(result["state"], "succeeded", result)
            return result["data"]

        with local_server(False) as client:
            info = read(client, "health")
            before = read(client, "list_documents")
            print("HTTP Corel", info)
            self.assertEqual(info["version"], "Version 26.2.0.170")
            response = client.post("/v1/jobs", json={"operation": "create_document", "args": {}})
            self.assertEqual(response.json()["error"]["code"], "READ_ONLY")

        with local_server(True) as client:
            instance = client.get("/v1/operations").json()["instance"]
            def submit(op, args, key):
                return client.post("/v1/jobs", json={"operation": op, "args": args},
                                   headers={"Idempotency-Key": key, "X-CorelX-Instance": instance})

            sheet = {"width_mm": 80, "height_mm": 60}
            with ThreadPoolExecutor(4) as pool:
                replies = list(pool.map(lambda _: submit("create_document", sheet, "demo"), range(4)))
            self.assertEqual(sorted(r.status_code for r in replies), [200, 200, 200, 202])
            self.assertEqual(len({r.json()["id"] for r in replies}), 1)
            created = self.poll(client, replies[0])
            self.assertEqual(created["state"], "succeeded", created)
            self.assertEqual(read(client, "health")["documents"], info["documents"] + 1)
            other = subprocess.run([sys.executable, "-m", "corelx", "--activate", "health"],
                                   capture_output=True, timeout=10)
            self.assertEqual((other.returncode, json.loads(other.stdout)["error"]["code"]), (1, "OWNER_BUSY"))
            self.assertEqual(submit("create_document", {**sheet, "width_mm": 90}, "demo").status_code, 409)
            rect = dict(doc_id="f"*32, revision=0, x_mm=1, y_mm=2, width_mm=5, height_mm=7)
            rejected = self.poll(client, submit("create_rectangle", rect, "foreign"))
            self.assertEqual(rejected["error"]["code"], "NOT_OWNED")
            doc = created["data"]
            target = {"doc_id": doc["doc_id"], "revision": doc["revision"]}
            shape = self.poll(client, submit("create_rectangle", {**rect, **target}, "rectangle"))
            self.assertEqual(shape["state"], "succeeded", shape)
            target.update(revision=shape["data"]["revision"], stem="geometry")
            receipt = submit("save_as", target, "master")
            with self.assertRaises(TimeoutError):
                self.poll(client, receipt, timeout=0.005)
            replay = submit("save_as", target, "master")
            self.assertEqual(replay.json()["id"], receipt.json()["id"])
            states = set()
            saved = self.poll(client, receipt, states)
            self.assertIn("outcome_unknown", states)
            self.assertEqual(saved["state"], "succeeded", saved)
            self.assertTrue(saved["data"]["reopened"])
            for op, options in [("export_pdf", {"preset": "synthetic-proof"}), ("export_preview", {"dpi": 96})]:
                target["revision"] = saved["data"]["revision"]
                saved = self.poll(client, submit(op, {**target, **options}, op))
                self.assertEqual(saved["state"], "succeeded", saved)
                self.assertTrue(Path(saved["data"]["path"]).is_file())
                if op == "export_pdf":
                    self.assertEqual(saved["data"]["pages"], 1)
                else:
                    self.assertEqual(saved["data"]["pixels"], [302, 227])
            self.assertEqual(read(client, "health")["documents"], info["documents"] + 1)
        with local_server(False) as client:
            self.assertEqual(read(client, "list_documents"), before)
            self.assertEqual(read(client, "health"), info)
            self.assertEqual(client.get(receipt.json()["location"]).status_code, 404)
        with local_server(True) as client:
            stale = client.post("/v1/jobs", json={"operation": "create_document", "args": sheet},
                                headers={"Idempotency-Key": "demo", "X-CorelX-Instance": instance})
            self.assertEqual((stale.status_code, stale.json()["error"]["code"]), (409, "INSTANCE"))
            self.assertEqual(read(client, "health"), info)
