"""Compact AXI discovery and guarded, one-process CorelDRAW workflows."""
import argparse
from functools import partial
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys

from toon_format import dumps as toon
from .axi import version
from .axi_context import DESCRIPTION, GUIDANCE, setup
from .axi_receipts import Receipts, ReceiptError
from .catalog import DESCRIPTIONS
from .model import BATCH_BYTES, Fault, MODELS, READ, validate
from .__main__ import batch_input
from .service import Service
from .storage import plain
from .worker import Worker

DIRECT = {op for op in READ if "doc_id" not in MODELS[op].model_fields}
COMMANDS = {"documents": "list_documents", "inspect": "inspect_document",
            "shapes": "list_shapes", "fonts": "list_fonts", "assets": "list_assets",
            "health": "health"}
ROOT_FLAGS = ("--version", "-v", "-V", "--help", "-h")


class Usage(Fault):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        valid = [flag for action in self._actions for flag in action.option_strings]
        raise Usage("INVALID_USAGE", message + ". Available flags: " + ", ".join(valid))


def output_flags(p):
    p.add_argument("--format", choices=("toon", "json"), default="toon", help="Output format (default: toon).")
    p.add_argument("--full", action="store_true", help="Return untruncated data.")


def page_flags(p, maximum=100, default=20):
    p.add_argument("--offset", type=int, default=0, help="Zero-based result offset (default: 0).")
    p.add_argument("--limit", type=int, default=default, help=f"Page size: 1 to {maximum} (default: {default}).")


def connection_flags(p):
    p.add_argument("--activate", action="store_true", help="Explicitly allow CorelDRAW activation.")
    p.add_argument("--cdr-file", help="Explicitly grant a trusted local CDR copy source.")
    p.add_argument("--allow-legacy-cdr", action="store_true", help="Allow trusted legacy CDR when explicitly granted.")
    p.add_argument("--allow-font-substitution", action="store_true", help="Allow temporary missing-font substitution.")


