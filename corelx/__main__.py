import argparse
import json
import sys
from pathlib import Path

from .config import parser, worker
from .catalog import DESCRIPTIONS
from .model import BATCH_BYTES, COLOR_EFFECT_MODELS, CURVE_MODELS, Fault, GEOMETRY_MODELS, MODELS, READ, TEXT_MODELS, validate
from .editing import EDITS


class CliParser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({"ok": False, "error": {"code": "INVALID_USAGE",
              "message": "Invalid command line. Use --help or --list for available operations."}}))
        self.exit(2)


def batch_input(value, write):
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise ValueError()
    has_target = False
    has_shape = False
    has_template = False
    for entry in value:
        if not isinstance(entry, dict) or set(entry) != {"operation", "args"}:
            raise ValueError()
        op, params = entry["operation"], entry["args"]
        if not isinstance(params, dict):
            raise ValueError()
        if params.get("asset") == "@last":
            if op != "open_template_copy" or not has_template:
                raise ValueError()
            params = {**params, "asset": "template"}
        if params.get("shape_id") == "@last":
            if not has_shape or params.get("doc_id") != "@last":
                raise ValueError()
            params = {**params, "shape_id": 1}
        if params.get("doc_id") == "@last":
            if not has_target:
                raise ValueError()
            params = {**params, "doc_id": "0"*32, "revision": 0}
        validate(op, params, write)
        has_template = op == "save_as"
        has_shape = op in EDITS or op in CURVE_MODELS or op in (set(GEOMETRY_MODELS) - {"repeat_shapes"}) or op in TEXT_MODELS or op in COLOR_EFFECT_MODELS or op in {"create_rectangle", "create_text", "inspect_owned_shape",
            "move_to_layer", "group_shapes", "name_shape", "import_asset", "powerclip", "create_paragraph",
            "format_text", "move_node", "boolean_shapes", "offset_contour", "gradient_fill",
            "set_transparency", "set_pen_style", "rasterize_copy", "bitmap_effect_copy", "fit_text_to_frame",
            "set_outline_arrow", "place_text_inside", "clone_shape", "extrude_shape", "distort_shape", "clear_effect"}
        if op in {"create_document", "open_template_copy"} or "doc_id" in params:
            has_target = True
    return value


def main():
    p = parser("Local CorelDRAW test operations. Use batch to retain document handles.", CliParser)
    p.add_argument("operation", nargs="?", choices=[*MODELS, "batch"])
    inputs = p.add_mutually_exclusive_group()
    inputs.add_argument("--input", type=Path, help="Local UTF-8 JSON arguments or batch array.")
    inputs.add_argument("--args", help="Inline JSON object.")
    inputs.add_argument("--stdin", action="store_true", help="Read one JSON value from stdin.")
    p.add_argument("--list", action="store_true", help="List operations and write requirements offline.")
    p.add_argument("--schema", action="store_true", help="Print operation input schema offline.")
    a = p.parse_args()
    if a.list:
        print(json.dumps([{"name": k, "read_only": k in READ, "description": v} for k, v in DESCRIPTIONS.items()], separators=(",", ":")))
        return 0
    if not a.operation:
        p.error("choose an operation or --list")
    if a.schema and a.operation == "batch":
        p.error("batch accepts an array of {operation,args}; use --schema for each operation")
    if a.schema and a.operation in MODELS:
        print(json.dumps(MODELS[a.operation].model_json_schema(), ensure_ascii=False))
        return 0
    w = worker(a)
    wait_for_cleanup = True
    try:
        limit = BATCH_BYTES if a.operation in ("batch", "create_shapes_batch") else 65536
        if a.input:
            with a.input.open(encoding="utf-8-sig") as stream:
                raw = stream.read(limit + 1)
        elif a.stdin:
            raw = sys.stdin.read(limit + 1)
        else:
            raw = a.args if a.args is not None else "{}"
        if len(raw.encode("utf-8")) > limit:
            raise ValueError()
        value = json.loads(raw)
        if a.operation == "batch":
            steps, last = [], {}
            for entry in batch_input(value, a.allow_test_write):
                params = entry["args"]
                if params.get("asset") == "@last":
                    params = {**params, "asset": last["template_asset"]}
                if params.get("shape_id") == "@last":
                    params = {**params, "shape_id": last["shape_id"]}
                if params.get("doc_id") == "@last":
                    params = {**params, "doc_id": last["doc_id"], "revision": last["revision"]}
                result = w.call(entry["operation"], params)
                steps.append(result)
                if not result["ok"]:
                    break
                if "doc_id" in result["data"]:
                    last = result["data"]
            report = {"ok": result["ok"], "steps": steps}
        else:
            result = report = w.call(a.operation, value)
        wait_for_cleanup = result.get("error", {}).get("code") != "TIMEOUT"
        print(json.dumps(report, ensure_ascii=True, separators=(",", ":")))
        if result["ok"]:
            return 0
        return 2 if result["error"]["code"] in {"INVALID", "UNKNOWN_OPERATION", "READ_ONLY", "NOT_OWNED", "PATH", "STALE"} else 1
    except Fault as e:
        print(json.dumps({"ok": False, "error": {"code": e.code, "message": str(e)}}))
        return 2
    except (ValueError, RecursionError, KeyError, OSError):
        print(json.dumps({"ok": False, "error": {"code": "INVALID", "message": "Invalid JSON input or batch reference."}}))
        return 2
    finally:
        # A successful CLI reply must not race the STA's document verification
        # and cleanup. An unknown in-flight timeout still must not wait forever.
        w.close(wait=wait_for_cleanup)


if __name__ == "__main__":
    sys.exit(main())
