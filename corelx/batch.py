"""Bulk vector creation through a private, adapter-generated Corel import."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from . import editing
from .draw import Draw, bounds, check_size, items, same
from .model import BatchPath, CMYKColor, Cubic, Fault, PAGE_SHAPES, ShapeList
from .storage import plain


SHAPES = TypeAdapter(ShapeList)


def load_shapes(args, assets):
    if args.shapes is not None:
        return args.shapes
    _, raw = assets.get(args.asset, {".json"})
    try:
        return SHAPES.validate_json(raw.decode("utf-8-sig"))
    except (UnicodeError, ValidationError) as exc:
        where = ""
        if isinstance(exc, ValidationError):
            loc = exc.errors(include_input=False, include_context=False)[0]["loc"]
            if loc and isinstance(loc[0], int):
                where = f" at shapes[{loc[0]}]"
        raise Fault("INVALID", "Invalid UTF-8 batch asset" + where + ".") from None


def preflight(shapes, width, height, existing):
    if existing + len(shapes) > PAGE_SHAPES:
        raise Fault("LIMIT", "Batch exceeds the 5,000 top-level shapes per page limit.")
    page = SimpleNamespace(SizeWidth=width, SizeHeight=height)
    for i, shape in enumerate(shapes):
        try:
            if isinstance(shape, BatchPath):
                points = [shape.start]
                for seg in shape.segments:
                    if isinstance(seg, Cubic):
                        points.extend((seg.control1, seg.control2))
                    points.append(seg.end)
                if all(p == points[0] for p in points):
                    raise Fault("GEOMETRY", "Path requires distinct points.")
                for p in points:
                    editing.inside(page, p.x_mm, p.y_mm)
            else:
                editing.inside(page, shape.x_mm, shape.y_mm, shape.width_mm, shape.height_mm)
        except Fault as exc:
            raise Fault(exc.code, f"shapes[{i}]: {exc}") from None


def paint(style):
    if style is None:
        return "none"
    color = style.color
    if isinstance(color, CMYKColor):
        return "#000000"  # Replaced with a native CMYK color before the group is committed.
    return f"#{color.r:02x}{color.g:02x}{color.b:02x}"


def xy(point):
    return f"{point.x_mm} {point.y_mm}"


def element(s, index):
    fill = paint(s.fill)
    outline = paint(s.outline)
    # An outline-only batch element is unfilled. An unstyled element has a black fill.
    if "fill" not in s.model_fields_set and s.outline is None:
        fill = "#000000"
    attrs = f'id="cx{index}" fill="{fill}" stroke="{outline}"'
    if s.outline:
        attrs += f' stroke-width="{s.outline.width_mm}"'
    if isinstance(s, BatchPath):
        d = ["M" + xy(s.start)]
        for seg in s.segments:
            if isinstance(seg, Cubic):
                d.append(f"C{xy(seg.control1)} {xy(seg.control2)} {xy(seg.end)}")
            else:
                d.append("L" + xy(seg.end))
        if s.closed:
            d.append("Z")
        return f'<path {attrs} d="{" ".join(d)}"/>'
    if s.type == "rect":
        radius = min(s.radius_mm, s.width_mm / 2, s.height_mm / 2)
        rounded = f' rx="{radius}" ry="{radius}"' if radius else ""
        return f'<rect {attrs} x="{s.x_mm}" y="{s.y_mm}" width="{s.width_mm}" height="{s.height_mm}"{rounded}/>'
    rx, ry = s.width_mm / 2, s.height_mm / 2
    return f'<ellipse {attrs} cx="{s.x_mm + rx}" cy="{s.y_mm + ry}" rx="{rx}" ry="{ry}"/>'


def target_layer(doc, name):
    if name is None:
        return doc.ActiveLayer
    for layer in items(doc.ActivePage.Layers, limit=32):
        if layer.Name == name:
            if layer.Master or layer.IsSpecialLayer or not layer.Editable or not layer.Visible:
                raise Fault("CONTEXT", "Target layer is not editable.")
            return layer
    raise Fault("NOT_FOUND", "Target layer does not exist on the active page.")


def import_shapes(draw, doc, shapes, root, return_ids, layer):
    app, page = draw.app, doc.ActivePage
    count, width, height = layer.Shapes.Count, page.SizeWidth, page.SizeHeight
    anchor_name = "cxOrigin" + uuid4().hex
    plain(root)
    with TemporaryDirectory(dir=root) as tmp:
        path = Path(tmp) / "geometry.svg"
        with path.open("x", encoding="utf-8") as f:
            f.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}mm" height="{height}mm" viewBox="0 0 {width} {height}">')
            f.write(f'<rect id="{anchor_name}" width="{width}" height="{height}" fill="#ff00ff"/>')
            for i, s in enumerate(shapes):
                f.write(element(s, i))
            f.write("</svg>")
        layer.ImportEx(str(path), 1345, None).Finish()
    if layer.Shapes.Count != count + 1:
        raise Fault("VERIFY", "Unexpected Corel SVG import result.")
    group = layer.Shapes.First
    if group.Type != 7 or group.Shapes.Count != len(shapes) + 1:
        raise Fault("VERIFY", "Corel did not preserve the requested shape count.")
    anchor = group.Shapes.Last
    if anchor.Name != anchor_name:
        raise Fault("VERIFY", "Missing batch registration rectangle.")
    group.Move(page.LeftX - anchor.LeftX, page.TopY - anchor.TopY)
    members = group.Shapes
    for i, s in enumerate(shapes):
        cmyk = any(style and isinstance(style.color, CMYKColor) for style in (s.fill, s.outline))
        rounded = not isinstance(s, BatchPath) and s.type == "rect" and s.radius_mm > 0
        if cmyk or rounded:
            native = members.Item(len(shapes) - i)
            # Corel v26 drops the SVG id for rounded rectangles. Verify the
            # geometry before restoring our internal tracking name.
            if rounded and not native.Name:
                check_size(bounds(page, native), (s.x_mm, s.y_mm, s.width_mm, s.height_mm))
                native.Name = f"cx{i}"
            if native.Name != f"cx{i}":
                raise Fault("VERIFY", f"Corel changed object order at shapes[{i}].")
            if cmyk:
                editing.apply_style(app, native, s)
    ungrouped = group.UngroupEx()
    ids = []
    if return_ids or any(s.name is not None for s in shapes):
        # Read the actual final top-level objects, not pre-ungroup handles.
        by_name = {}
        for i in range(1, ungrouped.Count + 1):
            native = ungrouped.Item(i)
            name = native.Name
            if name != anchor_name:
                if name in by_name:
                    raise Fault("VERIFY", "Duplicate imported shape name.")
                by_name[name] = native
        expected = [f"cx{i}" for i in range(len(shapes))]
        if set(by_name) != set(expected):
            raise Fault("VERIFY", "Corel changed imported shape names.")
        for name, spec in zip(expected, shapes):
            native = by_name[name]
            if spec.name is not None:
                native.Name = spec.name
                if native.Name != spec.name:
                    raise Fault("VERIFY", "Corel did not retain the requested shape name.")
            if return_ids:
                ids.append(native.StaticID)
    anchor.Delete()
    if layer.Shapes.Count != count + len(shapes):
        raise Fault("VERIFY", "Corel did not create the expected number of top-level shapes.")
    result = dict(created_count=len(shapes), error_count=0, errors=[], layer_name=layer.Name)
    if return_ids:
        result["shape_ids"] = ids
    return result


def create(service, record, a):
    shapes = load_shapes(a, service.assets)
    doc, draw = record.doc, service.draw
    page, app = doc.ActivePage, draw.app
    layer = target_layer(doc, a.layer_name)
    count = page.Shapes.Count
    preflight(shapes, page.SizeWidth, page.SizeHeight, count)
    prior = app.Optimization
    record.blocked = True
    try:
        app.Optimization = True
        doc.BeginCommandGroup(a.label)
        try:
            result = import_shapes(draw, doc, shapes, record.files.root, a.return_ids, layer)
        except Exception:
            # Close our group before Undo. Never undo an earlier user command.
            doc.EndCommandGroup()
            if same(app.ActiveDocument, doc) and page.Shapes.Count != count:
                doc.Undo()
            if same(app.ActiveDocument, doc) and Draw.matches_snapshot(record.state, draw.snapshot(doc)):
                doc.Dirty = False
                record.blocked = False
                raise Fault("BATCH_FAILED", "Batch failed. Original document state verified; zero shapes committed.") from None
            raise Fault("BATCH_UNKNOWN", "Batch failed. Document locked for inspection; do not retry.") from None
        else:
            doc.EndCommandGroup()
    finally:
        app.Optimization = prior
        app.Refresh()
    return service.finish(record, a, {**result, "layer": layer.Name, "label": a.label})
