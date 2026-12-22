import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from corelx.draw import Draw, preview_size
from corelx.model import Fault, MODELS, READ
from corelx.service import Service
from corelx.storage import Storage
from corelx.worker import Worker


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.factory = Mock()
        self.s = Service(factory=self.factory, root=self.temp.name)

    def test_all_writes_require_opt_in(self):
        for op in MODELS.keys() - READ:
            with self.subTest(op=op), self.assertRaisesRegex(Fault, "allow-test-write"):
                self.s.execute(op, {})
        self.factory.assert_not_called()

    def test_no_arbitrary_code(self):
        for op in ["exec", "close", "delete", "Quit", "save", "__dict__"]:
            with self.assertRaisesRegex(Fault, "Unknown operation"):
                self.s.execute(op, {})
        self.factory.assert_not_called()

    def test_validate_before_com(self):
        self.s.write = True
        for bad in [True, float("nan"), float("inf"), 0, -1, 2001, "10"]:
            with self.assertRaisesRegex(Fault, "Invalid"):
                self.s.execute("create_document", {"width_mm": bad, "height_mm": 80})
        self.factory.assert_not_called()

    def test_bad_shape_query(self):
        for bad in [dict(limit=101), dict(offset=-1), dict(extra=1), dict(page=0)]:
            with self.assertRaisesRegex(Fault, "Invalid"):
                self.s.execute("list_shapes", {"document_index": 1, **bad})

    def test_handle_ownership_and_revision(self):
        self.s.write = True
        rect = dict(doc_id="b" * 32, revision=0, width_mm=1, height_mm=1, x_mm=0, y_mm=0)
        with self.assertRaisesRegex(Fault, "Unknown test"):
            self.s.execute("create_rectangle", rect)
        self.factory.assert_not_called()
        draw = self.factory.return_value
        draw.create.return_value.ActivePage.Shapes.Count = 0
        draw.rectangle.return_value = {"shape_id": 41}
        handle = self.s.execute("create_document", {"width_mm": 10, "height_mm": 12})
        rect["doc_id"] = handle["doc_id"]
        self.assertEqual(self.s.execute("create_rectangle", rect)["revision"], 1)
        with self.assertRaisesRegex(Fault, "stale"):
            self.s.execute("create_rectangle", rect)
        draw.rectangle.assert_called_once()

    def test_partial_failure_blocks_document(self):
        self.s.write = True
        draw = self.factory.return_value
        draw.create.return_value.ActivePage.Shapes.Count = 0
        draw.rectangle.side_effect = RuntimeError("partial failure")
        key = self.s.execute("create_document", {"width_mm": 5, "height_mm": 5})["doc_id"]
        rect = dict(doc_id=key, revision=0, width_mm=2, height_mm=2, x_mm=0, y_mm=0)
        with self.assertRaises(RuntimeError):
            self.s.execute("create_rectangle", rect)
        with self.assertRaisesRegex(Fault, "stale"):
            self.s.execute("create_rectangle", rect)

    def test_com_unavailable(self):
        self.factory.side_effect = Fault("COM_UNAVAILABLE", "offline")
        with self.assertRaisesRegex(Fault, "offline"):
            self.s.execute("health", {})
        self.assertEqual(self.s.documents, {})

    def test_default_attach_does_not_activate(self):
        import pythoncom
        with (patch("win32event.CreateMutex"), patch("win32api.GetLastError", return_value=0),
              patch("pythoncom.GetActiveObject", side_effect=pythoncom.com_error(-2147221021, "none", None, None)),
              patch("win32com.client.dynamic.Dispatch") as activate):
            with self.assertRaisesRegex(Fault, "800401E3"):
                Draw("attach")
            activate.assert_not_called()


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Storage(self.root)

    def publish(self, name, writer=None):
        return self.store.publish(name, ".pdf", writer or (lambda p: p.write_bytes(b"test")), lambda p: {})

    def test_no_overwrite(self):
        self.publish("proof")
        with self.assertRaisesRegex(Fault, "new output"):
            self.publish("proof")
        self.assertEqual((self.root / "proof.pdf").read_bytes(), b"test")

    def test_racing_writer_wins_without_clobber(self):
        def compete(stage):
            stage.write_bytes(b"ours")
            (self.root / "proof.pdf").write_bytes(b"theirs")
        with self.assertRaisesRegex(Fault, "new output"):
            self.publish("proof", compete)
        self.assertEqual((self.root / "proof.pdf").read_bytes(), b"theirs")

    def test_unsafe_names(self):
        for name in ["../escape", "a/b", r"a\b", "C:foo", "a.", "con", "aux", "LPT1", "x:stream", "."]:
            with self.subTest(name=name), self.assertRaises(Fault):
                self.publish(name)

    def test_reparse_ancestor(self):
        if os.name != "nt":
            self.skipTest("Windows junction")
        import subprocess
        target = self.root / "real"
        target.mkdir()
        link = self.root / "link"
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        try:
            with self.assertRaisesRegex(Fault, "reparse"):
                Storage(link / "new").directory()
            self.assertEqual(list(target.iterdir()), [])
        finally:
            link.rmdir()

    def test_failed_verification_never_publishes(self):
        def fail(_):
            raise Fault("VERIFY", "invalid file")
        with self.assertRaises(Fault):
            self.store.publish("out", ".png", lambda p: p.write_bytes(b"bad"), fail)
        self.assertEqual(list(self.root.iterdir()), [])


