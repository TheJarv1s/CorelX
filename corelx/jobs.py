"""One in-memory job registry per HTTP server. The worker owns the only execution queue."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from threading import Lock
from time import monotonic
from uuid import uuid4

from .model import Fault, READ, validate
from .worker import Ticket


@dataclass
class Job:
    id: str
    op: str
    ticket: Ticket


class Jobs:
    def __init__(self, worker, *, write=False, unknown_after=60, capacity=1024):
        self.worker = worker
        self.write = write
        self.unknown_after = unknown_after
        self.capacity = capacity
        self.instance = uuid4().hex
        self.jobs = {}
        self.keys = {}
        self.lock = Lock()

    def submit(self, op, args, key=None, instance=None):
        model = validate(op, args, self.write)
        preserve_style_defaults = op in {"create_rectangle", "create_ellipse", "create_path", "create_shapes_batch"}
        args = model.model_dump(exclude_unset=preserve_style_defaults)
        if op not in READ and not key:
            raise Fault("KEY_REQUIRED", "Writes require an Idempotency-Key.")
        if key is not None:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", key):
                raise Fault("INVALID", "Invalid Idempotency-Key.")
            if instance != self.instance:
                raise Fault("INSTANCE", "Instance changed or missing. Inspect prior outcome before retrying.")
        fingerprint = sha256(json.dumps([op, args], sort_keys=True, separators=(",", ":")).encode()).digest()
        with self.lock:
            if key in self.keys:
                previous, job = self.keys[key]
                if previous != fingerprint:
                    raise Fault("KEY_CONFLICT", "Key was already used with different arguments.")
                return job, True
            if len(self.jobs) >= self.capacity:
                raise Fault("REGISTRY_FULL", "Job history full. Finish outstanding jobs before restarting.")
            job = Job(uuid4().hex, op, self.worker.submit(op, args))
            self.jobs[job.id] = job
            if key:
                self.keys[key] = (fingerprint, job)
            return job, False

    def status(self, job):
        f = job.ticket
        info = {"id": job.id, "operation": job.op, "instance": self.instance}
        if not f.done():
            started = f.started_at
            state = "queued" if started is None else "running"
            if started is not None and monotonic() - started >= self.unknown_after:
                state = "outcome_unknown"
            return {**info, "state": state}
        if f.cancelled():
            return {**info, "state": "failed", "error": {"code": "STOPPED", "message": "Stopped before execution."}}
        failure = f.exception()
        if failure is not None:
            return {**info, "state": "failed", "error": {"code": failure.code, "message": str(failure)}}
        return {**info, "state": "succeeded", "data": f.result()}
