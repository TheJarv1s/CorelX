"""Native v26 vector fabrication and document-local symbols on guarded scratch pages."""
from .draw import bounds, check_size, items, same
from .editing import color_values, inside, native_color, place
from .layout import row, shape
from .model import Fault
from .tree import walk


def room(page, extra):
    if sum(1 for _ in walk(page.Shapes)) + extra > 100:
        raise Fault("LIMIT", "Test page shape budget exceeded.")


def plain_vector(s):
    if s.Type not in (1, 2, 3, 7) or s.PowerClip is not None or s.Effects.Count:
        raise Fault("SHAPE_TYPE", "Expected plain vector artwork without attached effects or PowerClip.")


def outline_to_object_copy(c, a):
    """Make a filled curve from the stroke of a plain vector, positioned by its new top left in mm. Preserve the original stroke and fill."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {1, 2, 3})
    plain_vector(src)
    if not src.Outline.Type or src.Outline.Width <= 0:
        raise Fault("OUTLINE", "Expected a visible stroke with positive width.")
    _, _, w, h = src.GetBoundingBox(0., 0., 0., 0., True)
    inside(p, a.x_mm, a.y_mm, w, h)
    room(p, 1)
    duplicate = src.Duplicate(0, 0)
    if same(duplicate, src):
        raise Fault("CONTEXT", "Expected an independent stroke copy.")
    duplicate.Fill.ApplyNoFill()
    result = duplicate.Outline.ConvertToObject()
    if result.Type != 3 or result.StaticID == a.shape_id or not result.Fill.Type or result.Outline.Type:
        raise Fault("VERIFY", "Corel did not produce an independent filled stroke curve.")
    result.Name = ""
    place(p, result, a.x_mm, a.y_mm)
    return {**row(p, result), "source_id": a.shape_id, "subpaths": result.Curve.SubPaths.Count}


def break_apart_curve_copy(c, a):
    """Split an independent copy of a compound curve into one top-level curve per subpath. Return part IDs and boxes; keep the compound original."""
    p = c.doc.ActivePage
    src = shape(c.doc, a.shape_id, {3})
    plain_vector(src)
    count = src.Curve.SubPaths.Count
    if count < 2:
        raise Fault("SUBPATHS", "Expected a compound curve with at least two subpaths.")
    room(p, count)
    duplicate = src.Duplicate(0, 0)
    if same(duplicate, src):
        raise Fault("CONTEXT", "Expected an independent compound copy.")
    parts = items(duplicate.BreakApartEx())
    ids = {s.StaticID for s in parts}
    if len(ids) != count or a.shape_id in ids or any(s.Type != 3 or s.Curve.SubPaths.Count != 1 for s in parts):
        raise Fault("VERIFY", "Corel did not produce one independent curve per subpath.")
    for s in parts:
        s.Name = ""
    return {"source_id": a.shape_id, "parts": [row(p, s) for s in parts]}


def definitions(doc):
    collection = doc.SymbolLibrary.Symbols
    if collection.Count > 64:
        raise Fault("LIMIT", "Document symbol definition budget exceeded.")
    return items(collection)


def local_definition(doc, name):
    found = [d for d in definitions(doc) if d.Name == name]
    if len(found) != 1:
        raise Fault("SYMBOL", "Local symbol name not found.")
    d = found[0]
    if d.Linked or d.HasLinks or d.Nested or not d.Editable:
        raise Fault("SYMBOL", "Expected an editable embedded definition without nested or external symbols.")
    return d


def define_symbol(c, a):
    """Turn a plain vector or all-vector group into the first instance of a new named local symbol. The new instance ID is returned."""
    src = shape(c.doc, a.shape_id, {1, 2, 3, 7})
    plain_vector(src)
    if src.Type == 7:
        for s, *_ in walk(src.Shapes):
            plain_vector(s)
    existing = definitions(c.doc)
    if len(existing) >= 64 or any(d.Name.casefold() == a.name.casefold() for d in existing):
        raise Fault("SYMBOL", "Choose an unused local symbol name within the definition budget.")
    result = src.ConvertToSymbol(a.name)
    d = local_definition(c.doc, a.name)
    if result.Type != 23 or result.Symbol.Definition.Name != a.name or d.InstanceCount != 1:
        raise Fault("VERIFY", "Corel did not create the first local instance.")
    return {**row(c.doc.ActivePage, result), "symbol": d.Name, "instance_count": d.InstanceCount}


def place_symbol(c, a):
    """Insert another linked instance of an existing document-local symbol in a specified box in mm."""
    p = c.doc.ActivePage
    d = local_definition(c.doc, a.name)
    inside(p, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    room(p, 1)
    before = d.InstanceCount
    s = c.doc.ActiveLayer.CreateSymbol(p.LeftX+a.x_mm, p.TopY-a.y_mm, a.name, c.doc.SymbolLibrary)
    if s.Type != 23 or s.Symbol.Definition.Name != a.name or d.InstanceCount != before + 1:
        raise Fault("VERIFY", "Corel did not add an instance to the requested definition.")
    s.SetSize(a.width_mm, a.height_mm)
    place(p, s, a.x_mm, a.y_mm)
    check_size(bounds(p, s)[2:], [a.width_mm, a.height_mm])
    return {**row(p, s), "symbol": d.Name, "instance_count": d.InstanceCount}


def set_symbol_fill(c, a):
    """Recolor all vector components of one local symbol definition with a uniform fill; all its instances update together."""
    d = local_definition(c.doc, a.name)
    before = d.InstanceCount
    page_layers = {(l.Index, l.Name) for l in items(c.doc.ActivePage.Layers)}
    d.EnterEditMode()
    try:
        if not same(c.doc, c.app.ActiveDocument):
            raise Fault("CONTEXT", "Symbol edit mode switched documents.")
        layer = c.doc.ActiveLayer
        if layer.Master or not layer.Editable or (layer.Index, layer.Name) in page_layers:
            raise Fault("CONTEXT", "Unexpected definition edit layer.")
        leaves = []
        for s, _, kind, *_ in walk(layer.Shapes):
            plain_vector(s)
            if s.Locked:
                raise Fault("CONTEXT", "Definition contains locked artwork.")
            if kind != 7:
                leaves.append(s)
        if not leaves:
            raise Fault("SYMBOL", "Definition contains no vector components.")
        color = native_color(c.app, a.color)
        for s in leaves:
            s.Fill.ApplyUniformFill(color)
            if color_values(s.Fill.UniformColor) != a.color.model_dump():
                raise Fault("VERIFY", "Definition fill readback failed.")
    finally:
        d.LeaveEditMode()
    if d.InstanceCount != before or not same(c.doc, c.app.ActiveDocument):
        raise Fault("VERIFY", "Symbol instance count or active document changed.")
    return {"symbol": a.name, "instance_count": before, "components": len(leaves), "fill": a.color.model_dump()}