def input_flags(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument("--input", type=Path, help="UTF-8 JSON input file.")
    g.add_argument("--args", help="Inline JSON value.")
    g.add_argument("--stdin", action="store_true", help="Read JSON from stdin (noninteractive).")


def build_parser():
    p = Parser(prog="corelx-axi", description=DESCRIPTION, epilog="Run with no arguments for live status. Use operations to discover all CorelX operations.")
    p.add_argument("--version", "-v", "-V", action="version", version=version())
    sc = p.add_subparsers(dest="command", required=True, metavar="COMMAND")
    def add(name, description, example):
        sub = sc.add_parser(name, help=description, description=description, epilog="Example: corelx-axi " + example)
        output_flags(sub)
        return sub
    home = add("home", "Display live connection and workspace status without changing artwork.", "home")
    home.add_argument("--activate", action="store_true", help="Explicitly allow activation.")
    context = add("context", "Compact read-only context for this workspace; never activates CorelDRAW.", "context")
    context.add_argument("--hook-json", action="store_true", help="Emit SessionStart additionalContext JSON instead of TOON.")
    ops = add("operations", "Find available operations and access mode.", "operations --query powerclip --limit 10")
    ops.add_argument("--query", default="", help="Case-insensitive name or description substring.")
    ops.add_argument("--access", choices=("read", "write"), help="Filter by operation access.")
    ops.add_argument("--fields", help="Comma-separated name,access,description.")
    page_flags(ops, default=30)
    schema = add("schema", "Describe the input contract of one operation.", "schema impose_grid --full --format json")
    schema.add_argument("operation", choices=sorted(MODELS), metavar="OPERATION")
    read = add("read", "Run a read-only operation that does not require an owned document.", "read list_shapes --args '{\"document_index\":1}'")
    read.add_argument("operation", choices=sorted(MODELS), metavar="OPERATION")
    input_flags(read)
    read.add_argument("--activate", action="store_true", help="Explicitly allow activation.")
    read.add_argument("--cdr-file", help="Grant a trusted local CDR (list_assets only).")
    for name, op in COMMANDS.items():
        sub = add(name, DESCRIPTIONS[op], name + (" 1 --page 1" if name in {"inspect", "shapes"} else ""))
        sub.add_argument("--activate", action="store_true", help="Explicitly allow activation.")
        if name == "assets":
            sub.add_argument("--cdr-file", help="Grant a trusted local CDR.")
        if name in {"documents", "inspect", "shapes", "fonts"}:
            page_flags(sub)
        if name in {"inspect", "shapes"}:
            sub.add_argument("document_index", type=int, help="Immediate live document index.")
            sub.add_argument("--page", type=int, default=1, help="Page index (default: 1).")
        if name == "fonts":
            sub.add_argument("--query", default="", help="Font name substring.")
        if name in {"documents", "inspect", "shapes"}:
            fields = {"documents":"document_index,name","inspect":"name,shapes","shapes":"shape_id,type,bounds_mm"}[name]
            sub.add_argument("--fields", help="Comma-separated list row fields: " + fields)
    batch = add("batch", "Preview or execute a validated batch on independent owned documents.", "batch --input plan.json --confirm --request-id job-1")
    input_flags(batch)
    connection_flags(batch)
    batch.add_argument("--confirm", action="store_true", help="Execute previewed work; default is dry-run.")
    batch.add_argument("--request-id", help="Unique, reusable receipt key, required for --confirm.")
    install = add("setup", "Preview/install explicit project-local session integration or on-demand skill.", "setup --target skill --confirm")
    install.add_argument("--target", required=True, choices=["skill","claude-code","codex","opencode","opencode-v1"])
    install.add_argument("--confirm", action="store_true", help="Write local integration files; default is preview.")
    p.command_parsers = sc.choices
    return p


def format_requested(argv):
    for i, token in enumerate(argv):
        if token == "--format=json" or (token == "--format" and i+1 < len(argv) and argv[i+1] == "json"):
            return "json"
    return "toon"


def emit(data, fmt):
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) if fmt == "json" else toon(data))


def fail(code, message, hint):
    return {"ok": False, "error": {"code": code, "message": str(message)}, "help": [hint]}


def hint_for(code, command, op=None):
    if code == "COM_UNAVAILABLE":
        return "Open supported CorelDRAW 2025 in the current Windows session, or pass --activate (e.g. corelx-axi health --activate)."
    if code in {"VERSION", "OWNER_BUSY", "PLATFORM"}:
        return "Open supported CorelDRAW 2025 in the current Windows session, then run corelx-axi health."
    if code in {"OUTCOME_UNKNOWN","TIMEOUT","MUTATION_UNCERTAIN","STALE","KEY_CONFLICT"}:
        return "Check actual workspace outputs and open documents with corelx-axi documents; do not blindly retry."
    if code == "KEY_REQUIRED":
        return "corelx-axi batch --input <plan.json> --confirm --request-id <unique-id>"
    if code in {"READ_ONLY", "SESSION"}:
        return "corelx-axi batch --input <plan.json> (preview first; use create_document or open_template_copy)"
    if op in MODELS:
        return f"corelx-axi schema {op} --full --format json"
    return f"corelx-axi {command} --help" if command else "corelx-axi operations"


def bound(value, path="", limits=None):
    if limits is None:
        limits = []
    if isinstance(value, str) and len(value) > 1000:
        limits.append({"field": path, "total_chars": len(value)})
        return value[:1000] + f" (truncated, {len(value)} chars total)"
    if isinstance(value, dict):
        return {k: bound(v, f"{path}.{k}" if path else k, limits) for k,v in value.items()}
    if isinstance(value, list):
        if len(value) > 100:
            limits.append({"field": path, "total_items": len(value)})
        return [bound(v, f"{path}[{i}]", limits) for i,v in enumerate(value[:100])]
    return value


