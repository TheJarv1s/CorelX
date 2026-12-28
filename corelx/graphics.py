"""Word-level typography, page-local guides and bounded native SVG publication."""
from math import isfinite
import re
import xml.etree.ElementTree as ET
from xml.dom import minidom

from .draw import check_size, items, same
from .editing import color_values, inside, native_color
from .layout import row, shape, shape_range
from .model import Fault, PAGE_SHAPES
from .tree import walk
from .vectors import _command_group, _delete_quietly, _is_dirty, _restore_dirty, from_page_xy, to_page_xy


def format_word(c, a):
    """Style one exact case-sensitive whole word in editable text. Choose its occurrence (1-based); omitted style fields are retained."""
    s = shape(c.doc, a.shape_id, {6})
    original = s.Text.Story.Text
    pattern = r"(?<!\w)" + re.escape(a.word) + r"(?!\w)"
    matches = list(re.finditer(pattern, original))
    if len(matches) < a.occurrence:
        raise Fault("NOT_FOUND", "This word occurrence does not exist in the story.")
    match = matches[a.occurrence - 1]
    # COM ranges use UTF-16 offsets and an exclusive end. Check before writing.
    start = len(original[:match.start()].encode("utf-16-le")) // 2
    end = start + len(a.word.encode("utf-16-le")) // 2
    span = s.Text.Range(start, end)
    if span.Text != a.word:
        raise Fault("RANGE", "Corel returned a different character range.")
    for prop, value in (("Bold", a.bold), ("Italic", a.italic), ("Size", a.size_pt)):
        if value is not None:
            setattr(span, prop, value)
    if a.color is not None:
        span.Fill.ApplyUniformFill(native_color(c.app, a.color))
    observed = s.Text.Range(start, end)
    color = color_values(observed.Fill.UniformColor) if observed.Fill.Type == 1 else None
    if (s.Text.Story.Text != original or observed.Text != a.word
            or (a.bold is not None and bool(observed.Bold) != a.bold)
            or (a.italic is not None and bool(observed.Italic) != a.italic)
            or (a.size_pt is not None and abs(observed.Size - a.size_pt) > .02)
            or (a.color is not None and color != a.color.model_dump())):
        raise Fault("VERIFY", "The requested text or its formatting did not match Corel's readback.")
    return {**row(c.doc.ActivePage, s), "word": a.word, "occurrence": a.occurrence,
            "bold": bool(observed.Bold), "italic": bool(observed.Italic), "size_pt": observed.Size,
            "color": color, "overflow": False if s.Text.IsArtisticText else bool(s.Text.Overflow)}


def create_guide(c, a):
    """Create a nonprinting page-local vertical guide measured from the left, or horizontal guide from the top, in mm."""
    p = c.doc.ActivePage
    vertical = a.orientation == "vertical"
    if a.position_mm > (p.SizeWidth if vertical else p.SizeHeight):
        raise Fault("BOUNDS", "Guide lies outside the active page.")
    layer = p.GuidesLayer
    if layer.Master or layer.Printable or not layer.Editable:
        raise Fault("CONTEXT", "Expected an editable nonprinting page guide layer.")
    if sum(1 for _ in walk(p.Shapes)) >= 100:
        raise Fault("LIMIT", "Test shape limit reached.")
    x, y = p.LeftX + a.position_mm, p.TopY - a.position_mm
    pts = (x, p.TopY, x, p.BottomY) if vertical else (p.LeftX, y, p.RightX, y)
    active = c.doc.ActiveLayer
    try:
        # Corel 26.2 routes CreateGuide to the master unless the local guides layer is active.
        layer.Activate()
        s = layer.CreateGuide(*pts)
    finally:
        if same(c.app.ActiveDocument, c.doc):
            active.Activate()
    if s.Type != 9 or s.Layer.Master or s.Layer.Printable or not any(v.StaticID == s.StaticID for v in items(layer.Shapes)):
        raise Fault("VERIFY", "Corel did not create a page-local guide.")
    g = s.Guide
    offsets = ([g.Point1X - p.LeftX, g.Point2X - p.LeftX] if vertical
               else [p.TopY - g.Point1Y, p.TopY - g.Point2Y])
    check_size(offsets, [a.position_mm] * 2)
    return {"shape_id": s.StaticID, "page": p.Index, "orientation": a.orientation,
            "position_mm": offsets[0], "printable": bool(layer.Printable)}


