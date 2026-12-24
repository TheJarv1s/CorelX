"""Traverse owned pages, group members and clipped artwork with shared bounds."""
from .model import Fault


MAX_PAGE_SHAPES = 5000


def inert_marker(shape, scale_mm=1):
    """Allow only an unpainted, submicron cdrNoShape record, preserved in the copy."""
    return (0 <= shape.SizeWidth * scale_mm <= 0.001 and 0 <= shape.SizeHeight * scale_mm <= 0.001
            and not shape.Name and not shape.Locked and shape.PowerClip is None
            and not shape.Effects.Count and not shape.Fill.Type and not shape.Outline.Type)


def walk(collection, parent=None, relation="page", budget=None, depth=0):
    if budget is None:
        budget = [MAX_PAGE_SHAPES]
    count = collection.Count
    if depth > 12 or count > budget[0]:
        raise Fault("LIMIT", "Test page exceeds the shape or nesting limit.")
    budget[0] -= count
    for i in range(1, count + 1):
        s = collection.Item(i)
        sid, kind = s.StaticID, s.Type
        yield s, sid, kind, parent, relation
        if kind == 7:
            yield from walk(s.Shapes, sid, "group", budget, depth + 1)
        clip = s.PowerClip
        if clip is not None:
            yield from walk(clip.Shapes, sid, "clip", budget, depth + 1)


def snapshot_rows(collection, left, top, scale):
    """Read the exact full tree through v26 IDispatch without per-shape wrappers.

    Unlike FindShapes, this traverses every item, including hidden/inert records,
    group members and clipped artwork, with the same count/depth budget as walk.
    The interface-local DISPID cache is limited to this one page snapshot.
    """
    ids = {}

    def get(obj, interface, name, *args):
        key = (interface, name)
        if key not in ids:
            ids[key] = obj.GetIDsOfNames(name)
        return obj.Invoke(ids[key], 0, 2, True, *args)  # DISPATCH_PROPERTYGET

    budget = [MAX_PAGE_SHAPES]

    def visit(coll, parent=None, relation="page", depth=0):
        count = get(coll, "IVGShapes", "Count")
        if depth > 12 or count > budget[0]:
            raise Fault("LIMIT", "Test page exceeds the shape or nesting limit.")
        budget[0] -= count
        for i in range(1, count + 1):
            s = get(coll, "IVGShapes", "Item", i)
            sid, kind = get(s, "IVGShape", "StaticID"), get(s, "IVGShape", "Type")
            layer = get(s, "IVGShape", "Layer")
            box = (get(s, "IVGShape", "LeftX") - left, top - get(s, "IVGShape", "TopY"),
                   get(s, "IVGShape", "SizeWidth"), get(s, "IVGShape", "SizeHeight"))
            yield (sid, kind, parent, relation, get(layer, "IVGLayer", "Name"),
                   get(s, "IVGShape", "Name"), *(v * scale for v in box))
            if kind == 7:
                yield from visit(get(s, "IVGShape", "Shapes"), sid, "group", depth + 1)
            clip = get(s, "IVGShape", "PowerClip")
            if clip is not None:
                yield from visit(get(clip, "IVGPowerClip", "Shapes"), sid, "clip", depth + 1)

    return tuple(visit(collection._oleobj_))
