"""All calls on these objects, including release, belong to the same STA."""
from math import isclose
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .storage import plain

from .model import Fault, PAGE_SHAPES
from .tree import snapshot_rows

MM, PNG, RGB, CURRENT_PAGE = 3, 802, 4, 1  # VGCore 26.2 type library
NATIVE_SAMPLES = 6


def same(a, b):
    return a._oleobj_ == b._oleobj_


def items(collection, start=0, limit=PAGE_SHAPES):
    return [collection.Item(i) for i in range(start + 1, min(collection.Count, start + limit) + 1)]


def find_top_level(page, sid):
    """Locate a top-level shape by StaticID, including named imported objects."""
    collection = page.Shapes
    candidate = collection.FindShape("", 0, sid, False)
    if candidate is not None and candidate.StaticID == sid:
        return candidate
    # In v26 an empty/omitted Name does not match named SVG imports,
    # even with a valid StaticID. Keep the fallback bounded and non-recursive.
    if collection.Count > PAGE_SHAPES:
        raise Fault("LIMIT", "Test shape limit reached.")
    for i in range(1, collection.Count + 1):
        candidate = collection.Item(i)
        if candidate.StaticID == sid:
            return candidate
    return None


def bounds(page, shape):
    return (shape.LeftX - page.LeftX, page.TopY - shape.TopY, shape.SizeWidth, shape.SizeHeight)


def profiles(doc):
    colors = doc.ColorContext
    return str(colors.RGBColorProfile), str(colors.CMYKColorProfile)


def verify_profiles(doc, expected):
    if profiles(doc) != expected:
        raise Fault("PROFILE", "The copy changed the RGB or CMYK profile. Check the installed ICC profiles.")


def page_summary(page, scale):
    shapes = page.Shapes
    # Corel's recursive count includes group members. Keep the separately reported
    # top-level count for callers that use it for pagination.
    return (page.Name, page.SizeWidth * scale, page.SizeHeight * scale, shapes.Count,
            shapes.FindShapes("", 0, True).Count)


def matches_native_state(expected, read):
    # Corel v26 may serialize unchanged imported paths differently on repeated
    # clone saves. Retry a bounded number of times; never accept a non-match.
    return any(read() == expected for _ in range(3))


def preview_size(w, h, dpi):
    dims = [max(1, round(mm * dpi / 25.4)) for mm in (w, h)]
    if dims[0] * dims[1] > 16000000:
        raise Fault("LIMIT", "Preview exceeds 16 million pixels.")
    return dims


def check_size(actual, expected, tolerance=0.02):
    if len(actual) != len(expected) or not all(isclose(a, b, abs_tol=tolerance) for a, b in zip(actual, expected)):
        raise Fault("GEOMETRY", "Observed geometry differs from request.")