def create_angled_guide(c, a):
    """Create a nonprinting page-local angled guide through (x_mm, y_mm) at angle_deg CCW."""
    p = c.doc.ActivePage
    inside(p, a.x_mm, a.y_mm)
    layer = p.GuidesLayer
    if layer.Master or layer.Printable or not layer.Editable:
        raise Fault("CONTEXT", "Expected an editable nonprinting page guide layer.")
    if sum(1 for _ in walk(p.Shapes)) >= PAGE_SHAPES:
        raise Fault("LIMIT", "Test shape limit reached.")
    gx, gy = to_page_xy(c.doc, p, a.x_mm, a.y_mm)
    active = c.doc.ActiveLayer
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create angled guide"):
        try:
            # Corel 26.2 routes CreateGuideAngle to the master unless the local guides layer is active.
            layer.Activate()
            s = layer.CreateGuideAngle(gx, gy, float(a.angle_deg))
        finally:
            if same(c.app.ActiveDocument, c.doc):
                active.Activate()
        if (s is None or s.Type != 9 or s.Layer.Master or s.Layer.Printable
                or not any(v.StaticID == s.StaticID for v in items(layer.Shapes))):
            if s is not None:
                _delete_quietly(s, c.doc, was_dirty)
            else:
                _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create a page-local angled guide.")
    g = s.Guide
    p1 = list(from_page_xy(c.doc, p, g.Point1X, g.Point1Y))
    p2 = list(from_page_xy(c.doc, p, g.Point2X, g.Point2Y))
    return {
        "shape_id": s.StaticID,
        "page": p.Index,
        "guide_type": g.Type,
        "angle_deg": float(g.Angle),
        "point1_mm": p1,
        "point2_mm": p2,
        "printable": bool(layer.Printable),
    }


SVG = "{http://www.w3.org/2000/svg}"
COREL_DTD = b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'


def tracking_offsets(doc, page, selected):
    """Measure the extra distance per glyph gap in a disposable copy, in document mm."""
    picked = {selected.StaticID} if selected is not None else set()
    targets = {}
    for index,(s,sid,kind,parent,_) in enumerate(walk(page.Shapes)):
        if selected is not None and sid not in picked and parent not in picked:
            continue
        picked.add(sid)
        if kind == 6 and s.Text.IsArtisticText and s.Text.Story.CharSpacing:
            text = s.Text.Story.Text
            if len(text) < 2:
                continue
            if (not re.fullmatch(r"[\x20-\x7e\u00c0-\u024f\u0370-\u052f]+", text)
                    or s.RotationAngle or s.AbsoluteSkew):
                raise Fault("SVG_TEXT", "Export transformed or complex tracked text with text_as_curves.")
            targets[index] = (text,s.SizeWidth)
    if not targets:
        return {}
    clone = doc.Clone()
    if same(clone, doc):
        raise Fault("CONTEXT", "Expected an independent text measuring copy.")
    try:
        clone.Unit = doc.Unit
        offsets = {}
        for i,(s,_,_,_,_) in enumerate(walk(clone.Pages.Item(page.Index).Shapes)):
            if i not in targets:
                continue
            text,width = targets[i]
            if s.Type != 6 or s.Text.Story.Text != text or text in offsets:
                raise Fault("SVG_TEXT", "Export ambiguous tracked text as curves or select one label.")
            s.Text.Story.CharSpacing = 0
            offsets[text] = (width-s.SizeWidth)/(len(text)-1)
        if len(offsets) != len(targets):
            raise Fault("SVG_TEXT", "Could not measure every tracked label.")
        return offsets
    finally:
        clone.Dirty = False
        clone.Close()


def retain_svg_tracking(path, offsets, size):
    # Validate Corel output before parsing its XML. Preserve namespace declarations and stylesheet CDATA.
    scale = verify_svg(path, size)["view_box"][2]/size[0]
    with minidom.parse(str(path)) as xml:
        nodes = xml.getElementsByTagNameNS(SVG[1:-1], "text")
        for text,gap in offsets.items():
            matches = [n for n in nodes if len(n.childNodes)==1 and n.firstChild.nodeType==n.TEXT_NODE
                       and n.firstChild.data==text]
            if len(matches) != 1:
                raise Fault("SVG_TEXT", "Live tracked text has no unique plain SVG label. Export the object separately or as curves.")
            node, = matches
            ancestor = node
            while ancestor.nodeType == ancestor.ELEMENT_NODE:
                if ancestor.hasAttribute("transform"):
                    raise Fault("SVG_TEXT", "Export transformed tracked SVG text as curves.")
                ancestor = ancestor.parentNode
            if node.hasAttribute("dx") or len(node.getAttribute("x").replace(","," ").split()) != 1:
                raise Fault("SVG_TEXT", "SVG text already has per-character positions.")
            node.setAttribute("dx", " ".join(["0"]+[f"{gap*scale:.6f}"]*(len(text)-1)))
        path.write_bytes(xml.toxml(encoding="utf-8"))


