"""Guarded editing operations on owned CDR copies; v26 COM only."""
from contextlib import contextmanager
from math import isfinite, isclose
from .model import (Fault, PAGE_SHAPES, ExtractClip, RepositionClip, FitFrame, LinkFrames, ResizePage,
                    MovePage, LayerState, ReorderLayer, Shift, LayerTitle)
from .draw import bounds, check_size, items, same
from .layout import row, shape
from .tree import walk


MODELS = {
    "extract_powerclip_copy": ExtractClip, "reposition_powerclip_content": RepositionClip,
    "fit_text_to_frame": FitFrame, "link_text_frames": LinkFrames,
    "resize_page": ResizePage, "move_page": MovePage, "set_layer_state": LayerState,
    "reorder_layer": ReorderLayer,
}


def shifted_boxes(boxes, dx, dy):
    return [(x+dx, y+dy, w, h) for x, y, w, h in boxes]


def check_trim(boxes, width, height):
    for x, y, w, h in boxes:
        if min(x, y) < -.02 or x+w > width+.02 or y+h > height+.02:
            raise Fault("BOUNDS", "Artwork would extend beyond the page trim.")


def check_fit_size(size, original, minimum):
    if not isfinite(size) or not minimum <= size <= original+.001:
        raise Fault("FRAME_SIZE", "Fitted text would be below the minimum or larger than the original.")
    return size


def moved_order(order, source, destination):
    changed = list(order)
    changed.insert(destination, changed.pop(source))
    return changed


def layer_changes(a, *, active):
    settings = {key: value for key, value in (("Visible", a.visible), ("Printable", a.printable),
                                              ("Editable", a.editable)) if value is not None}
    if active and any(settings.get(key) is False for key in ("Visible", "Editable")):
        raise Fault("CONTEXT", "Activate another visible editable layer before hiding or locking this layer.")
    return settings


@contextmanager
def command_group(doc, label):
    doc.BeginCommandGroup("CorelX " + label)
    try:
        yield
    except Exception as exc:
        # The operation may have changed flags, text or artwork after its
        # preconditions passed. A geometry-only guard cannot establish rollback.
        try:
            doc.EndCommandGroup()
        except Exception:
            pass
        reason = str(exc) if isinstance(exc, Fault) else type(exc).__name__
        hr = getattr(exc, "hresult", None)
        if hr is not None:
            reason += f" (0x{hr & 0xffffffff:08X})"
        raise Fault("MUTATION_UNCERTAIN", f"{label} failed after mutation began: {reason}. Inspect the owned copy before retrying.") from None
    else:
        try:
            doc.EndCommandGroup()
        except Exception:
            raise Fault("MUTATION_UNCERTAIN", f"{label} could not close its undo group. Inspect the owned copy.") from None


@contextmanager
def measurement_copy(c):
    """Probe a native clone before changing the owned document; close only that clone."""
    original = c.doc
    state = c.draw.snapshot(original)
    clone = original.Clone()
    if same(clone, original) or clone.FullFileName:
        raise Fault("CONTEXT", "Expected an independent unsaved measurement document.")
    try:
        clone.Unit = original.Unit
        clone.Pages.Item(original.ActivePage.Index).Activate()
        yield clone
    finally:
        clone.Dirty = False
        clone.Close()
        original.Activate()
        c.draw.guard(original, state)


def check_clip_members(nested):
    if any(s.Locked or (kind == 6 and s.Text.Frames.Count > 1) for s, _, kind, *_ in nested):
        raise Fault("CONTEXT", "Locked or linked text inside the container is outside the supported scope.")
    if any(s.PowerClip is not None or s.Effects.Count for s, *_ in nested):
        raise Fault("POWERCLIP", "Nested PowerClips and attached effects are outside the supported edit scope.")


def clip_container(doc, sid, *, move=False):
    container = shape(doc, sid, {1, 2, 3})
    clip = container.PowerClip
    if clip is None or not clip.Shapes.Count:
        raise Fault("POWERCLIP", "Select a nonempty PowerClip container.")
    if container.Effects.Count:
        raise Fault("POWERCLIP", "Attached effects on the container are outside the supported scope.")
    if move and clip.ContentsLocked:
        raise Fault("CONTEXT", "Unlock the PowerClip contents before moving them.")
    members = items(clip.Shapes)
    nested = list(walk(clip.Shapes))
    check_clip_members(nested)
    return container, clip, members, nested


