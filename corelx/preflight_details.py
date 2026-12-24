"""Opt-in detailed preflight. Bounding boxes are geometric, not rendered ink limits."""
from .draw import bounds, items
from .model import Fault, PAGE_SHAPES

EDGES = ("left", "top", "right", "bottom")
EPSILON = .02

def side_overflows(box, width, height, bleed=0):
    x,y,w,h=box
    return dict(zip(EDGES,(round(max(0,-x-bleed),6), round(max(0,-y-bleed),6),
                           round(max(0,x+w-width-bleed),6), round(max(0,y+h-height-bleed),6))))

def layer_info(layer):
    if layer.Shapes.Count > PAGE_SHAPES:
        raise Fault("LIMIT", "Layer exceeds the shape budget.")
    included = bool(layer.Visible and layer.Printable and not layer.Master and not layer.IsSpecialLayer)
    return {"name": layer.Name, "visible":bool(layer.Visible), "printable":bool(layer.Printable),
            "editable":bool(layer.Editable), "master":bool(layer.Master), "special":bool(layer.IsSpecialLayer),
            "top_level_count":layer.Shapes.Count, "included_in_extents":included}

def detail_report(doc, bleed_mm, limit):
    rows, pages, total, outside_bleed = [], [], 0, 0
    masters = [layer_info(layer) for layer in items(doc.MasterPage.Layers, limit=32)]
    if doc.MasterPage.Layers.Count > 32:
        raise Fault("LIMIT", "Master page exceeds layer budget.")
    for page in items(doc.Pages, limit=12):
        if page.Layers.Count > 32:
            raise Fault("LIMIT", "Page exceeds layer budget.")
        bleed = float(page.Bleed) if bleed_mm is None else bleed_mm
        if not 0 <= bleed <= 2000:
            raise Fault("VERIFY", "Unexpected page bleed.")
        layers, print_count, outside, beyond, scanned = [], 0, 0, 0, 0
        for layer in items(page.Layers, limit=32):
            info = layer_info(layer)
            layers.append(info)
            if not info["included_in_extents"]:
                continue
            scanned += info["top_level_count"]
            if scanned > PAGE_SHAPES:
                raise Fault("LIMIT", "Page exceeds the shape budget.")
            for shape in items(layer.Shapes):
                if not shape.Visible:
                    continue
                print_count += 1
                box = bounds(page, shape)
                edge = side_overflows(box, page.SizeWidth, page.SizeHeight)
                extra = side_overflows(box, page.SizeWidth, page.SizeHeight, bleed)
                trim = any(v > EPSILON for v in edge.values())
                too_far = any(v > EPSILON for v in extra.values())
                if trim:
                    outside += 1
                    if len(rows) < limit:
                        rows.append({"page":page.Index, "shape_id":shape.StaticID, "type":shape.Type,
                                     "layer":layer.Name, "bounds_mm":box, "outside_trim_mm":edge,
                                     "outside_bleed_mm":extra, "beyond_bleed":too_far,
                                     "locked":bool(shape.Locked)})
                beyond += int(too_far)
        total += outside
        outside_bleed += beyond
        pages.append({"page":page.Index, "name":page.Name, "size_mm":[page.SizeWidth,page.SizeHeight],
                      "bleed_mm":bleed, "layers":layers, "printable_top_level_count":print_count,
                      "outside_trim_count":outside, "outside_bleed_count":beyond})
    if doc.Pages.Count > 12:
        raise Fault("LIMIT", "Document exceeds 12-page budget.")
    return {"pages":pages, "master_layers":masters, "master_artwork_not_measured":any(
        layer["visible"] and layer["printable"] and layer["top_level_count"] for layer in masters),
        "outside_trim_total":total, "outside_bleed_total":outside_bleed,
        "objects_outside_trim":rows, "truncated":total > len(rows), "detail_limit":limit,
        "scope":"Visible top-level objects on visible printable ordinary layers; geometric bounds, not rendered ink, outlines, effects or master art."}
