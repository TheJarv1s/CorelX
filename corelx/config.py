import argparse
import logging
from functools import partial

from .service import Service
from .worker import Worker


def parser(description, parser_class=argparse.ArgumentParser):
    p = parser_class(description=description)
    p.add_argument("--activate", action="store_true", help="Allow COM activation of installed CorelDRAW.")
    p.add_argument("--allow-test-write", action="store_true", help="Enable writes in newly created test documents.")
    p.add_argument("--discard-tests", action="store_true", help="Close owned, unchanged scratch documents on exit.")
    return p


def worker(a):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    # Keep SDK/request logs out of the audit (they can contain tool arguments).
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    return Worker(partial(Service, write=a.allow_test_write, activate=a.activate, discard=a.discard_tests))
