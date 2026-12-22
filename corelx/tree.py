"""Traverse owned pages, group members and clipped artwork with shared bounds."""
from .model import Fault


MAX_PAGE_SHAPES = 5000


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