def render_report(report, args):
    if args.full:
        return report
    limits = []
    result = bound(report, limits=limits)
    if limits:
        result["truncated"] = limits
        result.setdefault("help", []).append("Repeat this exact command with --full (same request ID for a confirmed batch).")
    return result


def read_value(a, default, limit):
    def reject_constant(_):
        raise ValueError("Non-finite JSON numbers")
    def unique_pairs(pairs):
        result = {}
        for k,v in pairs:
            if k in result:
                raise ValueError("Duplicate JSON field")
            result[k] = v
        return result
    if a.input:
        with a.input.open(encoding="utf-8-sig") as f:
            raw = f.read(limit+1)
    elif a.stdin:
        if sys.stdin.isatty():
            raise Usage("INVALID", "--stdin expects piped JSON, not an interactive terminal.")
        raw = sys.stdin.read(limit+1)
    elif a.args is not None:
        raw = a.args
    else:
        return default
    if len(raw.encode("utf-8")) > limit:
        raise Usage("LIMIT", "JSON input exceeds the operation byte limit.")
    return json.loads(raw, parse_constant=reject_constant, object_pairs_hook=unique_pairs)


def pagination(offset, limit, max_limit=100):
    if not 0 <= offset <= 100000 or not 1 <= limit <= max_limit:
        raise Usage("INVALID", "Expected offset 0..100000 and limit 1..100.")


def select_fields(value, allowed):
    if not value:
        return None
    fields = value.split(",")
    if len(fields) != len(set(fields)) or any(f not in allowed for f in fields):
        raise Usage("INVALID", "Allowed fields: " + ",".join(allowed))
    return fields


def project_root():
    return Path.cwd() / ".corelx-axi"


def list_hint(base, offset, limit, total):
    return [f"{base} --offset {offset + limit} --limit {limit}"] if offset + limit < total else []


def quote_hint(value):
    return value if re.fullmatch(r"[a-zA-Z0-9_-]+", value) else "<same-value>"


def operations(a):
    pagination(a.offset, a.limit)
    fields = select_fields(a.fields, ("name", "access", "description")) or ["name","access","description"]
    query = a.query.casefold()
    rows = [{"name": op, "access": "read" if op in READ else "write", "description": DESCRIPTIONS[op]}
            for op in sorted(MODELS)]
    rows = [r for r in rows if (not a.access or r["access"] == a.access)
            and query in (r["name"] + " " + r["description"]).casefold()]
    total = len(rows)
    items = [{k: r[k] for k in fields} for r in rows[a.offset:a.offset+a.limit]]
    base = "corelx-axi operations"
    if a.query:
        base += " --query " + quote_hint(a.query)
    if a.access:
        base += " --access " + a.access
    if a.fields:
        base += " --fields " + a.fields
    result = {"ok": True, "total": total, "count": len(items), "offset": a.offset, "items": items}
    if not items:
        result["message"] = "No matching operations on this page."
    result["help"] = list_hint(base, a.offset, a.limit, total) + ["corelx-axi schema <operation> --full"]
    return result


def schema(a):
    model = MODELS[a.operation]
    data = model.model_json_schema()
    result = {"ok": True, "name": a.operation, "access": "read" if a.operation in READ else "write",
              "description": DESCRIPTIONS[a.operation]}
    if a.full:
        result["schema"] = data
    else:
        required = set(data.get("required", []))
        result["fields"] = [{"name": k, "required": k in required, "type": field.get("type", "complex"),
                             "default": field.get("default")} for k,field in data.get("properties", {}).items()]
        result["help"] = [f"corelx-axi schema {a.operation} --full --format json"]
    return result


