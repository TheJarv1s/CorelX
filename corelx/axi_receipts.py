"""Durable workspace-local at-most-once execution receipts."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from .storage import plain


class ReceiptError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Receipts:
    def __init__(self, root: Path):
        plain(root)
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "receipts.sqlite3"
        plain(self.path)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS receipts "
                       "(key TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)")

    def connect(self):
        plain(self.path)
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def reserve(self, key, digest):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT digest,result FROM receipts WHERE key=?", (key,)).fetchone()
            if row:
                if row[0] != digest:
                    raise ReceiptError("KEY_CONFLICT", "Request ID was used with different arguments.")
                if row[1] is None:
                    raise ReceiptError("OUTCOME_UNKNOWN", "Inspect CorelDRAW and workspace output before changing the request ID. This request will not be rerun.")
                return json.loads(row[1])
            db.execute("INSERT INTO receipts VALUES (?,?,NULL)", (key,digest))
        return None

    def finish(self, key, result):
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False)
        with closing(self.connect()) as db, db:
            update = db.execute("UPDATE receipts SET result=? WHERE key=? AND result IS NULL", (payload,key))
            if update.rowcount != 1:
                raise ReceiptError("OUTCOME_UNKNOWN", "Receipt could not be finalized; inspect the workspace.")
