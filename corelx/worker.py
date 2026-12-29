import gc
import logging
import sys
from concurrent.futures import Future, TimeoutError
from queue import Empty, Full, Queue
from threading import Lock, Thread
from time import monotonic

from .model import (
    Fault, MODELS, DIAGNOSTIC_MODELS, CDR_EDIT_MODELS, CURVE_MODELS,
    GEOMETRY_MODELS, TEXT_MODELS, COLOR_EFFECT_MODELS,
)
from .service import Service


class Apartment:
    def __enter__(self):
        self.com = None
        if sys.platform != "win32":
            return self
        try:
            import pythoncom
        except ModuleNotFoundError:
            return self
        self.com = pythoncom
        self.com.CoInitializeEx(self.com.COINIT_APARTMENTTHREADED)
        return self

    def pump(self):
        if self.com is not None:
            self.com.PumpWaitingMessages()

    def __exit__(self, *_):
        gc.collect()
        if self.com is not None:
            self.com.CoUninitialize()


class Ticket(Future):
    started_at = None


LONG_OPERATIONS = {"open_template_copy", "impose_grid", "sort_named_groups", "document_tree",
                   "preflight_document", "save_as", "export_preview", "export_pdf", "export_svg",
                   "publish_pdf", "publish_series", "create_shapes_batch"} | set(DIAGNOSTIC_MODELS) | set(CDR_EDIT_MODELS) | set(CURVE_MODELS) | set(GEOMETRY_MODELS) | set(TEXT_MODELS) | set(COLOR_EFFECT_MODELS)


class Worker:
    def __init__(self, make_service=Service, apartment=Apartment, timeout=60):
        self.queue = Queue(32)
        self.lock = Lock()
        self.stopped = False
        self.timeout = timeout
        self.thread = Thread(target=self._run, args=(make_service, apartment), daemon=True, name="CorelX-STA")
        self.thread.start()

    def _run(self, factory, apartment):
        try:
            with apartment() as sta:
                service = factory()
                try:
                    while True:
                        sta.pump()
                        with self.lock:
                            if self.stopped:
                                break
                        try:
                            job = self.queue.get(timeout=0.05)
                        except Empty:
                            continue
                        op, args, future = job
                        with self.lock:
                            if self.stopped or not future.set_running_or_notify_cancel():
                                if not future.done():
                                    future.cancel()
                                continue
                            future.started_at = monotonic()
                        name = op if isinstance(op, str) and op in MODELS else "unknown"
                        try:
                            result = service.execute(op, args)
                        except Fault as e:
                            status = e.code
                            future.set_exception(Fault(e.code, str(e)))
                        except Exception as e:
                            hr = getattr(e, "hresult", None)
                            status = "COM_ERROR" if hr is not None else "FAILED"
                            suffix = f" (0x{hr & 0xffffffff:08X})" if hr is not None else ""
                            logging.error("op=%s status=%s", name, status)
                            future.set_exception(Fault(status, "Operation failed. Inspect test state." + suffix))
                        else:
                            status = "ok"
                            future.set_result(result)
                        logging.info("op=%s status=%s", name, status)
                finally:
                    service.close()
                    del service
        finally:
            self.stop()

    def stop(self):
        with self.lock:
            self.stopped = True
            while True:
                try:
                    self.queue.get_nowait()[2].cancel()
                except Empty:
                    break

    def close(self, *, wait=False):
        self.stop()
        self.thread.join(timeout=60 if wait else 3)

    def submit(self, op, args):
        future = Ticket()
        with self.lock:
            if self.stopped:
                raise Fault("STOPPED", "Restart the worker after inspecting test state.")
            try:
                self.queue.put_nowait((op, args, future))
            except Full:
                raise Fault("BUSY", "Queue is full.") from None
        return future

    def call(self, op, args):
        try:
            future = self.submit(op, args)
            try:
                timeout = self.timeout
                if op == "publish_series" and isinstance(args, dict) and isinstance(args.get("rows"), list):
                    timeout *= max(1, min(12, len(args["rows"])))
                if op == "create_shapes_batch":
                    # Thousands of optional StaticIDs or native CMYK assignments cost extra COM calls.
                    timeout *= 10
                data = future.result(timeout)
            except TimeoutError:
                cancelled = future.cancel()
                if op in LONG_OPERATIONS:
                    if cancelled:
                        raise Fault("TIMEOUT", "Queued request cancelled.")
                    # An in-flight COM call can still publish files. Keep the STA and return its actual outcome.
                    logging.info("op=%s status=WAITING_FOR_COM", op)
                    return {"ok": True, "data": future.result()}
                self.stop()
                raise Fault("TIMEOUT", "Queued request cancelled." if cancelled else
                            "In-flight result unknown. Inspect CorelDRAW before retrying.")
            return {"ok": True, "data": data}
        except Exception as e:
            code = e.code if isinstance(e, Fault) else "STOPPED"
            if code in {"BUSY", "STOPPED", "TIMEOUT"}:
                logging.info("request status=%s", code)
            return {"ok": False, "error": {"code": code, "message": str(e) if isinstance(e, Fault) else "Worker stopped."}}