def make_worker(a, write=False, timeout=60):
    if os.name != "nt":
        raise Fault("PLATFORM", "Live operations require Windows and CorelDRAW 2025.")
    path = project_root() / "output"
    if write:
        plain(path)
    from .assets import Assets
    Assets(getattr(a, "cdr_file", None))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return Worker(partial(Service, write=write, activate=getattr(a, "activate", False),
                          discard=True, root=path, cdr_file=getattr(a, "cdr_file", None),
                          allow_legacy=getattr(a, "allow_legacy_cdr", False),
                          allow_fonts=getattr(a, "allow_font_substitution", False)), timeout=timeout)


def call_read(a, op, params):
    if op not in READ:
        raise Usage("READ_ONLY", "Use a confirmed batch for mutations.")
    if op not in DIRECT:
        raise Usage("SESSION", "This read needs a live owned document in a batch.")
    if getattr(a,"cdr_file",None) and op != "list_assets":
        raise Usage("INVALID_USAGE", "--cdr-file on read only applies to list_assets.")
    model = validate(op, params, False)
    fields = None
    row_keys = {"list_documents": ("document_index","name"),
                "inspect_document": ("name","shapes"), "list_shapes": ("shape_id","type","bounds_mm")}
    if getattr(a, "fields", None):
        fields = select_fields(a.fields, row_keys[op])
    w = make_worker(a)
    reply = None
    try:
        reply = w.call(op, params)
    finally:
        w.close(wait=not reply or reply.get("error", {}).get("code") != "TIMEOUT")
    if not reply["ok"]:
        return {**reply, "help": [hint_for(reply["error"]["code"], a.command, op)]}
    data = reply["data"]
    if fields:
        data["items"] = [{k:r[k] for k in fields} for r in data["items"]]
    result = {"ok": True, **data}
    if "total" in data:
        rows = data.get("items", data.get("fonts", data.get("arrowheads", [])))
        result["count"] = len(rows)
        if not rows:
            result["message"] = "No results on this page."
        if model.offset + model.limit < data["total"]:
            if a.command == "read":
                result["help"] = [f"corelx-axi read {op} --args <same-json-with-next-offset-{model.offset+model.limit}>"]
            else:
                base = "corelx-axi " + a.command
                if hasattr(a,"document_index"):
                    base += f" {a.document_index} --page {a.page}"
                if getattr(a,"query",""):
                    base += " --query " + quote_hint(a.query)
                if getattr(a,"fields",None):
                    base += " --fields " + a.fields
                if a.activate:
                    base += " --activate"
                result["help"] = list_hint(base, model.offset, model.limit, data["total"])
    elif op == "list_assets":
        result["total"] = len(data["assets"])
        if not data["assets"]:
            result["message"] = "No operator-approved assets in this session."
    if op == "list_documents" and result.get("count"):
        result.setdefault("help", []).append("corelx-axi inspect <document-index> --page 1")
    return result


def home(a):
    exe_path = Path(sys.argv[0]).absolute()
    if not exe_path.exists() and exe_path.with_suffix('.exe').is_file():
        exe_path = exe_path.with_suffix('.exe')
    if exe_path.suffix == '.py':
        exe_path = Path(sys.executable).absolute()
    exe = str(exe_path)
    home_dir = str(Path.home())
    if exe.casefold().startswith((home_dir + os.sep).casefold()):
        exe = "~" + exe[len(home_dir):]
    result = {"ok": True, "bin": exe, "description": DESCRIPTION, "version": version(),
              "operations": len(MODELS), "read": len(READ), "write": len(MODELS)-len(READ),
              "workspace_runs": 0}
    out = project_root() / "output"
    try:
        plain(out)
        if out.is_dir():
            result["workspace_runs"] = sum(1 for p in out.iterdir() if p.name.startswith("run-") and p.is_dir() and not p.is_symlink())
    except (OSError, Fault):
        result["workspace_runs"] = None
    try:
        w = make_worker(a, timeout=3)
        reply = None
        try:
            reply = w.call("health", {})
        finally:
            w.close(wait=not reply or reply.get("error", {}).get("code") != "TIMEOUT")
        result["connection"] = {"state":"connected", **reply["data"]} if reply["ok"] else {"state":"unavailable","code":reply["error"]["code"]}
    except Fault as e:
        result["connection"] = {"state":"unavailable", "code":e.code}
    result["help"] = GUIDANCE[:]
    if result["connection"]["state"] != "connected":
        result["help"].insert(0,"Open CorelDRAW 2025 and run corelx-axi health.")
    return result