class Draw:
    def __init__(self, mode):
        if sys.platform != "win32":
            raise Fault("PLATFORM", "Live CorelDRAW automation requires Windows with CorelDRAW 2025 (v26.2).")
        try:
            import pythoncom
            import win32api
            import win32event
            import winerror
            from win32com.client import dynamic
        except ModuleNotFoundError:
            raise Fault("PLATFORM", "Live CorelDRAW automation requires Windows with pywin32 installed.") from None
        self.created = []
        # Object existence is the lease. Windows drops the handle on process exit.
        self.lease = win32event.CreateMutex(None, False, r"Local\CorelX.V26.ComOwner")
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            self.lease.Close()
            raise Fault("OWNER_BUSY", "Another CorelX process owns COM in this Windows session.")
        try:
            if mode == "activate":
                self.app = dynamic.Dispatch("CorelDRAW.Application")
            else:
                obj = pythoncom.GetActiveObject("CorelDRAW.Application")
                self.app = dynamic.Dispatch(obj.QueryInterface(pythoncom.IID_IDispatch))
        except pythoncom.com_error as e:
            self.lease.Close()
            raise Fault("COM_UNAVAILABLE", f"CorelDRAW connection failed (0x{e.hresult & 0xffffffff:08X}).") from None
        if self.app.VersionMajor != 26:
            self.lease.Close()
            raise Fault("VERSION", "This adapter requires CorelDRAW v26.")

    def health(self, args):
        return {"version": self.app.Version, "documents": self.app.Documents.Count}

    def list_documents(self, a):
        docs = self.app.Documents
        return {"total": docs.Count, "items": [{"document_index": d.Index, "name": d.Name}
                for d in items(docs, a.offset, a.limit)]}

    def inspect(self, a, shapes):
        docs = self.app.Documents
        if a.document_index > docs.Count:
            raise Fault("NOT_FOUND", "Document index is no longer available.")
        doc = docs.Item(a.document_index)
        if a.page > doc.Pages.Count:
            raise Fault("NOT_FOUND", "Page does not exist.")
        page = doc.Pages.Item(a.page)
        mm = lambda x: self.app.ConvertUnits(x, doc.Unit, MM)
        collection = page.Shapes if shapes else page.Layers
        rows = []
        for obj in items(collection, a.offset, a.limit):
            if shapes:
                rows.append({"shape_id": obj.StaticID, "type": obj.Type,
                             "bounds_mm": [mm(x) for x in bounds(page, obj)]})
            else:
                rows.append({"name": obj.Name, "shapes": obj.Shapes.Count})
        return {"name": doc.Name, "pages": doc.Pages.Count, "page": a.page, "page_name": page.Name,
                "size_mm": [mm(page.SizeWidth), mm(page.SizeHeight)], "document_unit": doc.Unit,
                "total": collection.Count, "items": rows}

    def create(self, w, h):
        doc = self.app.CreateDocument()
        doc.Unit = MM
        doc.ActivePage.SetSize(w, h)
        check_size((doc.ActivePage.SizeWidth, doc.ActivePage.SizeHeight), (w, h))
        self.created.append(doc)
        return doc

    def snapshot(self, doc, *, samples=1):
        page, layer = doc.ActivePage, doc.ActiveLayer
        if (not 1 <= doc.Pages.Count <= 12 or doc.Unit != MM or doc.FullFileName or layer.Master
                or layer.IsSpecialLayer or not layer.Editable or not layer.Visible
                or page.Shapes.Count > PAGE_SHAPES):
            raise Fault("CONTEXT", "Test document context changed.")
        if self.large(doc):
            # Corel v26 can emit several distinct, repeatable encodings of the
            # same drawing. Record complete digests only at an owned transition.
            if self.is_new(doc):
                samples = 1
            content = frozenset(self.native_state(doc) for _ in range(samples))
        else:
            content = self.page_state(doc)
        return (page.Index, layer.Name, doc.WorldScale, profiles(doc), content)

    @staticmethod
    def large(doc):
        # A small number of top-level groups may contain hundreds of shapes.
        use_native = False
        for page in items(doc.Pages):
            shapes = page.Shapes
            count = shapes.Count
            found = shapes.FindShapes("", 0, True).Count
            # A recursive search can omit hidden objects on imported drawings.
            # In that case the fast verifier cannot confirm the full page.
            if found < count:
                return False
            use_native |= max(count, found) > 100
        return use_native

    def native_state(self, doc):
        plain(self.snapshot_root)
        with TemporaryDirectory(dir=self.snapshot_root) as tmp:
            path = Path(tmp) / "proof.cdr"
            self.save_native(doc, path)
            return self.content_state(path)

    @staticmethod
    def content_state(path):
        with ZipFile(path) as archive:
            names = sorted(n for n in archive.namelist() if n.startswith("content/") and not n.endswith("/"))
            if "content/root.dat" not in names:
                raise Fault("VERIFY", "Missing native CDR content.")
            entries = []
            for name in names:
                digest = sha256()
                with archive.open(name) as part:
                    for chunk in iter(lambda: part.read(1024 * 1024), b""):
                        digest.update(chunk)
                entries.append((name, digest.digest()))
            return tuple(entries)

    def page_state(self, doc):
        pages = []
        unit = doc.Unit
        scale = 1 if unit == MM else self.app.ConvertUnits(1, unit, MM)
        for p in items(doc.Pages):
            if p.Layers.Count > 32:
                raise Fault("LIMIT", "Too many test layers.")
            # Read all records through v26 IDispatch, preserving the original
            # properties (not GetBoundingBox) and the tree's nesting/ordering.
            rows = snapshot_rows(p.Shapes, p.LeftX, p.TopY, scale)
            pages.append((p.Name, p.SizeWidth * scale, p.SizeHeight * scale,
                          tuple(l.Name for l in items(p.Layers)), rows))
        return tuple(pages)

    def baseline(self, doc):
        state = self.snapshot(doc, samples=NATIVE_SAMPLES)
        doc.Dirty = False  # Unsaved scratch document, flag serves as external-edit sentinel.
        return state

    def guard(self, doc, state, active=True):
        def check_context():
            if (not self.app.Documents.Count or (active and not same(self.app.ActiveDocument, doc))
                    or doc.Dirty):
                raise Fault("CONTEXT", "Document was closed, switched, or edited.")

        def matches():
            check_context()
            current = self.snapshot(doc)
            check_context()
            return self.matches_snapshot(state, current)
        if matches():
            return
        if isinstance(state[-1], frozenset):
            if any(matches() for _ in range(NATIVE_SAMPLES)):
                return
        raise Fault("CONTEXT", "Document was closed, switched, or edited.")

    @staticmethod
    def matches_snapshot(expected, current):
        if expected[:-1] != current[:-1]:
            return False
        if isinstance(expected[-1], frozenset):
            return isinstance(current[-1], frozenset) and bool(current[-1]) and current[-1] <= expected[-1]
        return expected[-1] == current[-1]

    def rectangle(self, doc, a):
        page = doc.ActivePage
        if a.x_mm + a.width_mm > page.SizeWidth or a.y_mm + a.height_mm > page.SizeHeight:
            raise Fault("BOUNDS", "Rectangle exceeds page.")
        shape = doc.ActiveLayer.CreateRectangle2(page.LeftX + a.x_mm, page.TopY - a.y_mm - a.height_mm,
                                                a.width_mm, a.height_mm)
        check_size(bounds(page, shape), (a.x_mm, a.y_mm, a.width_mm, a.height_mm))
        from .editing import apply_style
        apply_style(self.app, shape, a)
        return {"shape_id": shape.StaticID, "bounds_mm": bounds(page, shape)}

    def text(self, doc, a):
        page = doc.ActivePage
        if a.x_mm >= page.SizeWidth or a.y_mm >= page.SizeHeight:
            raise Fault("BOUNDS", "Text anchor exceeds page.")
        s = doc.ActiveLayer.CreateArtisticText(page.LeftX + a.x_mm, page.TopY - a.y_mm, a.text)
        s.LeftX, s.TopY = page.LeftX + a.x_mm, page.TopY - a.y_mm
        box = bounds(page, s)
        if box[0] + box[2] > page.SizeWidth or box[1] + box[3] > page.SizeHeight:
            raise Fault("BOUNDS", "Created text exceeds page. Test document requires inspection.")
        check_size(box[:2], (a.x_mm, a.y_mm))
        return {"shape_id": s.StaticID, "bounds_mm": box}

    def output(self, doc, store, op, a, *, state=None):
        from PIL import Image
        from pypdf import PdfReader
        page = doc.ActivePage
        size = [page.SizeWidth, page.SizeHeight]
        if op == "export_preview":
            dims = preview_size(*size, a.dpi)

            def png(path):
                # Without ExportArea, v26 stretches the object bounds to the requested pixel size.
                exporter = doc.ExportBitmap(str(path), PNG, CURRENT_PAGE, RGB, *dims, a.dpi, a.dpi,
                                            1, False, False, True, False, 0, None, page.BoundingBox)
                exporter.Finish()

            def read_png(path):
                with Image.open(path) as im:
                    im.load()
                    check_size(im.size, dims, 1)
                    if im.format != "PNG":
                        raise Fault("VERIFY", "Expected PNG.")
                    return {"pixels": list(im.size)}
            return store.publish(a.stem, ".png", png, read_png)
        if op == "export_pdf":
            def pdf(path):
                settings = doc.PDFSettings
                settings.Reset()
                settings.PublishRange = 1  # pdfCurrentPage
                settings.IncludeBleed = False
                settings.CropMarks = False
                settings.RegistrationMarks = False
                settings.EmbedFile = False
                settings.Author = ""
                settings.Subject = ""
                settings.Keywords = ""
                try:
                    settings.UsePageBoundingBox = True
                except AttributeError:
                    pass
                if settings.PublishRange != 1:
                    raise Fault("PDF_RANGE", "Unable to restrict PDF to test page.")
                doc.PublishToPDF(str(path))

            def read_pdf(path):
                pages = PdfReader(path).pages
                if len(pages) != 1:
                    raise Fault("VERIFY", "Expected a single-page PDF.")
                box = pages[0].mediabox
                mm = [float(v) * 25.4 / 72 for v in (box.width, box.height)]
                check_size(mm, size, 0.1)
                return {"pages": 1, "media_mm": mm, "preset": a.preset}
            return store.publish(a.stem, ".pdf", pdf, read_pdf)

        if op != "save_as":
            raise Fault("UNKNOWN_OPERATION", "Unknown output operation.")

        expected_profiles = profiles(doc)
        large = self.large(doc)
        expected_native = state[-1] if large and state else None
        # The Service has already guarded this full-tree baseline. Compare the
        # reopened copy to that same state, rather than accepting a new snapshot
        # of the live document after an export.
        expected_tree = state[-1] if not large and state and isinstance(state[-1], tuple) else None
        if large and not isinstance(expected_native, frozenset):
            raise Fault("CONTEXT", "Expected a verified native baseline for large documents.")

        def write_cdr(path):
            if not large:
                self.save_clone(doc, path)
                return
            # Select an exact match to a verified baseline, without overwriting files.
            import os
            for attempt in range(NATIVE_SAMPLES + 1):
                with TemporaryDirectory(dir=path.parent) as tmp:
                    candidate = Path(tmp) / path.name
                    self.save_native(doc, candidate)
                    if doc.Dirty or not same(self.app.ActiveDocument, doc):
                        raise Fault("CONTEXT", "Test document changed during CDR export.")
                    if self.content_state(candidate) in expected_native:
                        os.link(candidate, path)
                        return
            raise Fault("VERIFY", "Saved CDR content differs from the scratch document.")

        def read_cdr(path):
            if large:
                if self.content_state(path) not in expected_native:
                    raise Fault("VERIFY", "Saved CDR content differs from the scratch document.")
                expected = [page_summary(p, 1) for p in items(doc.Pages)]
            else:
                expected = expected_tree if expected_tree is not None else self.page_state(doc)
            copy = self.app.OpenDocument(str(path))
            if same(copy, doc) or str(path).casefold() != copy.FullFileName.casefold():
                raise Fault("CONTEXT", "Unexpected CDR verification handle.")
            try:
                verify_profiles(copy, expected_profiles)
                if copy.Pages.Count != len(expected):
                    raise Fault("VERIFY", "CDR page count changed.")
                if large:
                    for src, p in zip(expected, items(copy.Pages)):
                        scale = self.app.ConvertUnits(1, copy.Unit, MM)
                        got = page_summary(p, scale)
                        check_size(src[1:3], got[1:3])
                        if src[0] != got[0] or src[3:] != got[3:]:
                            raise Fault("VERIFY", "Reopened CDR page structure changed.")
                    return {"reopened": True, "size_mm": size, "pages": len(expected),
                            "shapes": sum(p[3] for p in expected), "recursive_count": sum(p[4] for p in expected),
                            "sha256": sha256(path.read_bytes()).hexdigest()}
                for src, got in zip(expected, self.page_state(copy)):
                    if src[0] != got[0] or src[3] != got[3] or len(src[4]) != len(got[4]):
                        raise Fault("VERIFY", "CDR page structure changed.")
                    check_size(src[1:3], got[1:3])
                    mapped = {first[0]: second[0] for first, second in zip(src[4], got[4])}
                    for first, second in zip(src[4], got[4]):
                        if first[1] != second[1] or first[3:6] != second[3:6] or mapped.get(first[2]) != second[2]:
                            raise Fault("VERIFY", "CDR nesting or layer changed.")
                        check_size(first[6:], second[6:])
                result = {"reopened": True, "size_mm": size, "pages": len(expected),
                          "shapes": sum(len(p[4]) for p in expected), "sha256": sha256(path.read_bytes()).hexdigest()}
            finally:
                copy.Close()
            # Verify the original after reopening/closing the staged CDR and
            # before Storage publishes it. A changed document must not be
            # silently re-baselined or produce a published file.
            if expected_tree is not None:
                self.guard(doc, state)
            return result
        return store.publish(a.stem, ".cdr", write_cdr, read_cdr)

    def cdr_options(self):
        opts = self.app.CreateStructSaveAsOptions()
        opts.Filter = 1795  # cdrCDR
        opts.Overwrite = False
        opts.EmbedVBAProject = False
        opts.EmbedICCProfile = True
        return opts

    def is_new(self, doc):
        return any(doc is created for created in self.created)

    def save_native(self, doc, path):
        # SaveAsCopy can assign a filename to a new CreateDocument sheet.
        # Only imported, detached copies support this path in CorelDRAW v26.
        if self.is_new(doc):
            return self.save_clone(doc, path)
        return self.save_scratch_copy(doc, path)

    def save_scratch_copy(self, doc, path):
        # Cloning can change path serialization even when the artwork is identical.
        # Snapshot and export the same detached document using the same API.
        if doc.FullFileName or path.exists():
            raise Fault("CONTEXT", "Expected an unsaved scratch document and a new destination.")
        active = self.app.ActiveDocument
        dirty = doc.Dirty
        expected = profiles(doc)
        doc.SaveAsCopy(str(path), self.cdr_options())
        if doc.FullFileName or doc.Dirty != dirty or not same(self.app.ActiveDocument, active):
            raise Fault("CONTEXT", "Corel changed the working document during SaveAsCopy.")
        verify_profiles(doc, expected)

    def save_clone(self, doc, path):
        opts = self.cdr_options()
        expected_profiles = profiles(doc)
        try:
            clone = doc.Clone()
        except Exception as exc:
            # Corel v26 can return E_FAIL on Clone for imported font-bearing drawings.
            # Only an active, detached scratch document may use the native copy fallback.
            info = getattr(exc, "excepinfo", None)
            if (not info or info[-1] != -2147467259 or doc.FullFileName or self.is_new(doc)
                    or not same(self.app.ActiveDocument, doc) or path.exists()):
                if info and isinstance(info[-1], int):
                    raise Fault("COM_ERROR", f"Document.Clone failed (0x{info[-1] & 0xffffffff:08X}).") from None
                raise
            return self.save_scratch_copy(doc, path)
        if same(clone, doc):
            raise Fault("CONTEXT", "Expected an independent clone.")
        try:
            verify_profiles(clone, expected_profiles)
            clone.SaveAs(str(path), opts)
        finally:
            clone.Dirty = False
            clone.Close()
