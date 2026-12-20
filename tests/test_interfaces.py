from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
import time
import unittest
from unittest.mock import Mock

import httpx

from corelx.__main__ import batch_input
from corelx.jobs import Jobs
from corelx.model import Fault, MODELS
from corelx.rest import application
from corelx.worker import Ticket, Worker


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.w = Mock()
        self.w.submit.side_effect = lambda *_: Ticket()
        self.jobs = Jobs(self.w, write=True, capacity=2)

    def test_parallel_replay(self):
        def create(n):
            return self.jobs.submit("create_document", {"width_mm": 80, "height_mm": 50}, "one", self.jobs.instance)
        with ThreadPoolExecutor(6) as pool:
            jobs = list(pool.map(create, range(16)))
        self.w.submit.assert_called_once()
        self.assertEqual(len({job.id for job, replay in jobs}), 1)
        self.assertEqual(sum(not replay for job, replay in jobs), 1)
        with self.assertRaisesRegex(Fault, "different arguments"):
            self.jobs.submit("create_document", {"width_mm": 50, "height_mm": 50}, "one", self.jobs.instance)

    def test_restart_and_missing_key(self):
        data = {"width_mm": 2, "height_mm": 3}
        for key, instance, code in [(None, None, "KEY_REQUIRED"), ("a", None, "INSTANCE"),
                                    ("a", Jobs(self.w).instance, "INSTANCE")]:
            with self.assertRaises(Fault) as ctx:
                self.jobs.submit("create_document", data, key, instance)
            self.assertEqual(ctx.exception.code, code)
        self.w.submit.assert_not_called()

    def test_history_full_replay_survives(self):
        job, _ = self.jobs.submit("health", {}, "first", self.jobs.instance)
        self.jobs.submit("health", {})
        with self.assertRaisesRegex(Fault, "history full"):
            self.jobs.submit("health", {})
        self.assertEqual(self.jobs.submit("health", {}, "first", self.jobs.instance), (job, True))

    def test_status_tracks_actual_completion(self):
        job, _ = self.jobs.submit("health", {})
        self.assertEqual(self.jobs.status(job)["state"], "queued")
        job.ticket.set_running_or_notify_cancel()
        job.ticket.started_at = time.monotonic()
        self.assertEqual(self.jobs.status(job)["state"], "running")
        job.ticket.started_at -= 61
        self.assertEqual(self.jobs.status(job)["state"], "outcome_unknown")
        job.ticket.set_result({"documents": 0})
        self.assertEqual(self.jobs.status(job)["state"], "succeeded")

    def test_bounded_queue_and_cancel(self):
        started, release = Event(), Event()
        service = Mock()
        def execute(*_):
            started.set()
            release.wait(5)
        service.execute.side_effect = execute
        worker = Worker(lambda: service, lambda: nullcontext(Mock()))
        try:
            jobs = Jobs(worker)
            running, _ = jobs.submit("health", {})
            self.assertTrue(started.wait(2))
            queued = [jobs.submit("health", {})[0] for _ in range(32)]
            with self.assertRaisesRegex(Fault, "Queue is full"):
                jobs.submit("health", {})
            worker.stop()
            self.assertTrue(all(jobs.status(j)["error"]["code"] == "STOPPED" for j in queued))
            self.assertEqual(jobs.status(running)["state"], "running")
        finally:
            release.set()
            worker.close()

    def test_batch_preflight(self):
        data = [{"operation": "create_document", "args": {"width_mm": 40, "height_mm": 50}},
                {"operation": "export_pdf", "args": {"doc_id": "@last", "stem": "../x", "preset": "synthetic-proof"}}]
        with self.assertRaisesRegex(Fault, "Invalid"):
            batch_input(data, True)


class ShapeAliasTests(unittest.TestCase):
    def test_requires_shape_from_previous_step_and_same_document_alias(self):
        create = {"operation": "create_document", "args": {"width_mm": 80, "height_mm": 50}}
        ellipse = {"operation": "create_ellipse", "args": {"doc_id": "@last", "width_mm": 8,
                   "height_mm": 5, "x_mm": 1, "y_mm": 1}}
        fill = {"operation": "set_fill", "args": {"doc_id": "@last", "shape_id": "@last", "color": None}}
        self.assertEqual(len(batch_input([create, ellipse, fill], True)), 3)
        with self.assertRaises(ValueError):
            batch_input([create, fill], True)
        with self.assertRaises(ValueError):
            batch_input([create, ellipse, {"operation": "health", "args": {}}, fill], True)
        with self.assertRaises(ValueError):
            batch_input([create, ellipse, {"operation": "set_fill", "args": {
                **fill["args"], "doc_id": "1"*32, "revision": 0}}], True)


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.jobs = Jobs(Mock(), write=False)
        self.jobs.worker.submit.side_effect = lambda *_: Ticket()
        secret = "local-test-only-" * 3
        self.client = httpx.AsyncClient(base_url="http://127.0.0.1",
            transport=httpx.ASGITransport(app=application(self.jobs, secret), client=("127.0.0.1", 10)),
            headers={"Authorization": "Bearer " + secret})
        self.addAsyncCleanup(self.client.aclose)

    async def test_access(self):
        for headers, code in [({"Authorization": "no"}, 401), ({"Host": "invalid"}, 403),
                              ({"Origin": "http://localhost"}, 403)]:
            r = await self.client.get("/v1/operations", headers=headers)
            self.assertEqual(r.status_code, code)
        r = await self.client.get("/v1/operations")
        self.assertEqual({op["name"] for op in r.json()["operations"]}, set(MODELS))

    async def test_bad_requests(self):
        for body, code in [({"operation": "health", "args": {"extra": 1}}, 422),
                           ({"operation": "exec", "args": {}}, 404),
                           ({"operation": "create_document", "args": {}}, 403),
                           ({"operation": "health", "args": {}, "path": "x"}, 422)]:
            r = await self.client.post("/v1/jobs", json=body)
            self.assertEqual(r.status_code, code, r.text)
        self.assertEqual((await self.client.post("/v1/jobs", content=b"bad")).status_code, 415)
        r = await self.client.post("/v1/jobs", content="x"*65537, headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 413)
        self.jobs.worker.submit.assert_not_called()

    async def test_poll_failed_job(self):
        r = await self.client.post("/v1/jobs", json={"operation": "health", "args": {}})
        self.assertEqual(r.status_code, 202)
        self.jobs.jobs[r.json()["id"]].ticket.set_exception(Fault("COM_UNAVAILABLE", "offline"))
        done = (await self.client.get(r.headers["Location"])).json()
        self.assertEqual((done["state"], done["error"]["code"]), ("failed", "COM_UNAVAILABLE"))
        self.assertNotIn("data", done)
        self.assertEqual((await self.client.get("/v1/jobs/absent")).status_code, 404)