def validate_plan(a, steps):
    if not isinstance(steps,list) or not steps:
        raise Usage("INVALID", "Expected a non-empty array of {operation,args} objects.")
    steps = batch_input(steps, True)
    owned = False
    for entry in steps:
        op, params = entry["operation"], entry["args"]
        if "doc_id" in MODELS[op].model_fields:
            if 'revision' in params and params.get('doc_id') == '@last':
                raise Usage('INVALID', 'Omit revision with doc_id @last; the active batch supplies it.')
            if not owned or params.get("doc_id") != "@last":
                raise Usage("SESSION", "Use doc_id @last after create_document or open_template_copy; external handles cannot be reused.")
        if op in {"create_document","open_template_copy"}:
            owned = True
    if a.allow_legacy_cdr and not a.cdr_file:
        raise Usage("INVALID", "--allow-legacy-cdr requires --cdr-file.")
    if a.request_id and not a.confirm:
        raise Usage("INVALID_USAGE", "--request-id requires --confirm.")
    return steps


def execute_steps(w, steps):
    last, results = {}, []
    for entry in steps:
        op, args = entry["operation"], dict(entry["args"])
        if args.get("asset") == "@last":
            args["asset"] = last["template_asset"]
        if args.get("shape_id") == "@last":
            args["shape_id"] = last["shape_id"]
        if args.get("doc_id") == "@last":
            args.update(doc_id=last["doc_id"], revision=last["revision"])
        reply = w.call(op,args)
        results.append({"operation": op, **reply})
        if not reply["ok"]:
            return {"ok":False,"steps":results,"error":reply["error"],"count":len(results),
                    "planned":len(steps),"handles_expired":True}
        if "doc_id" in reply["data"]:
            last = reply["data"]
    return {"ok":True,"steps":results,"count":len(results),"planned":len(steps),"handles_expired":True}


def batch(a):
    steps = validate_plan(a, read_value(a, None, BATCH_BYTES))
    if not a.confirm:
        return {"ok":True,"mode":"preview","count":len(steps),
                "steps":[{"index":i+1,"operation":s["operation"],"access":"read" if s["operation"] in READ else "write","args":s["args"]} for i,s in enumerate(steps)],
                "asset_source":a.cdr_file, "help":["Review the plan; rerun the same input with --confirm --request-id <unique-id>."]}
    if not a.request_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}",a.request_id):
        raise Usage("KEY_REQUIRED", "Confirmed batch requires a request ID of 1..96 letters, digits, underscores or hyphens.")
    # Reservation precedes any CorelDRAW call; finished receipts are historical.
    fingerprint = sha256(json.dumps({"steps":steps, "activate":a.activate,
        "cdr_file":str(Path(a.cdr_file).absolute()) if a.cdr_file else None,
        "legacy":a.allow_legacy_cdr,"fonts":a.allow_font_substitution,
        "manifest":os.environ.get("CORELX_ASSET_MANIFEST"),"version":version()},sort_keys=True,ensure_ascii=False,allow_nan=False).encode("utf-8")).hexdigest()
    ledger = Receipts(project_root())
    previous = ledger.reserve(a.request_id, fingerprint)
    if previous is not None:
        return {**previous, "mode":"replayed", "request_id":a.request_id}
    w, report = None, None
    try:
        w = make_worker(a, write=True)
        report = execute_steps(w, steps)
    except Fault as exc:
        report = fail(exc.code, str(exc), hint_for(exc.code, "batch"))
    except (KeyError, ValueError, OSError):
        report = fail("OUTCOME_UNKNOWN", "Batch interrupted; inspect actual workspace state.",
                      hint_for("OUTCOME_UNKNOWN", "batch"))
    finally:
        if w is not None:
            w.close(wait=not report or report.get("error",{}).get("code")!="TIMEOUT")
            if w.thread.is_alive():
                report = {**(report or {}), **fail('OUTCOME_UNKNOWN', 'CorelDRAW cleanup is not confirmed.', hint_for('OUTCOME_UNKNOWN','batch'))}
    if not report["ok"]:
        report.setdefault("help",[hint_for(report["error"]["code"],"batch")])
    else:
        report["help"] = ["Outputs are independent artifacts. To edit a saved CDR in another batch, grant that file with --cdr-file."]
    # Keep uncertain requests reserved; never manufacture a successful result.
    if report.get("error",{}).get("code") not in {"TIMEOUT","MUTATION_UNCERTAIN","OUTCOME_UNKNOWN","STOPPED"}:
        ledger.finish(a.request_id, report)
    return {**report,"mode":"executed","request_id":a.request_id}


