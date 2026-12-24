"""Local operator grants. MCP clients can select an ID, never submit a filename."""
import io
import json
import os
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from PIL import Image

from .model import BATCH_BYTES, Fault
from .storage import plain


def svg(data):
    text = data.decode("utf-8-sig")
    text = re.sub(r"^\s*<\?xml\s+[^?]*\?>", "", text, count=1)
    if "<!" in text or "<?" in text:
        raise ValueError("Unsupported SVG declaration")
    root = ET.fromstring(text)
    namespace = "{http://www.w3.org/2000/svg}"
    if root.tag != namespace + "svg":
        raise ValueError("Expected SVG")
    nodes = list(root.iter())
    if len(nodes) > 80:
        raise ValueError("SVG node limit")
    for node in nodes:
        if node.tag not in {namespace + tag for tag in ("svg", "g", "rect", "circle", "ellipse", "path", "line", "polygon", "polyline")}:
            raise ValueError("Unsupported SVG element")
        for key, value in node.attrib.items():
            if key in {"fill", "stroke"}:
                ok = re.fullmatch(r"none|#[a-fA-F0-9]{3}|#[a-fA-F0-9]{6}", value)
            elif key in {"x", "y", "x1", "x2", "y1", "y2", "rx", "ry", "r", "cx", "cy",
                         "width", "height", "stroke-width", "viewBox", "points", "d"}:
                ok = len(value) <= 8192 and re.fullmatch(r"[0-9 .,+\-eEMmLlHhVvCcQqSsTtAaZz\s]+", value)
            else:
                ok = False
            if not ok:
                raise ValueError("Unsupported SVG attribute")
        if (node.text or "").strip() or (node.tail or "").strip():
            raise ValueError("SVG text is unsupported")
    # Corel's SVG importer expects a default namespace, rather than prefixed shape tags.
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    return ET.tostring(root, encoding="utf-8")


def read_local(path, limit):
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")) or ":" in str(path)[2:]:
        raise ValueError("Expected local absolute path")
    plain(path)
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Asset too large")
    return data


def closed_cdr(path, *, allow_legacy=False):
    """Check a trusted operator grant before Corel sees the staged bytes."""
    try:
        data = read_local(path, 128_000_000)
        if data.startswith(b"RIFF") and data[8:11] == b"CDR":
            if not allow_legacy:
                raise Fault("TEMPLATE_FORMAT", "Legacy RIFF CDR. Open the saved file in CorelDRAW first or authorize this trusted file with --allow-legacy-cdr.")
            if len(data) < 16 or int.from_bytes(data[4:8], "little") + 8 != len(data):
                raise Fault("TEMPLATE_FORMAT", "Legacy RIFF size mismatch.")
            if any(marker in data.lower() for marker in (b"vbaproject", b"__srp_", b"vba project")):
                raise Fault("TEMPLATE_FORMAT", "Possible embedded VBA in the legacy CDR.")
            return data
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            names = [entry.filename.casefold() for entry in entries]
            if len(entries) > 2048 or sum(entry.file_size for entry in entries) > 512_000_000:
                raise Fault("LIMIT", "CDR package exceeds the local template budget.")
            if "content/root.dat" not in names or len(set(names)) != len(names):
                raise Fault("TEMPLATE_FORMAT", "Open and save this CDR in CorelDRAW before using it as a template.")
            if "mimetype" not in archive.namelist() or archive.getinfo("mimetype").file_size > 128:
                raise Fault("TEMPLATE_FORMAT", "Missing CorelDRAW drawing package type.")
            if any(entry.flag_bits & 1 for entry in entries) or any(
                any(part in {"..", ".", ""} for part in name.rstrip("/").split("/")) or
                ":" in name or "\\" in name or "vba" in name or "macro" in name or
                name.endswith((".gms", ".bin", ".exe", ".dll", ".js", ".vbs"))
                for name in names
            ):
                raise Fault("TEMPLATE_FORMAT", "Use a standard CDR saved without embedded VBA or scripts.")
            if archive.read("mimetype") != b"application/x-vnd.corel.zcf.draw.document+zip":
                raise Fault("TEMPLATE_FORMAT", "Expected a CorelDRAW drawing package.")
        return data
    except (OSError, ValueError, BadZipFile):
        raise Fault("TEMPLATE_FORMAT", "Cannot read a supported CDR package. Open and save it in CorelDRAW first.") from None