def clip_signature(page, clip):
    return [(s.StaticID, kind, parent, relation, s.Name, bounds(page, s))
            for s, _, kind, parent, relation in walk(clip.Shapes)]


def check_clip_signature(actual, before, dx=0, dy=0, preserve_ids=True):
    if len(actual) != len(before):
        raise Fault("VERIFY", "The PowerClip object count changed.")
    mapping = {old[0]: new[0] for old, new in zip(before, actual)}
    for observed, expected in zip(actual, before):
        if (preserve_ids and observed[0] != expected[0] or observed[1] != expected[1] or
                observed[2] != mapping.get(expected[2]) or observed[3:5] != expected[3:5]):
            raise Fault("VERIFY", "The PowerClip identity or nesting changed.")
        check_size(observed[5], shifted_boxes([expected[5]], dx, dy)[0])


def member_tree(page, s):
    root = [(s.StaticID, s.Type, None, "page", s.Name, bounds(page, s))]
    if s.Type == 7:
        root.extend((m.StaticID, kind, parent, relation, m.Name, bounds(page, m))
                    for m, _, kind, parent, relation in walk(s.Shapes, s.StaticID, "group"))
    return root


def extract_powerclip_copy(c, a):
    """Extract independent copies of a PowerClip's contents to its layer; leave the original container intact. Offset in page mm (positive down)."""
    doc, page = c.doc, c.doc.ActivePage
    original, clip, members, nested = clip_container(doc, a.shape_id)
    if sum(1 for _ in walk(page.Shapes)) + len(nested) + 1 > PAGE_SHAPES:
        raise Fault("LIMIT", "Extracted copies exceed the page shape budget.")
    frame_box = bounds(page, original)
    signature = clip_signature(page, clip)
    boxes = [bounds(page, member) for member in members]
    wanted = shifted_boxes(boxes, a.offset_x_mm, a.offset_y_mm)
    check_trim(wanted, page.SizeWidth, page.SizeHeight)
    source_trees = [member_tree(page, member) for member in members]
    before_ids = {sid for _, sid, *_ in walk(page.Shapes)}
    with command_group(doc, "extract PowerClip copy"):
        clone = original.Duplicate(0, 0)
        if same(clone, original) or clone.PowerClip is None or clone.PowerClip.Shapes.Count != len(members):
            raise Fault("VERIFY", "Corel did not duplicate the container and contents.")
        extracted = clone.PowerClip.ExtractShapes()
        if extracted is None or extracted.Count != len(members):
            raise Fault("VERIFY", "Corel did not extract all duplicated top-level members.")
        clone.Delete()
        if a.offset_x_mm or a.offset_y_mm:
            extracted.Move(a.offset_x_mm, -a.offset_y_mm)
        result = items(extracted)
        if len(result) != len(members) or any(s.StaticID in before_ids for s in result):
            raise Fault("VERIFY", "Expected only new independent object IDs.")
        # ShapeRange may list members in reverse stacking order. Compare geometry
        # and type as a multiset; report actual output IDs, not inferred pairing.
        def order(box, kind):
            return (kind, *(round(v, 3) for v in box))
        observed = sorted(((order(bounds(page, s), s.Type), s) for s in result), key=lambda pair: pair[0])
        expected = sorted(((order(box, m.Type), tree) for box, m, tree in zip(wanted, members, source_trees)),
                          key=lambda pair: pair[0])
        new_ids = set()
        for (observed_box, obj), (expected_box, tree) in zip(observed, expected):
            if observed_box[0] != expected_box[0]:
                raise Fault("VERIFY", "Corel changed the extracted object type.")
            check_size(observed_box[1:], expected_box[1:])
            actual_tree = member_tree(page, obj)
            check_clip_signature(actual_tree, tree, a.offset_x_mm, a.offset_y_mm, preserve_ids=False)
            ids = {v[0] for v in actual_tree}
            if ids & (before_ids | new_ids):
                raise Fault("VERIFY", "A copied member reused an existing object ID.")
            new_ids.update(ids)
        origins = {s.StaticID for s in items(page.Shapes)}
        if not {s.StaticID for s in result} <= origins:
            raise Fault("VERIFY", "Extracted objects are not top-level page artwork.")
        check_size(bounds(page, original), frame_box)
        check_clip_signature(clip_signature(page, original.PowerClip), signature)
    return {"container_id": a.shape_id, "source_members": len(members),
            "objects": [row(page, s) for s in result], "source_preserved": True}


