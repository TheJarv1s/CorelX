"""Run the original read/geometry proof through the same STA and session lease as the adapters."""
import argparse
from functools import partial
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corelx.service import Service
from corelx.worker import Worker


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--create-test", action="store_true")
    args = parser.parse_args()
    worker = Worker(partial(Service, activate=True, write=args.create_test, discard=True))

    def call(op, params):
        result = worker.call(op, params)
        if not result["ok"]:
            raise SystemExit(result["error"]["code"])
        return result["data"]

    try:
        info = call("health", {})
        print(info["version"], info["documents"], flush=True)
        if args.create_test:
            doc = call("create_document", {"width_mm": 120, "height_mm": 80})
            rect = call("create_rectangle", dict(doc_id=doc["doc_id"], revision=0, x_mm=10, y_mm=15,
                                                 width_mm=35, height_mm=20))
            call("create_text", dict(doc_id=doc["doc_id"], revision=rect["revision"], x_mm=5, y_mm=50,
                                     text="CorelX PoC"))
            print(doc["name"], rect["bounds_mm"])
    finally:
        worker.close()


if __name__ == "__main__":
    main()
