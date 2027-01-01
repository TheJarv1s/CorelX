from dataclasses import dataclass
import logging
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import sleep
from types import SimpleNamespace
from uuid import uuid4

from .draw import Draw, MM, items, same, profiles, verify_profiles
from . import batch, editing, object_ops, sheet
from .advanced import HANDLERS
from .assets import Assets, closed_cdr, declared_fonts, read_local
from .tree import inert_marker, walk
from .model import Fault, PAGE_SHAPES, READ, validate
from .storage import Storage, plain


def _windows_fonts(charsets=(1, 2)):
    """Enumerate installed Windows font families via GDI (~20ms vs slow COM App.FontList)."""
    if sys.platform != "win32" or os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    if not hasattr(ctypes, "WinDLL") or not hasattr(ctypes, "WINFUNCTYPE"):
        return []

    class LOGFONTW(ctypes.Structure):
        _fields_ = [
            ("lfHeight", wintypes.LONG), ("lfWidth", wintypes.LONG),
            ("lfEscapement", wintypes.LONG), ("lfOrientation", wintypes.LONG),
            ("lfWeight", wintypes.LONG), ("lfItalic", wintypes.BYTE),
            ("lfUnderline", wintypes.BYTE), ("lfStrikeOut", wintypes.BYTE),
            ("lfCharSet", wintypes.BYTE), ("lfOutPrecision", wintypes.BYTE),
            ("lfClipPrecision", wintypes.BYTE), ("lfQuality", wintypes.BYTE),
            ("lfPitchAndFamily", wintypes.BYTE), ("lfFaceName", wintypes.WCHAR * 32),
        ]

    enum_proc = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.POINTER(LOGFONTW), ctypes.c_void_p, wintypes.DWORD, wintypes.LPARAM
    )
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    gdi32.EnumFontFamiliesExW.argtypes = [
        wintypes.HDC, ctypes.POINTER(LOGFONTW), enum_proc, wintypes.LPARAM, wintypes.DWORD
    ]
    gdi32.EnumFontFamiliesExW.restype = ctypes.c_int

    names = set()

    def callback(lf, _tm, _font_type, _lparam):
        face = lf.contents.lfFaceName
        if face and not face.startswith("@"):
            names.add(face)
        return 1

    hdc = user32.GetDC(None)
    if not hdc:
        return []
    try:
        for cs in charsets:
            lf = LOGFONTW()
            lf.lfCharSet = cs
            gdi32.EnumFontFamiliesExW(hdc, ctypes.byref(lf), enum_proc(callback), 0, 0)
    finally:
        user32.ReleaseDC(None, hdc)
    return sorted(names)


def _windows_symbol_fonts():
    """Return installed Windows SYMBOL_CHARSET font families omitted by CorelDRAW v26.2 App.FontList."""
    return _windows_fonts(charsets=(2,))


_COM_BUSY_HRS = {-2147418111, -2147417846}  # RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER
_COM_BUSY_DELAYS = (0.25, 0.5, 1.0, 2.0)


def _retry_com_busy(fn):
    """Retry transient COM busy errors on read-only state checks (never on mutations)."""
    for attempt in range(len(_COM_BUSY_DELAYS) + 1):
        try:
            return fn()
        except Exception as exc:
            hr = getattr(exc, "hresult", None)
            if hr is None and getattr(exc, "args", None) and isinstance(exc.args[0], int):
                hr = exc.args[0]
            if hr in _COM_BUSY_HRS and attempt < len(_COM_BUSY_DELAYS):
                sleep(_COM_BUSY_DELAYS[attempt])
                continue
            raise


@dataclass
class TestDocument:
    doc: object
    state: tuple
    files: Storage
    revision: int = 0
    blocked: bool = False