def reposition_powerclip_content(c, a):
    """Translate direct PowerClip members by page millimetres without moving or resizing the container; positive Y is down."""
    doc, page = c.doc, c.doc.ActivePage
    container, clip, members, _ = clip_container(doc, a.shape_id, move=True)
    source_frame = bounds(page, container)
    signature = clip_signature(page, clip)
    boxes = [bounds(page, s) for s in members]
    ids = [s.StaticID for s in members]
    expected = shifted_boxes(boxes, a.offset_x_mm, a.offset_y_mm)
    with command_group(doc, "move PowerClip content"):
        for member in members:
            member.Move(a.offset_x_mm, -a.offset_y_mm)
        check_size(bounds(page, container), source_frame)
        actual = items(container.PowerClip.Shapes)
        if [s.StaticID for s in actual] != ids:
            raise Fault("VERIFY", "Corel changed the PowerClip members or stacking order.")
        for member, box in zip(actual, expected):
            check_size(bounds(page, member), box)
        check_clip_signature(clip_signature(page, container.PowerClip), signature, a.offset_x_mm, a.offset_y_mm)
    return {"container_id": a.shape_id, "bounds_mm": source_frame, "members": [row(page, s) for s in actual]}


def simple_paragraph(doc, sid):
    s = shape(doc, sid, {6})
    if (s.Text.IsArtisticText or s.PowerClip is not None or s.Effects.Count or
            s.Text.Frame.IsInsideContainer or s.Text.Frame.IsFittedToPath):
        raise Fault("FRAME", "Select a plain editable paragraph frame.")
    return s


def fit_text_to_frame(c, a):
    """Fit overflowing unlinked paragraph text using Corel's native sizing; never enlarge text or reduce it below the supplied minimum point size."""
    doc, page = c.doc, c.doc.ActivePage
    s = simple_paragraph(doc, a.shape_id)
    text = s.Text
    if text.Frames.Count != 1:
        raise Fault("FRAME", "Fit only one unlinked paragraph frame.")
    content, font, original = text.Story.Text, text.Story.Font, text.Story.Size
    if not content or not font or not original or original <= 0:
        raise Fault("FRAME", "Expected nonempty text with one font and point size.")
    box = bounds(page, s)
    check_fit_size(original, original, a.min_size_pt)
    if not text.Overflow:
        return {**row(page, s), "size_pt": original, "previous_size_pt": original, "overflow": False, "changed": False}
    index = next(i for i, member in enumerate(items(page.Shapes), 1) if member.StaticID == a.shape_id)
    with measurement_copy(c) as clone:
        cp = clone.Pages.Item(page.Index)
        probe = cp.Shapes.Item(index)
        if probe.Type != 6 or probe.Text.Story.Text != content:
            raise Fault("CONTEXT", "Could not identify the text in the measuring copy.")
        probe.Text.FitTextToFrame()
        fitted = check_fit_size(probe.Text.Story.Size, original, a.min_size_pt)
        if probe.Text.Overflow or probe.Text.Story.Text != content or probe.Text.Story.Font != font:
            raise Fault("FRAME", "Native fitting could not preserve the full story.")
        check_size(bounds(cp, probe), box)
    with command_group(doc, "fit paragraph text"):
        text.FitTextToFrame()
        size = check_fit_size(text.Story.Size, original, a.min_size_pt)
        if text.Overflow or text.Story.Text != content or text.Story.Font != font or not isclose(size, fitted, abs_tol=.02):
            raise Fault("VERIFY", "Text fitting differs from the verified measuring copy.")
        check_size(bounds(page, s), box)
    return {**row(page, s), "size_pt": size, "previous_size_pt": original, "overflow": False, "changed": True}


def next_id(frame):
    return None if frame.IsLast else frame.Next.FrameShape.StaticID


def previous_id(frame):
    return None if frame.IsFirst else frame.Previous.FrameShape.StaticID


def story_key(text):
    return text.rstrip("\r")


def missing_split_character(original, left, right):
    if left + right == original:
        return ""
    if (len(left) + len(right) + 1 == len(original) and
            original.startswith(left) and original.endswith(right)):
        return original[len(left)]
    raise Fault("FRAME", "Native unlink did not preserve the complete story.")


