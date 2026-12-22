from dataclasses import dataclass
import logging
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from .draw import Draw, items, same
from . import batch, editing
from .advanced import HANDLERS
from .assets import Assets, read_local
from .tree import walk
from .model import Fault, PAGE_SHAPES, READ, validate
from .storage import Storage, plain


@dataclass
class TestDocument:
    doc: object
    state: tuple
    files: Storage
    revision: int = 0
    blocked: bool = False


class Service:
    def __init__(self, *, write=False, activate=False, discard=False, factory=Draw, root=None):
        self.write, self.discard = write, discard
        self.mode = "activate" if activate else "attach"
        self.factory = factory
        self.store = Storage(root or Path(__file__).absolute().parents[1] / "test-output")
        self.adapter = None
        self.documents = {}
        self.assets = Assets()
        self.templates = {}
        self.fonts = None

    @property
    def draw(self):
        if self.adapter is None:
            self.adapter = self.factory(self.mode)
            self.adapter.snapshot_root = self.store.root
        return self.adapter

    def execute(self, op, args):
        a = validate(op, args, self.write)
        if op in {"health", "list_documents"}:
            return getattr(self.draw, op)(a)
        if op in {"inspect_document", "list_shapes"}:
            return self.draw.inspect(a, shapes=op == "list_shapes")
        if op == "create_document":
            return self.create(a)
        if op == "list_assets":
            kinds = {key: ext for key, (ext, _) in self.assets.data.items()}
            kinds.update(dict.fromkeys(self.assets.open_cdr, ".cdr"))
            kinds.update(dict.fromkeys(self.templates, ".cdr"))
            return {"assets": kinds}
        if op == "list_fonts":
            matches = [f for f in self.installed_fonts() if a.query.casefold() in f.casefold()]
            return {"total": len(matches), "fonts": matches[a.offset:a.offset + a.limit]}
        if op == "open_template_copy":
            return self.open_template(a.asset)
        record = self.target(a)
        if op == "create_shapes_batch":
            return batch.create(self, record, a)
        if op in HANDLERS:
            if op in ("format_text", "create_paragraph") and a.font.casefold() not in {f.casefold() for f in self.installed_fonts()}:
                raise Fault("FONT", "Font is absent from Corel's installed font list.")
            ctx = SimpleNamespace(draw=self.draw, app=self.draw.app, doc=record.doc, files=record.files, assets=self.assets)
            if op in READ:
                return {**HANDLERS[op](ctx, a), "doc_id": a.doc_id, "revision": record.revision}
            record.blocked = True
            try:
                result = HANDLERS[op](ctx, a)
            except Fault:
                # A rejected precondition is recoverable only if COM confirms the original state.
                self.draw.guard(record.doc, record.state)
                record.blocked = False
                raise
            return self.finish(record, a, result)
        if op == "inspect_owned_shape":
            shape = editing.shape_by_id(record.doc, a.shape_id, allow_blend=True)
            return {**editing.describe(record.doc.ActivePage, shape), "doc_id": a.doc_id, "revision": record.revision}
        return self.change(record, op, a)

    def installed_fonts(self):
        if self.fonts is None:
            collection = self.draw.app.FontList
            self.fonts = [collection.Item(i) for i in range(1, collection.Count + 1)]
        return self.fonts

    def create(self, a):
        if len(self.documents) >= 12:
            raise Fault("LIMIT", "Test document limit reached for this session.")
        draw = self.draw
        directory = self.store.directory()
        doc = draw.create(a.width_mm, a.height_mm)
        return self.register(doc, directory)

    def register(self, doc, directory):
        key = uuid4().hex
        self.documents[key] = TestDocument(doc, self.draw.baseline(doc), Storage(directory))
        return {"doc_id": key, "revision": 0, "name": doc.Name, "output_dir": str(directory)}

    def open_template(self, key):
        if len(self.documents) >= 12:
            raise Fault("LIMIT", "Test document limit reached.")
        if key in self.assets.open_cdr:
            path = self.assets.open_cdr[key]
            plain(path)
            matches = []
            for d in self.draw.app.Documents:
                opened = Path(d.FullFileName)
                if opened.is_absolute() and opened.drive.casefold() == path.drive.casefold():
                    # Corel may return the Windows 8.3 spelling for an open file.
                    if opened.exists() and opened.samefile(path):
                        matches.append(d)
            if len(matches) != 1 or matches[0].Dirty:
                raise Fault("TEMPLATE", "Open the approved saved template in Corel first; save any pending changes yourself.")
            source = matches[0]
            if not 1 <= source.Pages.Count <= 12:
                raise Fault("LIMIT", "Template page limit exceeded.")
            for page in [source.MasterPage, *items(source.Pages)]:
                for s, _, kind, *_ in walk(page.Shapes):
                    if kind == 9 and not s.Layer.Master and s.Layer.IsSpecialLayer and not s.Layer.Printable:
                        continue
                    if kind not in {1, 2, 3, 5, 6, 7} or (kind == 5 and s.Bitmap.ExternallyLinked):
                        raise Fault("TEMPLATE", "Template contains unsupported or externally linked artwork.")
            directory = self.store.directory()
            with TemporaryDirectory(dir=directory) as tmp:
                # Clone() alone creates a windowless document in v26. Serialize
                # the checked clone without embedded VBA, then create a visible copy.
                private = Path(tmp) / "template.cdr"
                self.draw.save_clone(source, private)
                return self.open_private_copy(private, directory)
        if key not in self.templates:
            raise Fault("ASSET", "Expected an approved CDR template ID.")
        path, digest = self.templates[key]
        data = read_local(path, 128_000_000)
        if sha256(data).hexdigest() != digest:
            raise Fault("ASSET", "Published template has changed.")
        directory = self.store.directory()
        with TemporaryDirectory(dir=directory) as tmp:
            private = Path(tmp) / "template.cdr"
            private.write_bytes(data)
            return self.open_private_copy(private, directory)

    def open_private_copy(self, path, directory):
        app = self.draw.app
        copy = app.OpenDocumentAsCopy(str(path), app.CreateStructOpenOptions())
        if copy.FullFileName or not same(copy, app.ActiveDocument):
            raise Fault("CONTEXT", "Expected an active independent unsaved document.")
        copy.Unit = 3
        return self.register(copy, directory)

    def target(self, a):
        record = self.documents.get(a.doc_id)
        if not record:
            raise Fault("NOT_OWNED", "Unknown test document in this process.")
        if record.blocked or record.revision != a.revision:
            raise Fault("STALE", "Revision stale or document requires inspection.")
        self.draw.guard(record.doc, record.state)
        return record

    def change(self, rec, op, a):
        suffix = {"export_preview": ".png", "export_pdf": ".pdf", "save_as": ".cdr"}.get(op)
        if suffix:
            rec.files.destination(a.stem, suffix)
        if op in {"create_rectangle", "create_text", "create_ellipse", "create_path", "duplicate_shape"}:
            if rec.doc.ActivePage.Shapes.Count >= PAGE_SHAPES:
                raise Fault("LIMIT", "Test shape limit reached.")
        if op in editing.EDITS:
            shape = editing.preflight(rec.doc, op, a)
        # If any COM action fails halfway, the next request must not continue from an assumed state.
        rec.blocked = True
        if op in {"create_rectangle", "create_text"}:
            fn = self.draw.rectangle if op == "create_rectangle" else self.draw.text
            result = fn(rec.doc, a)
        elif op in editing.EDITS:
            result = editing.apply(self.draw, rec.doc, op, a, shape)
        elif suffix:
            result = self.draw.output(rec.doc, rec.files, op, a)
            if op == "save_as":
                key = "t-" + uuid4().hex
                self.templates[key] = (Path(result["path"]), result["sha256"])
                result["template_asset"] = key
        else:
            raise Fault("UNKNOWN_OPERATION", "Unknown operation.")
        return self.finish(rec, a, result)

    def finish(self, rec, a, result):
        rec.state = self.draw.baseline(rec.doc)
        rec.revision += 1
        rec.blocked = False
        return {**result, "doc_id": a.doc_id, "revision": rec.revision}

    def close(self):
        for rec in reversed(list(self.documents.values())):
            try:
                self.draw.guard(rec.doc, rec.state, active=False)
                if self.discard and not rec.blocked:
                    rec.doc.Close()
                elif not rec.doc.FullFileName:
                    rec.doc.Dirty = True
            except Exception:
                logging.info("test document released without closing")
        self.documents.clear()
        self.adapter = None