def run(argv):
    if hasattr(sys.stdout,"reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stdin.reconfigure(encoding="utf-8")
    fmt = format_requested(argv)
    a = None
    if not argv or (argv[0].startswith("-") and argv[0] not in ROOT_FLAGS):
        argv = ["home", *argv]
    try:
        if argv and argv[0] in {"--version", "-v", "-V"} and len(argv) > 1:
            if "--help" in argv or "-h" in argv:
                argv = ["--help"]
            else:
                raise Usage("INVALID_USAGE", "Version flags require a bare invocation; use --help for commands.")
        parser = build_parser()
        a, unknown = parser.parse_known_args(argv)
        if unknown:
            parser.command_parsers[a.command].error('unrecognized arguments: ' + ' '.join(unknown))
        command = a.command
        if command in {"home","context"}:
            if getattr(a,"hook_json",False) and (a.format != "toon" or a.full):
                raise Usage("INVALID_USAGE","--hook-json cannot be combined with --format json or --full.")
            result = home(a)
            if getattr(a,"hook_json",False):
                print(json.dumps({"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":toon(result)}},ensure_ascii=False))
                return 0
        elif command == "operations":
            result = operations(a)
        elif command == "schema":
            result = schema(a)
        elif command == "setup":
            result = setup(Path.cwd(),a.target,a.confirm)
        elif command == "batch":
            result = batch(a)
        elif command == "read":
            result = call_read(a, a.operation, read_value(a,{},65536))
        else:
            op = COMMANDS[command]
            params = {name:getattr(a,name) for name in MODELS[op].model_fields if hasattr(a,name)}
            result = call_read(a,op,params)
        emit(render_report(result,a),a.format)
        return 0 if result["ok"] else 1
    except (Usage, Fault, ReceiptError) as e:
        command = a.command if a else (argv[0] if argv and not argv[0].startswith("-") else None)
        code = 2 if isinstance(e,Usage) or e.code in {"INVALID","UNKNOWN_OPERATION","READ_ONLY","SESSION","KEY_REQUIRED","KEY_CONFLICT","CONFIG","PATH","LIMIT","ASSET"} else 1
        emit(fail(e.code,str(e),hint_for(e.code,command,getattr(a,"operation",None))),fmt)
        return code
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError,OSError):
        emit(fail("INVALID","Invalid input or inaccessible local configuration.",hint_for("INVALID",getattr(a,"command",None))),fmt)
        return 2
    except sqlite3.Error:
        emit(fail("RECEIPT","Receipt storage failed; inspect existing results before retrying.",hint_for("OUTCOME_UNKNOWN","batch")),fmt)
        return 1