def character_style(ch):
    from .editing import color_values
    keys = ("Font", "Size", "Bold", "Italic", "Underline", "Strikethru", "Overscore",
            "Position", "Case", "CharAngle", "HorizShift", "VertShift", "LanguageID",
            "CharSet", "CharSpacing", "RangeKerning", "Effect")
    if ch.Fill.Type != 1 or ch.Outline.Type or ch.CharBackFill.Type or ch.Fill.UniformColor.Type not in (2, 5):
        raise Fault("FRAME", "The split character has unsupported color or outline formatting.")
    return (*[getattr(ch, key) for key in keys], color_values(ch.Fill.UniformColor))


def native_unlink(left, right, original):
    # v26.2 UnLink on the destination detaches the pair but omits exactly
    # one final character of the source frame (often a space). Capture
    # the candidate character and its formatting before calling native COM.
    visible = left.Text.Frame.Range
    prefix = visible.Text if visible is not None else ""
    candidate = None
    if prefix and original.startswith(prefix):
        ch = left.Text.Story.Characters.Item(len(prefix))
        if ch.Text == prefix[-1]:
            candidate = (ch.Text, character_style(ch))
    right.Text.Frame.UnLink()
    if left.Text.Frames.Count != 1 or right.Text.Frames.Count != 1:
        raise Fault("FRAME", "Corel did not detach both frames.")
    ltext, rtext = left.Text.Story.Text, right.Text.Story.Text
    missing = missing_split_character(original, ltext, rtext)
    if missing:
        if candidate is None or missing != candidate[0] or len(ltext)+1 != len(prefix):
            raise Fault("FRAME", "Cannot safely identify the omitted split character.")
        restored = left.Text.Story.InsertAfter(missing)
        if restored.Text != missing or character_style(restored) != candidate[1]:
            raise Fault("FRAME", "Native insertion changed the split character's formatting.")
    if left.Text.Story.Text + right.Text.Story.Text != original:
        raise Fault("VERIFY", "The detached stories do not equal the original story.")
    return bool(missing)


def link_text_frames(c, a):
    """Link a last frame to an empty standalone frame, or unlink an adjacent pair; preserve the shared story and both frame geometries."""
    doc, page = c.doc, c.doc.ActivePage
    s, t = simple_paragraph(doc, a.shape_id), simple_paragraph(doc, a.target_id)
    if not same(s.Layer, t.Layer):
        raise Fault("FRAME", "Both frames must be on the same local layer.")
    sf, tf = s.Text.Frame, t.Text.Frame
    boxes = bounds(page, s), bounds(page, t)
    original = s.Text.Story.Text
    if a.mode == "link":
        if not sf.IsLast or t.Text.Frames.Count != 1 or story_key(t.Text.Story.Text):
            raise Fault("FRAME", "Link the last source frame to an empty standalone target frame.")
        if s.Text.Frames.Count >= 12:
            raise Fault("LIMIT", "Linked text exceeds the frame budget.")
        for f in items(s.Text.Frames):
            member = simple_paragraph(doc, f.FrameShape.StaticID)
            if not same(member.Layer, s.Layer):
                raise Fault("FRAME", "All linked frames must remain on one page and layer.")
        with command_group(doc, "link text frames"):
            sf.LinkTo(t)
            if next_id(s.Text.Frame) != a.target_id or previous_id(t.Text.Frame) != a.shape_id:
                raise Fault("VERIFY", "Corel did not establish the requested frame link.")
            if s.Text.Story.Text != original or t.Text.Story.Text != original:
                raise Fault("VERIFY", "The shared story did not survive reflow.")
            check_size(bounds(page, s), boxes[0])
            check_size(bounds(page, t), boxes[1])
    else:
        if (s.Text.Frames.Count != 2 or not sf.IsFirst or not tf.IsLast or
                next_id(sf) != a.target_id or previous_id(tf) != a.shape_id):
            raise Fault("FRAME", "Unlink is limited to one adjacent two-frame story.")
        # Native v26.2 may omit one split character. A measuring clone
        # must prove that the exact original content and basic character
        # formatting can be recovered before touching the owned copy.
        positions = [next(i for i, member in enumerate(items(page.Shapes), 1) if member.StaticID == sid)
                     for sid in (a.shape_id, a.target_id)]
        with measurement_copy(c) as clone:
            cp = clone.Pages.Item(page.Index)
            left, right = [cp.Shapes.Item(i) for i in positions]
            if left.Type != 6 or right.Type != 6 or left.Text.Story.Text != original:
                raise Fault("CONTEXT", "Could not identify linked frames in the measuring copy.")
            repaired = native_unlink(left, right, original)
            check_size(bounds(cp, left), boxes[0])
            check_size(bounds(cp, right), boxes[1])
            expected = left.Text.Story.Text, right.Text.Story.Text
        with command_group(doc, "unlink text frames"):
            actual_repair = native_unlink(s, t, original)
            if actual_repair != repaired or (s.Text.Story.Text, t.Text.Story.Text) != expected:
                raise Fault("VERIFY", "Unlink differs from the verified measuring copy.")
            check_size(bounds(page, s), boxes[0])
            check_size(bounds(page, t), boxes[1])
    return {"mode": a.mode, "source_id": a.shape_id, "target_id": a.target_id,
            "source_next_id": next_id(s.Text.Frame), "target_previous_id": previous_id(t.Text.Frame),
            "source_text": s.Text.Story.Text, "target_text": t.Text.Story.Text,
            "source_overflow": bool(s.Text.Overflow), "target_overflow": bool(t.Text.Overflow)}