class PreviewTests(unittest.TestCase):
    def test_preview_budget(self):
        with self.assertRaises(Fault):
            preview_size(2000, 2000, 600)


class WorkerTests(unittest.TestCase):
    def make(self, fake, timeout=1):
        pump = Mock()
        w = Worker(lambda: fake, lambda: nullcontext(pump), timeout=timeout)
        self.addCleanup(w.close)
        return w

    def test_serialized_on_one_dedicated_thread(self):
        seen = []
        def execute(op, args):
            seen.append(threading.get_ident())
            time.sleep(0.005)
            return {"n": args["n"]}
        fake = Mock()
        fake.execute.side_effect = execute
        w = self.make(fake)
        with ThreadPoolExecutor(4) as pool:
            result = list(pool.map(lambda n: w.call("health", {"n": n})["data"]["n"], range(8)))
        self.assertEqual(result, list(range(8)))
        self.assertEqual(len(set(seen)), 1)
        self.assertNotEqual(seen[0], threading.get_ident())
        w.close()
        fake.close.assert_called_once()

    def test_timeout_quarantines_worker(self):
        event = threading.Event()
        fake = Mock()
        fake.execute.side_effect = lambda *_: event.wait(1)
        w = self.make(fake, 0.1)
        try:
            result = w.call("health", {})
            self.assertEqual(result["error"]["code"], "TIMEOUT")
            self.assertIn("unknown", result["error"]["message"])
            self.assertEqual(w.call("health", {})["error"]["code"], "STOPPED")
        finally:
            event.set()

    def test_unexpected_error_is_sanitized(self):
        fake = Mock()
        fake.execute.side_effect = RuntimeError("private customer text")
        with patch("corelx.worker.logging.exception") as log_exc:
            result = self.make(fake).call("health", {})
        self.assertEqual(result["error"]["code"], "FAILED")
        self.assertNotIn("customer", json.dumps(result))
        log_exc.assert_called_once_with("op=%s status=%s", "health", "FAILED")

    def test_close_wait_uses_finite_timeout(self):
        fake = Mock()
        w = self.make(fake)
        w.thread = Mock()
        w.close(wait=True)
        w.thread.join.assert_called_once_with(timeout=5)

    def test_stop_handles_concurrent_queue_drain(self):
        from queue import Empty
        fake = Mock()
        w = self.make(fake)
        w.queue = Mock()
        w.queue.empty.return_value = False
        w.queue.get_nowait.side_effect = Empty()
        w.stop()
        self.assertTrue(w.stopped)