def verify_svg(path, size, text_as_curves=False):
    if path.stat().st_size > 64_000_000:
        raise Fault("LIMIT", "SVG exceeds the local verification budget.")
    raw = path.read_bytes()
    if re.search(br"<!DOCTYPE|<!ENTITY|<\?(?!xml\s)", raw, re.I):
        raise Fault("VERIFY", "Unexpected SVG declaration.")
    root = ET.fromstring(raw)
    if root.tag != SVG + "svg":
        raise Fault("VERIFY", "Missing SVG root.")
    if text_as_curves and root.find(".//" + SVG + "text") is not None:
        raise Fault("VERIFY", "Corel left editable text in an outlined SVG.")
    sizes = [re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)mm", root.get(k, "")) for k in ("width", "height")]
    if not all(sizes):
        raise Fault("VERIFY", "Expected physical SVG dimensions in mm.")
    dims = [float(m[1]) for m in sizes]
    check_size(dims, size, .05)
    view = [float(v) for v in root.get("viewBox", "").replace(",", " ").split()]
    if len(view) != 4 or not all(isfinite(v) for v in view) or min(view[2:]) <= 0:
        raise Fault("VERIFY", "Invalid SVG viewBox.")
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1].lower() in {"script", "foreignobject", "a", "animate", "set", "animatetransform", "animatemotion"}:
            raise Fault("VERIFY", "Unexpected active SVG content.")
        values = list(node.attrib.values())
        if node.tag == SVG + "style":
            values.append(node.text or "")
        for key, value in node.attrib.items():
            local = key.rsplit("}", 1)[-1].lower()
            if local.startswith("on") or local == "base":
                raise Fault("VERIFY", "Unexpected SVG event or base URI.")
            if local in {"href", "src"} and not (value.startswith("#") or
                    (node.tag == SVG + "image" and re.fullmatch(r"data:image/(?:png|jpeg);base64,[A-Za-z0-9+/=\s]+", value))):
                raise Fault("VERIFY", "An SVG resource is not embedded.")
        for value in values:
            urls = re.findall(r"url\s*\(([^)]*)\)", value, re.I)
            if "@import" in value.lower() or any(not ref.strip().strip("'\"").startswith("#") for ref in urls):
                raise Fault("VERIFY", "External SVG style reference.")
    return {"size_mm": dims, "view_box": view}


def export_svg(c, a):
    """Export the active page, or one explicit top-level shape, through Corel's native SVG filter. Use a new filename stem."""
    p = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {1, 2, 3, 5, 6, 7, 23}) if a.shape_id is not None else None
    area = s.BoundingBox if s is not None else p.BoundingBox
    size = [area.Width, area.Height]
    if min(size) <= 0:
        raise Fault("GEOMETRY", "SVG needs a positive viewport.")

    def write(path):
        offsets = {} if a.text_as_curves else tracking_offsets(c.doc, p, s)
        selection = items(c.doc.SelectionRange) if s is not None else []
        try:
            if s is not None:
                s.CreateSelection()
                selected = c.doc.SelectionRange
                if selected.Count != 1 or selected.Item(1).StaticID != s.StaticID:
                    raise Fault("CONTEXT", "Expected only the requested shape.")
            options = c.app.CreateStructExportOptions()
            options.ExportArea = area
            ex = c.doc.ExportEx(str(path), 1345, 2 if s is not None else 1, options, None)
            ex.Units = 1  # svgMillimeters
            ex.EmbedJavaScript = False
            ex.EmbedImages = True
            ex.TextAsCurves = a.text_as_curves
            ex.EmbedFont = False
            ex.Finish()
            # Corel emits a legacy external DTD even for fully embedded SVG 1.1.
            if path.stat().st_size > 64_000_000:
                raise Fault("LIMIT", "SVG exceeds the local verification budget.")
            data = path.read_bytes()
            if COREL_DTD in data[:512]:
                path.write_bytes(data.replace(COREL_DTD, b"", 1))
            if offsets:
                retain_svg_tracking(path, offsets, size)
        finally:
            if s is not None and same(c.app.ActiveDocument, c.doc):
                c.doc.ClearSelection()
                if selection:
                    shape_range(c, selection).CreateSelection()

    return c.files.publish(a.stem, ".svg", write, lambda path: verify_svg(path, size, a.text_as_curves))