def page_by_number(doc, n):
    if n > doc.Pages.Count:
        raise Fault("NOT_FOUND", "Page does not exist.")
    return doc.Pages.Item(n)


def artwork_bounds(page):
    # Use Corel's printable aggregate (includes outlines), plus individually
    # enumerated printable objects. Never ignore a shape due to FindShapes bugs.
    boxes = [bounds(page, s) for layer in items(page.Layers, limit=32)
             if layer.Visible and layer.Printable and not layer.IsSpecialLayer
             for s in items(layer.Shapes)]
    if boxes:
        rect = page.GetObjectsBoundingBox(False, False)
        if rect is not None and not rect.IsEmpty:
            boxes.append((rect.Left-page.LeftX, page.TopY-rect.Top, rect.Width, rect.Height))
    return boxes


def page_objects(page):
    return [(sid, kind, parent, rel, s.Name, s.Layer.Name, bounds(page, s))
            for s, sid, kind, parent, rel in walk(page.Shapes)]


def verify_page_objects(actual, expected, *, positions=False, preserve_ids=False):
    if len(actual) != len(expected):
        raise Fault("VERIFY", "Page operation changed the object count.")
    mapping = {old[0]: got[0] for old, got in zip(expected, actual)}
    for got, old in zip(actual, expected):
        if (preserve_ids and got[0] != old[0] or got[1] != old[1] or
                got[2] != mapping.get(old[2]) or got[3:6] != old[3:6]):
            raise Fault("VERIFY", "Page operation changed object identities or nesting.")
        check_size(got[6] if positions else got[6][2:], old[6] if positions else old[6][2:])


def resize_page(c, a):
    """Resize a numbered page using native page sizing; reject printable artwork outside its resulting trim, preserve all object sizes."""
    doc = c.doc
    p = page_by_number(doc, a.page)
    if doc.FacingPages:
        raise Fault("GEOMETRY", "Resize only ordinary single pages.")
    before = p.SizeWidth, p.SizeHeight
    objects = page_objects(p)
    with measurement_copy(c) as clone:
        probe = clone.Pages.Item(a.page)
        probe.SetSize(a.width_mm, a.height_mm)
        check_size((probe.SizeWidth, probe.SizeHeight), (a.width_mm, a.height_mm))
        check_trim(artwork_bounds(probe), a.width_mm, a.height_mm)
        measured = page_objects(probe)
        verify_page_objects(measured, objects)
    with command_group(doc, "resize page"):
        p.SetSize(a.width_mm, a.height_mm)
        check_size((p.SizeWidth, p.SizeHeight), (a.width_mm, a.height_mm))
        check_trim(artwork_bounds(p), a.width_mm, a.height_mm)
        observed = page_objects(p)
        verify_page_objects(observed, objects, preserve_ids=True)
        verify_page_objects(observed, measured, positions=True)
    return {"page": p.Index, "name": p.Name, "size_mm": [p.SizeWidth, p.SizeHeight],
            "previous_size_mm": before, "objects": len(objects)}


def page_name_preserved(before_name, old_index, after_name, new_index):
    if after_name == before_name:
        return True
    old_suffix = f" {old_index}"
    if old_index != new_index and before_name.endswith(old_suffix):
        return after_name == before_name[:-len(old_suffix)] + f" {new_index}"
    return False


