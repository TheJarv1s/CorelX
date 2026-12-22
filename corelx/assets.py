"""Local operator grants. MCP clients can select an ID, never submit a filename."""
import io
import json
import os
from pathlib import Path
import re
from xml.etree import ElementTree as ET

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


class Assets:
    def __init__(self):
        self.data = {}
        self.open_cdr = {}
        manifest = os.environ.get("CORELX_ASSET_MANIFEST")
        if not manifest:
            return
        path = Path(manifest)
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
                    if not file.is_absolute() or str(file).startswith(("\\\\", "//")) or ":" in str(file)[2:]:
                        raise ValueError("Expected local template")
                    plain(file)
                    if not file.is_file():
                        raise ValueError("Missing template")
                    self.open_cdr[name] = file.resolve(strict=True)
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

    def add(self, name, ext, data):
        if sum(len(x[1]) for x in self.data.values()) + len(data) > 128_000_000:
            raise Fault("LIMIT", "Session asset byte budget exceeded.")
        self.data[name] = (ext, data)

    def get(self, name, extensions):
        entry = self.data.get(name)
        if not entry or entry[0] not in extensions:
            raise Fault("ASSET", "Unknown asset ID or incompatible type.")
        return entry