def declared_fonts(data):
    """Read the author's CDR font list without opening the document in CorelDRAW."""
    if data.startswith(b"RIFF"):
        return set()
    with ZipFile(io.BytesIO(data)) as archive:
        name = "META-INF/metadata.xml"
        if name not in archive.namelist():
            return set()
        if archive.getinfo(name).file_size > 2_000_000:
            raise Fault("LIMIT", "CDR metadata is too large.")
        raw = archive.read(name)
        if b"<!" in raw:
            raise Fault("TEMPLATE_FORMAT", "Unexpected CDR metadata declaration.")
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            raise Fault("TEMPLATE_FORMAT", "Invalid CDR metadata.") from None
        return {item.text.strip() for fonts in root.iter() if fonts.tag.endswith("}FontsUsed")
                for item in fonts.iter() if item.tag.endswith("}li") and item.text and item.text.strip()}


class Assets:
    def __init__(self, cdr_file=None):
        self.data = {}
        self.open_cdr = {}
        manifest = os.environ.get("CORELX_ASSET_MANIFEST")
        if manifest:
            self.load_manifest(Path(manifest))
        if cdr_file is not None:
            if "local-cdr" in self.data or "local-cdr" in self.open_cdr:
                raise Fault("ASSET", "The manifest already uses the reserved ID local-cdr.")
            self.approve_cdr("local-cdr", Path(cdr_file).absolute())

    def load_manifest(self, path):
        try:
            entries = json.loads(read_local(path, 16384))
            if not isinstance(entries, dict) or len(entries) > 32:
                raise ValueError("Invalid asset list")
            for name, relative in entries.items():
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}", name) or not isinstance(relative, str):
                    raise ValueError("Invalid asset entry")
                file = path.parent / relative
                ext = file.suffix.lower()
                if ext == ".cdr":
                    self.approve_cdr(name, file)
                    continue
                if ext == ".json":
                    self.add(name, ext, read_local(file, BATCH_BYTES))
                    continue
                if ext not in (".png", ".svg"):
                    raise ValueError("Unsupported asset type")
                data = read_local(file, 8_000_000)
                if ext == ".svg":
                    data = svg(data)
                else:
                    with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
                        if im.width * im.height > 8_000_000:
                            raise ValueError("Image too large")
                        buffer = io.BytesIO()
                        im.convert("RGBA").save(buffer, "PNG")
                        data = buffer.getvalue()
                self.add(name, ext, data)
        except (OSError, ValueError, TypeError, ET.ParseError) as e:
            raise Fault("ASSET", "Invalid operator asset manifest or unsupported file.") from e

    def approve_cdr(self, name, path):
        if (path.suffix.lower() != ".cdr" or not path.is_absolute()
                or str(path).startswith(("\\\\", "//")) or ":" in str(path)[2:]):
            raise Fault("ASSET", "Approve a local .cdr file.")
        plain(path)
        if not path.is_file():
            raise Fault("ASSET", "Approved CDR file is missing.")
        self.open_cdr[name] = path

    def add(self, name, ext, data):
        if sum(len(x[1]) for x in self.data.values()) + len(data) > 128_000_000:
            raise Fault("LIMIT", "Session asset byte budget exceeded.")
        self.data[name] = (ext, data)

    def get(self, name, extensions):
        entry = self.data.get(name)
        if not entry or entry[0] not in extensions:
            raise Fault("ASSET", "Unknown asset ID or incompatible type.")
        return entry