def move_page(c, a):
    """Move a numbered page to a final one-based page index, preserving names and artwork."""
    doc = c.doc
    if doc.FacingPages:
        raise Fault("GEOMETRY", "Reorder only ordinary single pages.")
    source = page_by_number(doc, a.page)
    page_by_number(doc, a.target_page)
    original = items(doc.Pages)
    expected = moved_order(original, a.page-1, a.target_page-1)
    active = doc.ActivePage
    before_meta = [(p.Name, p.Index) for p in expected]
    names = [name for name, _ in before_meta]
    signatures = [page_objects(p) for p in expected]
    sizes = [(p.SizeWidth, p.SizeHeight) for p in expected]
    if a.page != a.target_page:
        with command_group(doc, "move page"):
            source.MoveTo(a.target_page)
            active.Activate()
            actual = items(doc.Pages)
            # v26 hands out fresh IVGPage wrappers after MoveTo; COM pointer
            # equality is false even for the same native page. The previously
            # retained page handles report their updated indices; combine that
            # evidence with names, exact shape IDs/tree and page-relative boxes.
            if len(actual) != len(expected) or [p.Index for p in expected] != list(range(1, len(expected)+1)):
                raise Fault("VERIFY", "Corel returned a different page order.")
            actual_names = [p.Name for p in actual]
            if not all(page_name_preserved(old_name, old_index, new_name, new_index)
                       for (old_name, old_index), new_name, new_index
                       in zip(before_meta, actual_names, range(1, len(actual)+1))):
                raise Fault("VERIFY", "Page names changed during reorder.")
            for p, signature, size in zip(actual, signatures, sizes):
                verify_page_objects(page_objects(p), signature, positions=True, preserve_ids=True)
                check_size((p.SizeWidth, p.SizeHeight), size)
            names = actual_names
    return {"page": source.Index, "name": source.Name, "order": names, "active_page": doc.ActivePage.Index}


def local_layers(page):
    if page.Layers.Count > 32:
        raise Fault("LIMIT", "Page exceeds the local layer budget.")
    return [layer for layer in items(page.Layers, limit=32) if not layer.Master and not layer.IsSpecialLayer]


def named_layer(page, name):
    choices = [layer for layer in local_layers(page) if layer.Name == name]
    if len(choices) != 1:
        raise Fault("LAYER", "Specify one uniquely named local non-special layer on the active page.")
    return choices[0]


def flags(layer):
    return {key: bool(getattr(layer, key)) for key in ("Visible", "Printable", "Editable")}


def set_layer_state(c, a):
    """Set explicit visibility, printability and/or editability on one local layer; other flags stay unchanged."""
    doc, page = c.doc, c.doc.ActivePage
    layer = named_layer(page, a.layer_name)
    settings = layer_changes(a, active=same(layer, doc.ActiveLayer))
    expected = {**flags(layer), **settings}
    with command_group(doc, "set layer state"):
        for key, value in settings.items():
            setattr(layer, key, value)
        observed = flags(layer)
        if observed != expected:
            raise Fault("VERIFY", "Corel changed an unrequested layer flag.")
    return {"layer_name": layer.Name, **{key.lower(): value for key, value in observed.items()}}


def reorder_layer(c, a):
    """Move a local layer directly above or below a distinct reference layer, preserving flags and contents."""
    doc, page = c.doc, c.doc.ActivePage
    layer = named_layer(page, a.layer_name)
    reference = named_layer(page, a.reference_layer)
    original = local_layers(page)
    names = [l.Name for l in original]
    if len(set(names)) != len(names):
        raise Fault("LAYER", "Layer names are not unique.")
    expected = [n for n in names if n != a.layer_name]
    insertion = expected.index(a.reference_layer) + (a.position == "below")
    expected.insert(insertion, a.layer_name)
    before = {l.Name: (flags(l), [s.StaticID for s in items(l.Shapes)]) for l in original}
    if expected != names:
        with command_group(doc, "reorder layer"):
            (layer.MoveAbove if a.position == "above" else layer.MoveBelow)(reference)
            actual = local_layers(page)
            if [l.Name for l in actual] != expected:
                raise Fault("VERIFY", "Corel returned a different local layer order.")
            after = {l.Name: (flags(l), [s.StaticID for s in items(l.Shapes)]) for l in actual}
            if after != before:
                raise Fault("VERIFY", "Corel changed layer flags or artwork.")
    return {"layer_name": layer.Name, "reference_layer": reference.Name, "position": a.position, "order": expected}


HANDLERS = {fn.__name__: fn for fn in (extract_powerclip_copy, reposition_powerclip_content, fit_text_to_frame,
    link_text_frames, resize_page, move_page, set_layer_state, reorder_layer)}
