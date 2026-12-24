"""Local preflight and output for registered scratch documents."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfReader
from PIL import ImageCms

from .draw import check_size, items, same, profiles, verify_profiles
from .model import Fault
from .tree import walk


def audit(doc, minimum_dpi):
    fonts, colors, bitmaps, issues = set(), set(), [], []
    for p in items(doc.Pages):
        for s, sid, kind, _, _ in walk(p.Shapes):
            ref = {"page": p.Index, "shape_id": sid}
            if kind == 23:
                definition = s.Symbol.Definition
                if definition.Linked or definition.HasLinks or definition.Nested:
                    issues.append({**ref, "issue": "linked_or_nested_symbol"})
                colors.update(s.GetColorTypes() or ())
            if kind == 6:
                # Query the complete story. Mixed or substituted text needs operator review.
                font = s.Text.Story.Font
                if font:
                    fonts.add(font)
                else:
                    issues.append({**ref, "issue": "mixed_or_unknown_font"})
                if not s.Text.IsArtisticText and s.Text.Overflow:
                    issues.append({**ref, "issue": "text_overflow"})
            if kind == 5:
                bitmap = s.Bitmap
                dpi = [bitmap.ResolutionX, bitmap.ResolutionY]
                bitmaps.append({**ref, "dpi": dpi, "mode": bitmap.Mode})
                if bitmap.ExternallyLinked or min(dpi) < minimum_dpi:
                    issues.append({**ref, "issue": "linked_or_low_dpi"})
            if kind in (1, 2, 3, 6):
                fill = s.Fill
                if fill.Type == 1:
                    colors.add(fill.UniformColor.Type)
                elif fill.Type == 2:
                    stops = fill.Fountain.Colors
                    colors.update(stops.Item(i).Color.Type for i in range(stops.Count))
                if s.Outline.Type:
                    colors.add(s.Outline.Color.Type)
    return {"pages": doc.Pages.Count, "fonts": sorted(fonts), "color_types": sorted(colors),
            "bitmaps": bitmaps, "issues": issues, "rgb_profile": str(doc.ColorContext.RGBColorProfile),
            "cmyk_profile": str(doc.ColorContext.CMYKColorProfile), "minimum_dpi": minimum_dpi}


def preflight_document(c, a):
    """Report document profiles, fonts, colors, overflow and bitmap DPI against the supplied threshold."""
    report = audit(c.doc, a.minimum_dpi)
    if a.detailed:
        from .preflight_details import detail_report
        report["details"] = detail_report(c.doc, a.bleed_mm, a.detail_limit)
    return report


def pdf_fonts(pages):
    observed, visited = {}, set()

    def scan(resources):
        if not resources:
            return
        resources = resources.get_object()
        fonts = resources["/Font"] if "/Font" in resources else {}
        for ref in fonts.values():
            font = ref.get_object()
            name = str(font.get("/BaseFont", ""))
            for entry in font.get("/DescendantFonts", [ref]):
                face = entry.get_object()
                descriptor = face.get("/FontDescriptor")
                embedded = face.get("/Subtype") == "/Type3" or bool(descriptor and any(
                    key in descriptor.get_object() for key in ("/FontFile", "/FontFile2", "/FontFile3")))
                observed[name] = observed.get(name, True) and embedded
        xobjects = resources["/XObject"] if "/XObject" in resources else {}
        for ref in xobjects.values():
            key = getattr(ref, "idnum", id(ref))
            if key not in visited:
                visited.add(key)
                scan(ref.get_object().get("/Resources"))
    for page in pages:
        scan(page.get("/Resources"))
    return observed


def publish(doc, files, stem, profile):
    files.destination(stem, ".pdf")
    report = audit(doc, profile.minimum_dpi)
    if report["rgb_profile"] != profile.rgb_profile or report["cmyk_profile"] != profile.cmyk_profile:
        raise Fault("PROFILE", "Document profiles differ from the requested publication profile.")
    if report["issues"]:
        raise Fault("PREFLIGHT", "Run preflight_document to inspect the issues before publication.")
    sizes = [(p.SizeWidth, p.SizeHeight) for p in items(doc.Pages)]

    def write(path):
        settings = doc.PDFSettings
        settings.Reset()
        if profile.pdf_standard != "default":
            settings.pdfVersion = {"pdf-x4": 10, "pdf-x1a": 4}[profile.pdf_standard]
        settings.PublishRange = 0  # pdfWholeDocument, owned document only
        settings.UsePageBoundingBox = True
        settings.IncludeBleed = bool(profile.bleed_mm)
        settings.Bleed = round(profile.bleed_mm * 10000)
        settings.CropMarks = profile.crop_marks
        settings.RegistrationMarks = False
        settings.TextAsCurves = profile.text_as_curves
        settings.EmbedFonts = profile.embed_fonts
        if profile.embed_fonts:
            settings.EmbedBaseFonts = True
        if profile.convert_spot_colors is not None:
            settings.ConvertSpotColors = profile.convert_spot_colors
        settings.ColorMode = {"rgb": 0, "cmyk": 1, "native": 3}[profile.color_mode]
        if profile.preserve_overprints is not None:
            settings.Overprints = profile.preserve_overprints
            if bool(settings.Overprints) != profile.preserve_overprints:
                raise Fault("PDF_SETTINGS", "Corel rejected the requested overprint setting.")
        # 26.2 exposes this legacy property but its setter returns E_NOTIMPL.
        if not settings.UseColorProfile:
            raise Fault("PROFILE", "Corel's color-profile publishing setting is unavailable.")
        settings.EmbedFile = False
        settings.DownsampleColor = False
        settings.DownsampleGray = False
        settings.DownsampleMono = False
        settings.Author = settings.Subject = settings.Keywords = ""
        if settings.PublishRange != 0 or settings.Bleed != round(profile.bleed_mm * 10000):
            raise Fault("PDF_SETTINGS", "Corel rejected PDF publication settings.")
        doc.PublishToPDF(str(path))

    def verify(path):
        pdf = PdfReader(path)
        if len(pdf.pages) != len(sizes):
            raise Fault("VERIFY", "PDF page count changed.")
        embedded = pdf_fonts(pdf.pages)
        if profile.embed_fonts and not all(embedded.values()):
            raise Fault("VERIFY", "PDF contains a font without embedded glyphs.")
        entries = [x.get_object() for x in pdf.trailer["/Root"].get("/OutputIntents", [])]
        intents = [str(x.get("/OutputConditionIdentifier", "")) for x in entries]
        profiles = []
        matched_profiles = []
        for condition, entry in zip(intents, entries):
            if "/DestOutputProfile" in entry:
                icc = ImageCms.ImageCmsProfile(BytesIO(entry["/DestOutputProfile"].get_data()))
                description = ImageCms.getProfileDescription(icc).strip()
                profiles.append(description)
                if profile.output_condition is None or profile.output_condition == condition:
                    matched_profiles.append(description)
        standard = str((pdf.metadata or {}).get("/GTS_PDFXVersion", ""))
        conformance = str((pdf.metadata or {}).get("/GTS_PDFXConformance", ""))
        if profile.pdf_standard != "default":
            expected = {"pdf-x4": "PDF/X-4", "pdf-x1a": "PDF/X-1a"}[profile.pdf_standard]
            if expected.casefold() not in (standard + " " + conformance).casefold() or not intents:
                raise Fault("VERIFY", "Requested PDF/X marker or output intent is absent.")
        if profile.output_condition is not None and profile.output_condition not in intents:
            raise Fault("VERIFY", f"PDF OutputConditionIdentifier values: {intents!r}. "
                        f"Embedded destination ICC profiles: {profiles!r}. "
                        "Set output_condition only for an explicitly required identifier.")
        if profile.output_icc_profile is not None and profile.output_icc_profile not in matched_profiles:
            raise Fault("VERIFY", f"Expected ICC profile is absent from the matching output intents. "
                        f"Observed profiles: {matched_profiles!r}.")
        boxes = []
        for page, size in zip(pdf.pages, sizes):
            def mm(box):
                return [float(v) * 25.4 / 72 for v in (box.width, box.height)]
            trim, bleed = mm(page.trimbox), mm(page.bleedbox)
            check_size(trim, size, .12)
            check_size(bleed, [v + 2 * profile.bleed_mm for v in size], .12)
            boxes.append({"trim_mm": trim, "bleed_mm": bleed, "media_mm": mm(page.mediabox)})
        return {"pages": len(boxes), "boxes": boxes, "profile": profile.model_dump(),
                "pdf_fonts_embedded": embedded, "pdfx_marker": standard, "pdfx_conformance": conformance,
                "output_conditions": intents, "output_icc_profiles": profiles,
                "production_approved": False}
    return files.publish(stem, ".pdf", write, verify)


def publish_pdf(c, a):
    """Preflight and publish all pages with explicit document profiles, PDF color, bleed and font settings."""
    return publish(c.doc, c.files, a.stem, a.profile)


def text_fields(doc):
    fields = {}
    for p in items(doc.Pages):
        for s, _, kind, *_ in walk(p.Shapes):
            if kind == 6 and s.Name:
                fields.setdefault(s.Name, []).append(s)
    return fields


def substitute(doc, fields):
    slots = text_fields(doc)
    if any(len(slots.get(key, ())) != 1 for key in fields):
        raise Fault("NAME", "Each field must identify one uniquely named text object.")
    for key in fields:
        obj = slots[key][0]
        layer = obj.Layer
        if obj.Locked or layer.Master or layer.IsSpecialLayer or not layer.Editable or not layer.Visible:
            raise Fault("CONTEXT", "Field is on a locked or unavailable layer.")
    for key, text in fields.items():
        obj = slots[key][0]
        x, y = obj.LeftX, obj.TopY
        obj.Text.Story.Text = text
        obj.LeftX, obj.TopY = x, y
        if obj.Text.Story.Text.rstrip("\r") != text.replace("\r\n", "\r").replace("\n", "\r").rstrip("\r"):
            raise Fault("VERIFY", "Corel returned different replacement text.")
    return {"updated": list(fields)}


def replace_fields(c, a):
    """Replace uniquely named text fields on the owned working copy, retaining top-left placement."""
    return substitute(c.doc, a.fields)


def publish_series(c, a):
    """Publish a table of text substitutions with one shared profile. Check complete and each row's ok, path or error message."""
    fields = text_fields(c.doc)
    if len({r.stem.casefold() for r in a.rows}) != len(a.rows):
        raise Fault("INVALID", "Each variant needs a unique output stem.")
    for r in a.rows:
        c.files.destination(r.stem, ".pdf")
        if any(len(fields.get(key, ())) != 1 for key in r.fields):
            raise Fault("NAME", "Each column must identify one uniquely named text object.")
    results = []
    with TemporaryDirectory(dir=c.files.root) as tmp:
        template = Path(tmp) / "variant.cdr"
        c.draw.save_clone(c.doc, template)
        for r in a.rows:
            clone = None
            try:
                if not same(c.app.ActiveDocument, c.doc):
                    raise Fault("CONTEXT", "Document switched during series.")
                candidate = c.app.OpenDocumentAsCopy(str(template), c.app.CreateStructOpenOptions())
                if same(candidate, c.doc) or candidate.FullFileName or not same(candidate, c.app.ActiveDocument):
                    raise Fault("CONTEXT", "Expected an active unsaved independent copy.")
                clone = candidate
                verify_profiles(clone, profiles(c.doc))
                clone.Unit = 3
                substitute(clone, r.fields)
                result = publish(clone, c.files, r.stem, a.profile)
                results.append({"stem": r.stem, "ok": True, **result})
            except Fault as e:
                results.append({"stem": r.stem, "ok": False, "code": e.code, "message": str(e)})
                if e.code == "CONTEXT":
                    break
            except Exception:
                # Preserve the ledger of files already published. A COM exception
                # leaves the current row uncertain; do not start another variant.
                results.append({"stem": r.stem, "ok": False, "code": "ROW_FAILED"})
                break
            finally:
                if clone is not None and not clone.FullFileName and same(clone, c.app.ActiveDocument):
                    clone.Dirty = False
                    clone.Close()
        results.extend({"stem": row.stem, "ok": False, "code": "SKIPPED"} for row in a.rows[len(results):])
    return {"rows": results, "complete": all(r["ok"] for r in results)}
