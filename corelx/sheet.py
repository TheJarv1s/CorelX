"""Grid imposition and alphabetical placement of names on owned documents."""
from itertools import accumulate
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize

from .batch import target_layer
from .draw import MM, bounds, check_size, items, profiles, verify_profiles
from .model import Fault, PAGE_SHAPES
from .tree import inert_marker, walk


def rotated_box(x, y, w, h, frame_w, frame_h, angle):
    return {
        0: (x, y, w, h),
        90: (y, frame_w - x - w, h, w),
        180: (frame_w - x - w, frame_h - y - h, w, h),
        270: (frame_h - y - h, x, h, w),
    }[angle]


def grid_plan(a, page_sizes):
    bleed = getattr(a, "bleed_mm", 0)
    capacity = a.rows * a.columns
    cell_w = (a.width_mm - 2 * a.margin_x_mm - (a.columns - 1) * a.gap_x_mm) / a.columns
    cell_h = (a.height_mm - 2 * a.margin_y_mm - (a.rows - 1) * a.gap_y_mm) / a.rows
    if min(cell_w, cell_h) <= 0 or len(a.slots) > 12 * capacity:
        raise Fault("BOUNDS", "Check sheet size, margins, gaps and the 12-sheet limit.")
    if not any(a.slots):
        raise Fault("INVALID", "Supply at least one source page.")
    plan = [[] for _ in range((len(a.slots) + capacity - 1) // capacity)]
    for index, slot in enumerate(a.slots):
        if slot is None:
            continue
        if slot.page not in page_sizes:
            raise Fault("NOT_FOUND", f"Source page {slot.page} does not exist.")
        width, height = page_sizes[slot.page]
        _, _, rw, rh = rotated_box(0, 0, width, height, width, height, slot.rotation_deg)
        if rw + 2 * bleed > cell_w + 0.0001 or rh + 2 * bleed > cell_h + 0.0001:
            raise Fault("BOUNDS", f"Source page {slot.page} trim and bleed do not fit its cell at 100%.")
        sheet, position = divmod(index, capacity)
        row, col = divmod(position, a.columns)
        x = a.margin_x_mm + col * (cell_w + a.gap_x_mm) + (cell_w - rw) / 2
        y = a.margin_y_mm + row * (cell_h + a.gap_y_mm) + (cell_h - rh) / 2
        plan[sheet].append((position + 1, slot, (x, y, rw, rh)))
    return plan


def artwork_within_allowance(box, size, bleed):
    x, y, w, h = box
    pw, ph = size
    return (all(isfinite(v) for v in box) and min(w, h) >= 0
            and min(x, y) >= -bleed - 0.02 and x + w <= pw + bleed + 0.02
            and y + h <= ph + bleed + 0.02)


def printed_bounds(page, shapes):
    # IVGShapeRange.GetBoundingBox(x, y, width, height, UseOutline=True)
    # returns lower-left document coordinates; translate to page top-left.
    x, y, w, h = shapes.GetBoundingBox(0., 0., 0., 0., True)
    return (x - page.LeftX, page.TopY - y - h, w, h)


def artwork_signature(page, art):
    """Use structural paths rather than unstable IDs to compare copied trees."""
    seen, rows = {}, []
    for shape, sid, kind, parent, relation in walk(art):
        if sid in seen or (parent is not None and parent not in seen):
            raise Fault("VERIFY", "Ambiguous copied artwork tree.")
        clip = shape.PowerClip
        rows.append((kind, shape.Name, seen.get(parent), relation,
                     None if clip is None else bool(clip.ContentsLocked),
                     bounds(page, shape)))
        seen[sid] = len(rows) - 1
    return tuple(rows)


def verify_artwork(before, after, size, rotation, trim):
    """Verify every copied frame and its children; never trust an aggregate box alone."""
    if len(before) != len(after):
        raise Fault("VERIFY", "Copied artwork object count changed.")
    for src, dst in zip(before, after):
        if src[:-1] != dst[:-1]:
            raise Fault("VERIFY", "Copied artwork hierarchy, name, type, or lock state changed.")
        x, y, w, h = rotated_box(*src[-1], *size, rotation)
        check_size(dst[-1], (trim[0] + x, trim[1] + y, w, h))


def page_art(app, page, *, allow_powerclips=False):
    """Get visible printable artwork and validate every nested object."""
    if page.Background and page.PrintExportBackground:
        raise Fault("IMPOSE_CONTENT", f"Page {page.Index} has a printable background. Use ordinary page artwork.")
    art = app.CreateShapeRange()
    top_level = []
    total = 0
    for layer in items(page.Layers, limit=32):
        if layer.Master or layer.IsSpecialLayer or not layer.Visible or not layer.Printable:
            continue
        for s, sid, kind, parent, _ in walk(layer.Shapes):
            problem = None
            if kind not in {1, 2, 3, 4, 5, 6, 7} and not (kind == 0 and inert_marker(s)):
                problem = f"unsupported type {kind}"
            elif s.PowerClip is not None and not allow_powerclips:
                problem = "PowerClip"
            elif s.PowerClip is not None and (kind not in {1, 2, 3} or not s.PowerClip.ContentsLocked):
                problem = "unsupported or unlocked PowerClip"
            elif s.Locked:
                problem = "locked artwork"
            elif s.Effects.Count:
                problem = "attached effects"
            elif kind == 5 and s.Bitmap.ExternallyLinked:
                problem = "external bitmap"
            elif kind == 6 and s.Text.Frames.Count > 1:
                problem = "linked text frames"
            if problem:
                raise Fault("IMPOSE_CONTENT", f"Page {page.Index}, shape {sid}: {problem}. Inspect the working copy before imposition.")
            if parent is None:
                top_level.append(s)
            total += 1
            if total > PAGE_SHAPES:
                raise Fault("LIMIT", "Source page exceeds the shape budget.")
    # Corel enumerates layers and layer.Shapes front-to-back, while CopyToLayer
    # pastes ShapeRange members in index order (each later item on top of the
    # previous one). Add top-level artwork back-to-front to preserve stacking.
    for s in reversed(top_level):
        art.Add(s)
    return art, total


def impose(service, record, a):
    """Build the sheet in a temporary clone. The source handle and revision remain valid."""
    if len(service.documents) >= 12:
        raise Fault("LIMIT", "Test document limit reached for this session.")
    draw, source = service.draw, record.doc
    sizes = {p.Index: (p.SizeWidth, p.SizeHeight) for p in items(source.Pages)}
    plan = grid_plan(a, sizes)
    directory = service.store.directory()
    with TemporaryDirectory(dir=directory) as tmp:
        path = Path(tmp) / "source.cdr"
        draw.save_clone(source, path)
        copy = service.staged_document(path)
        try:
            source_profiles = profiles(source)
            verify_profiles(copy, source_profiles)
            placements = build_grid(draw.app, copy, sizes, plan, a)
            verify_profiles(copy, source_profiles)
            draw.guard(source, record.state, active=False)
            result = service.register(copy, directory)
        except Exception:
            copy.Dirty = False
            copy.Close()
            source.Activate()
            raise
    return {**result, "sheets": len(plan), "placements": placements,
            "source_doc_id": a.doc_id, "source_revision": a.revision}


def build_grid(app, doc, sizes, plan, a):
    if any(layer.Visible and layer.Printable and layer.Shapes.Count for layer in items(doc.MasterPage.Layers)):
        raise Fault("IMPOSE_CONTENT", "Visible printable master-layer artwork is outside the grid copy scope.")
    if doc.FacingPages:
        raise Fault("IMPOSE_CONTENT", "Use single pages for grid imposition.")
    doc.Unit = MM
    source_count = len(sizes)
    if any(page.Layers.Count > 32 for page in items(doc.Pages)):
        raise Fault("LIMIT", "Source exceeds the layer budget.")
    bleed = getattr(a, "bleed_mm", 0)
    allow_powerclips = getattr(a, "allow_powerclips", False)
    extensions = bool(bleed or allow_powerclips)
    ranges = {}
    for page_number in {slot.page for sheet in plan for _, slot, _ in sheet}:
        page = doc.Pages.Item(page_number)
        page.Activate()
        art, total = page_art(app, page, allow_powerclips=allow_powerclips)
        box = bounds(page, art) if art.Count else None
        print_box = printed_bounds(page, art) if box is not None and extensions else box
        signature = artwork_signature(page, art) if box is not None and allow_powerclips else ()
        if print_box is not None:
            x, y, w, h = print_box
            pw, ph = sizes[page_number]
            if not artwork_within_allowance(print_box, (pw, ph), bleed):
                raise Fault("BOUNDS", f"Page {page_number} has artwork outside its trim area"
                            f"{' and allowed bleed' if bleed else ''}. "
                            f"Artwork (x, y, width, height) in mm: ({x:.3f}, {y:.3f}, {w:.3f}, {h:.3f}). "
                            f"Page size: {pw:.3f} x {ph:.3f} mm.")
        ranges[page_number] = art, total, box, print_box, signature
    for slots in plan:
        if sum(ranges[slot.page][1] for _, slot, _ in slots) > PAGE_SHAPES:
            raise Fault("LIMIT", "Imposed sheet exceeds the shape budget.")
    results = []
    for sheet_no, slots in enumerate(plan, 1):
        output = doc.AddPages(1)
        output.Activate()
        output.SetSize(a.width_mm, a.height_mm)
        output.Name = f"Sheet {sheet_no}"
        output.Background = 0  # cdrPageBackgroundNone
        check_size((output.SizeWidth, output.SizeHeight), (a.width_mm, a.height_mm))
        for index, slot, cell in slots:
            source, _, box, print_box, signature = ranges[slot.page]
            if box:
                pasted = source.CopyToLayer(output.ActiveLayer)
                if pasted.Count != source.Count:
                    raise Fault("VERIFY", "Corel did not copy the full page artwork.")
                if pasted.Count > 1:
                    z_orders = [s.ZOrder for s in items(pasted)]
                    if any(back <= front for back, front in zip(z_orders, z_orders[1:])):
                        raise Fault("VERIFY", "Corel changed the top-level artwork stacking order.")
                if slot.rotation_deg:
                    pasted.RotateEx(slot.rotation_deg, pasted.CenterX, pasted.CenterY)
                x, y, w, h = rotated_box(*box, *sizes[slot.page], slot.rotation_deg)
                target = cell[0] + x, cell[1] + y, w, h
                bx, by, _, _ = bounds(output, pasted)
                pasted.Move(target[0] - bx, by - target[1])
                check_size(bounds(output, pasted), target)
                if extensions:
                    x, y, w, h = rotated_box(*print_box, *sizes[slot.page], slot.rotation_deg)
                    check_size(printed_bounds(output, pasted), (cell[0] + x, cell[1] + y, w, h))
                if signature:
                    verify_artwork(signature, artwork_signature(output, pasted), sizes[slot.page],
                                   slot.rotation_deg, cell)
            placed = {"sheet": sheet_no, "slot": index, "source_page": slot.page,
                      "rotation_deg": slot.rotation_deg, "trim_mm": cell}
            if bleed:
                x, y, w, h = cell
                placed.update(bleed_mm=bleed, bleed_envelope_mm=(x-bleed, y-bleed, w+2*bleed, h+2*bleed))
            if allow_powerclips:
                placed["powerclip_count"] = sum(row[4] is not None for row in signature)
            results.append(placed)
    # Remove source pages from the staging document only.
    for index in range(source_count, 0, -1):
        doc.Pages.Item(index).Delete()
    doc.Pages.Item(1).Activate()
    return results


def alphabetical(name):
    value = normalize("NFC", name.strip()).casefold()
    return tuple(("е", 1) if ch == "ё" else (ch, 0) for ch in value)


def group_positions(sizes, columns, x, y, gap_x, gap_y):
    widths = [0] * min(columns, len(sizes))
    heights = [0] * ((len(sizes) + columns - 1) // columns)
    for index, (width, height) in enumerate(sizes):
        row, col = divmod(index, columns)
        widths[col] = max(widths[col], width)
        heights[row] = max(heights[row], height)
    xs = list(accumulate((width + gap_x for width in widths), initial=x))
    ys = list(accumulate((height + gap_y for height in heights), initial=y))
    return [(xs[i % columns], ys[i // columns]) for i in range(len(sizes))]


def sort_named_groups(c, a):
    """Sort named top-level groups on one layer into a row-major grid by name. Preserve each group's geometry."""
    doc = c.doc
    page = doc.ActivePage
    layer = target_layer(doc, a.layer_name)
    groups = []
    skipped = 0
    unnamed = 0
    for shape in items(layer.Shapes):
        name = shape.Name if shape.Type == 7 else ""
        if not name or not name.strip():
            if shape.Type == 7:
                unnamed += 1
            skipped += 1
            continue
        if shape.Locked:
            raise Fault("CONTEXT", "Unlock named groups before sorting.")
        groups.append((name, shape, bounds(page, shape)))
    if not groups:
        raise Fault("NOT_FOUND", f"No named top-level groups on this layer. Unnamed groups: {unnamed}. Use name_shape first.")
    groups.sort(key=lambda item: alphabetical(item[0]), reverse=a.order == "descending")
    positions = group_positions([box[2:] for _, _, box in groups], a.columns, a.x_mm, a.y_mm, a.gap_x_mm, a.gap_y_mm)
    for (_, _, (_, _, w, h)), (x, y) in zip(groups, positions):
        if x + w > page.SizeWidth + 0.0001 or y + h > page.SizeHeight + 0.0001:
            raise Fault("BOUNDS", "Sorted groups do not fit the active page. Adjust columns, origin or gaps.")
    prior = c.app.Optimization
    ordered = []
    try:
        c.app.Optimization = True
        doc.BeginCommandGroup("CorelX sort named groups")
        try:
            for (name, shape, (bx, by, w, h)), (x, y) in zip(groups, positions):
                shape.Move(x - bx, by - y)
                check_size(bounds(page, shape), (x, y, w, h))
                if a.return_order:
                    ordered.append({"name": name, "shape_id": shape.StaticID, "before_mm": (bx, by, w, h),
                                    "bounds_mm": (x, y, w, h)})
        finally:
            doc.EndCommandGroup()
    finally:
        c.app.Optimization = prior
        c.app.Refresh()
    result = {"sorted_count": len(groups), "skipped_count": skipped, "layer_name": layer.Name}
    if a.return_order:
        result["groups"] = ordered
    return result
