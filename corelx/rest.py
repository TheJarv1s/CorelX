"""Loopback HTTP job API, intended for one trusted local operator."""
from contextlib import asynccontextmanager
import hmac
import json
import math
import os
import re

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.routing import Route
import uvicorn

from .catalog import catalog
from .config import parser, worker
from .jobs import Jobs
from .model import BATCH_BYTES, Fault


HTTP_STATUS = {"UNKNOWN_OPERATION": 404, "READ_ONLY": 403, "INVALID": 422, "KEY_REQUIRED": 428,
               "KEY_CONFLICT": 409, "INSTANCE": 409, "BUSY": 429, "REGISTRY_FULL": 503, "STOPPED": 503}


def error(code, message, status):
    return JSONResponse({"ok": False, "error": {"code": code, "message": message}}, status_code=status)


def application(jobs, token):
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ValueError("Set CORELX_HTTP_TOKEN to a random 32–128 character URL-safe token.")

    async def operations(request):
        return JSONResponse({"instance": jobs.instance, "test_write": jobs.write, "operations": catalog()})

    async def submit(request):
        media = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if media != "application/json":
            return error("MEDIA_TYPE", "Use application/json.", 415)
        body = bytearray()
        async for part in request.stream():
            if len(body) + len(part) > BATCH_BYTES:
                return error("TOO_LARGE", "Request exceeds 10 MiB.", 413)
            body.extend(part)
        try:
            command = json.loads(body)
        except (ValueError, RecursionError):
            if len(body) > 65536:
                return error("TOO_LARGE", "Non-batch request exceeds 64 KiB.", 413)
            return error("INVALID_JSON", "Invalid JSON body.", 400)
        if len(body) > 65536 and (not isinstance(command, dict) or command.get("operation") != "create_shapes_batch"):
            return error("TOO_LARGE", "Non-batch request exceeds 64 KiB.", 413)
        if not isinstance(command, dict) or set(command) != {"operation", "args"}:
            return error("INVALID", "Expected an object with operation and args.", 422)
        job, replay = jobs.submit(command["operation"], command["args"], request.headers.get("idempotency-key"),
                                  request.headers.get("x-corelx-instance"))
        location = "/v1/jobs/" + job.id
        return JSONResponse({**jobs.status(job), "replay": replay, "location": location},
                            status_code=200 if replay else 202, headers={"Location": location})

    async def status(request):
        job = jobs.jobs.get(request.path_params["job_id"])
        if job is None:
            return error("NOT_FOUND", "Unknown job in this server instance.", 404)
        return JSONResponse(jobs.status(job))

    async def fault(request, exc):
        return error(exc.code, str(exc), HTTP_STATUS.get(exc.code, 400))

    async def routing_error(request, exc):
        return error("HTTP_ERROR", str(exc.detail), exc.status_code)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            jobs.worker.close(wait=True)

    app = Starlette(routes=[Route("/v1/operations", operations), Route("/v1/jobs", submit, methods=["POST"]),
                            Route("/v1/jobs/{job_id}", status)], lifespan=lifespan,
                    exception_handlers={Fault: fault, HTTPException: routing_error})

    # Apply before routing, including errors and redirects. No CORS, proxies or non-loopback hosts.
    async def local(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        headers = dict(scope["headers"])
        host = headers.get(b"host", b"")
        peer = scope.get("client")
        if (not peer or peer[0] != "127.0.0.1" or b"origin" in headers or
                not re.fullmatch(rb"127\.0\.0\.1(?::[0-9]{1,5})?", host)):
            response = error("LOCAL_ONLY", "Local non-browser clients only.", 403)
        elif not hmac.compare_digest(headers.get(b"authorization", b""), b"Bearer " + token.encode("ascii")):
            response = error("UNAUTHORIZED", "Valid local bearer token required.", 401)
        else:
            return await app(scope, receive, send)
        await response(scope, receive, send)
    return local


def main():
    p = parser("CorelX local HTTP API (IPv4 loopback only).")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--unknown-after", type=float, default=60, help="Seconds running before status indicates unknown outcome.")
    args = p.parse_args()
    if not 1 <= args.port <= 65535 or not math.isfinite(args.unknown_after) or args.unknown_after <= 0:
        p.error("invalid port or timeout")
    w = worker(args)
    try:
        try:
            app = application(Jobs(w, write=args.allow_test_write, unknown_after=args.unknown_after),
                              os.environ.get("CORELX_HTTP_TOKEN", ""))
        except ValueError as exc:
            p.error(str(exc))
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False,
                    ws="none", limit_concurrency=64, server_header=False)
    finally:
        w.close()


if __name__ == "__main__":
    main()