class Service:
    def __init__(self, *, write=False, activate=False, discard=False, factory=Draw, root=None, cdr_file=None,
                 allow_legacy=False, allow_fonts=False):
        self.write, self.discard = write, discard
        self.mode = "activate" if activate else "attach"
        self.factory = factory
        self.store = Storage(root or Path(__file__).absolute().parents[1] / "test-output")
        self.adapter = None
        self.documents = {}
        self.assets = Assets(cdr_file)
        self.allow_legacy = allow_legacy and cdr_file is not None
        self.allow_fonts = allow_fonts
        self.templates = {}
        self.fonts = None
        self._com_fonts_loaded = False
        self.page_snapshots = {}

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
        if op == "convert_colors":
            return object_ops.convert_colors(self.draw.app, a)
        if op == "list_arrowheads":
            return object_ops.list_arrowheads(self.draw.app, a)
        if op == "open_template_copy":
            return self.open_template(a.asset)
        record = self.target(a)
        if op == "impose_grid":
            return sheet.impose(self, record, a)
        if op == "create_shapes_batch":
            return batch.create(self, record, a)
        if op in HANDLERS:
            if (op in ("format_text", "create_paragraph", "format_text_range", "set_bullets")
                    and getattr(a, "font", None) is not None
                    and not self._font_available(a.font)):
                raise Fault("FONT", "Font is absent from Corel's installed font list.")
            ctx = SimpleNamespace(
                draw=self.draw, app=self.draw.app, doc=record.doc, files=record.files,
                assets=self.assets, doc_id=a.doc_id, page_snapshots=self.page_snapshots,
            )
            if op in READ:
                return {**HANDLERS[op](ctx, a), "doc_id": a.doc_id, "revision": record.revision}
            record.blocked = True
            try:
                result = HANDLERS[op](ctx, a)
            except Fault as exc:
                # The geometry baseline does not fingerprint all text and layer
                # properties. An error after a new command group started must
                # never make the lease appear safely editable.
                if exc.code == "MUTATION_UNCERTAIN":
                    raise
                # A rejected precondition is recoverable only if COM confirms the original state.
                self.draw.guard(record.doc, record.state)
                record.blocked = False
                raise
            return self.finish(record, a, result)
        if op == "inspect_owned_shape":
            shape = editing.shape_by_id(record.doc, a.shape_id, allow_blend=True)
            return {**editing.describe(record.doc.ActivePage, shape), "doc_id": a.doc_id, "revision": record.revision}
        return self.change(record, op, a)

    def _font_available(self, name):
        target = name.casefold()
        if target in {f.casefold() for f in self.installed_fonts()}:
            return True
        if isinstance(self.draw, Draw) and not self._com_fonts_loaded:
            com_fonts = self._load_com_fonts()
            self.fonts = sorted(set(self.fonts or []) | set(com_fonts))
            return target in {f.casefold() for f in self.fonts}
        return False

    def _load_com_fonts(self):
        self._com_fonts_loaded = True
        collection = self.draw.app.FontList
        fonts = [collection.Item(i) for i in range(1, collection.Count + 1)]
        if isinstance(self.draw, Draw):
            seen = {f.casefold() for f in fonts}
            for sym in _windows_symbol_fonts():
                if sym.casefold() not in seen:
                    fonts.append(sym)
                    seen.add(sym.casefold())
        return fonts

    def installed_fonts(self):
        if self.fonts is None:
            source = os.environ.get("CORELX_FONT_SOURCE", "").strip().lower()
            use_fast = (source == "fast") or (source != "com" and type(self.draw) is Draw)
            if use_fast:
                fast = _windows_fonts()
                if fast:
                    self.fonts = fast
                    return self.fonts
            self.fonts = self._load_com_fonts()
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
            return self.open_operator_cdr(self.assets.open_cdr[key])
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

    def open_operator_cdr(self, path):
        plain(path)
        if not path.is_file():
            raise Fault("ASSET", "Approved CDR file is missing.")
        matches = []
        for doc in self.draw.app.Documents:
            opened = Path(doc.FullFileName)
            if opened.is_absolute() and opened.drive.casefold() == path.drive.casefold():
                # Corel may return the Windows 8.3 spelling for an open file.
                if opened.exists() and opened.samefile(path):
                    matches.append(doc)
        if len(matches) > 1 or (matches and matches[0].Dirty):
            raise Fault("TEMPLATE", "Close extra views or save the approved CDR yourself before copying it.")
        directory = self.store.directory()
        with TemporaryDirectory(dir=directory) as tmp:
            private = Path(tmp) / "template.cdr"
            missing = []
            if matches:
                self.check_template(matches[0])
                self.draw.save_clone(matches[0], private)
            else:
                data = closed_cdr(path, allow_legacy=self.allow_legacy and path == self.assets.open_cdr.get("local-cdr"))
                fonts = declared_fonts(data)
                if fonts:
                    installed = {name.casefold() for name in self.installed_fonts()}
                    missing = sorted(f for f in fonts if f.casefold() not in installed)
                    if missing and not self.allow_fonts:
                        raise Fault("TEMPLATE_FONTS", "Unavailable declared fonts: " + ", ".join(missing[:8])
                                    + ". Install them or explicitly allow temporary substitution.")
                private.write_bytes(data)
            expected = profiles(matches[0]) if matches else None
            app = self.draw.app
            if not missing:
                return self.open_private_copy(private, directory, check=True, expected_profiles=expected)
            prior = app.PanoseMatching
            try:
                app.PanoseMatching = 1  # cdrPanoseTemporary on CorelDRAW v26
                result = self.open_private_copy(private, directory, check=True, expected_profiles=expected)
                return {**result, "missing_fonts": missing, "font_substitution": "temporary"}
            finally:
                app.PanoseMatching = prior

    @staticmethod
    def check_template(doc):
        if not 1 <= doc.Pages.Count <= 12:
            raise Fault("LIMIT", "Approved CDR exceeds the 12-page template limit.")
        for page in [doc.MasterPage, *items(doc.Pages)]:
            if page.Layers.Count > 32:
                raise Fault("LIMIT", "Approved CDR exceeds 32 layers on a page.")
            for shape, sid, kind, *_ in walk(page.Shapes):
                if kind == 9 and not shape.Layer.Master and shape.Layer.IsSpecialLayer and not shape.Layer.Printable:
                    continue
                if kind == 5 and shape.Bitmap.ExternallyLinked:
                    raise Fault("TEMPLATE_LINK", f"Page {page.Index}, shape {sid}. Embed the linked bitmap before copying.")
                if kind == 0 and inert_marker(shape, doc.Application.ConvertUnits(1, doc.Unit, MM)):
                    continue
                if kind not in {1, 2, 3, 4, 5, 6, 7, 11, 13, 14, 16, 19}:
                    raise Fault("TEMPLATE_TYPE", f"Page {page.Index}, shape {sid}, unsupported type {kind}. Inspect this object in CorelDRAW.")

    def staged_document(self, path):
        app = self.draw.app
        existing = list(app.Documents)
        copy = app.OpenDocumentAsCopy(str(path), app.CreateStructOpenOptions())
        if copy.FullFileName or any(same(copy, doc) for doc in existing) or not same(copy, app.ActiveDocument):
            raise Fault("CONTEXT", "Expected an active independent unsaved document.")
        return copy

    def open_private_copy(self, path, directory, *, check=False, expected_profiles=None):
        copy = self.staged_document(path)
        try:
            if expected_profiles is not None:
                verify_profiles(copy, expected_profiles)
            if check:
                self.check_template(copy)
            copy.Unit = MM
            return self.register(copy, directory)
        except Exception:
            copy.Dirty = False
            copy.Close()
            raise

    def target(self, a):
        record = self.documents.get(a.doc_id)
        if not record:
            raise Fault("NOT_OWNED", "Unknown test document in this process.")
        if record.blocked or record.revision != a.revision:
            raise Fault("STALE", "Revision stale or document requires inspection.")
        if len(self.documents) > 1 and self.owned_active_other(record.doc):
            _retry_com_busy(lambda: self.draw.guard(record.doc, record.state, active=False))
            record.doc.Activate()
        _retry_com_busy(lambda: self.draw.guard(record.doc, record.state))
        return record

    def owned_active_other(self, doc):
        app = getattr(self.draw, "app", None)
        if app is None or not getattr(getattr(app, "Documents", None), "Count", 0):
            return False
        active = app.ActiveDocument
        if same(active, doc):
            return False
        return any(other.doc is not doc and same(active, other.doc) for other in self.documents.values())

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
            result = self.draw.output(rec.doc, rec.files, op, a, state=rec.state)
            if op == "save_as":
                key = "t-" + uuid4().hex
                self.templates[key] = (Path(result["path"]), result["sha256"])
                result["template_asset"] = key
                if isinstance(rec.state[-1], tuple):
                    # Draw.output verified both the reopened copy and the
                    # original full-tree baseline before atomic publication.
                    # Retain that baseline; no extra COM traversal or rebase.
                    rec.revision += 1
                    rec.blocked = False
                    return {**result, "doc_id": a.doc_id, "revision": rec.revision}
        else:
            raise Fault("UNKNOWN_OPERATION", "Unknown operation.")
        return self.finish(rec, a, result)

    def finish(self, rec, a, result):
        rec.state = _retry_com_busy(lambda: self.draw.baseline(rec.doc))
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
        self.page_snapshots.clear()
        self.adapter = None
