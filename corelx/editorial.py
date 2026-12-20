"""Editable typography, linked copy and fountain stops for owned layouts."""
from .draw import bounds, check_size, items, same
from .editing import frame_text, gradient_points, inside, native_color, place
from .layout import row, shape
from .model import Fault
from .tree import walk


def extend_text_frame(c, a):
    """Continue the last paragraph frame into a new linked frame at x/y mm on the same page and layer. Both frames share one story."""
    page = c.doc.ActivePage
    source = shape(c.doc, a.shape_id, {6})
    if source.Text.IsArtisticText:
        raise Fault("SHAPE_TYPE", "Select a paragraph frame.")
    if not source.Text.Frame.IsLast:
        raise Fault("FRAME", "Continue from the last frame in the story.")
    if source.Text.Frames.Count >= 12 or sum(1 for _ in walk(page.Shapes)) >= 100:
        raise Fault("LIMIT", "Test page or linked story is at its limit.")
    for frame in items(source.Text.Frames):
        member = shape(c.doc, frame.FrameShape.StaticID, {6})
        if not same(member.Layer, source.Layer) or frame.IsInsideContainer or frame.IsFittedToPath:
            raise Fault("FRAME", "Expected plain editable frames on the same layer and page.")
    inside(page, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    story = source.Text.Story.Text
    x, y = page.LeftX + a.x_mm, page.TopY - a.y_mm
    new = source.Layer.CreateParagraphText(x, y, x + a.width_mm, y - a.height_mm, "")
    source.Text.Frame.LinkTo(new)
    f = new.Text.Frame
    if (source.Text.Frame.Next.FrameShape.StaticID != new.StaticID or
            f.Previous.FrameShape.StaticID != source.StaticID or new.Text.Story.Text != story):
        raise Fault("VERIFY", "The frame link or shared story did not survive reflow.")
    check_size(bounds(page, new), [a.x_mm, a.y_mm, a.width_mm, a.height_mm])
    return {**row(page, new), "previous_id": source.StaticID, "frame_index": f.Index,
            "frame_text": frame_text(f), "overflow": bool(new.Text.Overflow)}


def set_text_tracking(c, a):
    """Set native character spacing across one single-line artistic text object, retaining its top-left position and font size."""
    page = c.doc.ActivePage
    s = shape(c.doc, a.shape_id, {6})
    if (not s.Text.IsArtisticText or s.Effects.Count or s.PowerClip is not None
            or len(s.Text.Story.Text.splitlines()) != 1):
        raise Fault("SHAPE_TYPE", "Expected isolated single-line artistic text.")
    x, y, width, _ = bounds(page, s)
    state = c.draw.snapshot(c.doc)
    index = next(i for i, member in enumerate(items(page.Shapes), 1) if member.StaticID == s.StaticID)
    clone = c.doc.Clone()
    if same(clone, c.doc):
        raise Fault("CONTEXT", "Expected an independent measuring copy.")
    try:
        clone.Unit = c.doc.Unit
        probe = clone.Pages.Item(page.Index).Shapes.Item(index)
        if probe.Type != 6 or probe.Text.Story.Text != s.Text.Story.Text:
            raise Fault("CONTEXT", "Could not identify the text in the measuring copy.")
        probe.Text.Story.CharSpacing = a.spacing
        measured = (probe.SizeWidth, probe.SizeHeight)
        inside(page, x, y, *measured)
    finally:
        clone.Dirty = False
        clone.Close()
    c.draw.guard(c.doc, state)
    s.Text.Story.CharSpacing = a.spacing
    place(page, s, x, y)
    check_size((s.Text.Story.CharSpacing, s.SizeWidth, s.SizeHeight), (a.spacing, *measured))
    return {**row(page, s), "tracking": s.Text.Story.CharSpacing, "previous_width_mm": width}


def set_gradient_stops(c, a):
    """Replace all interior color stops in an existing linear or radial fountain fill. Keep endpoints and geometry. An empty list clears interior stops."""
    s = shape(c.doc, a.shape_id, {1, 2, 3, 6})
    if s.Fill.Type != 2 or s.Fill.Fountain.Type not in (1, 2):
        raise Fault("FILL", "Apply a linear or radial fountain fill first.")
    fill = s.Fill.Fountain
    colors = fill.Colors
    before = gradient_points(fill)
    if len(before) < 2:
        raise Fault("FILL", "Incomplete fountain fill.")
    for i in reversed(range(1, colors.Count - 1)):
        colors.Item(i).Delete()
    for stop in a.stops:
        colors.Add(native_color(c.app, stop.color), stop.position)
    points = gradient_points(fill)
    expected = [before[0], *(stop.model_dump() for stop in a.stops), before[-1]]
    if points != expected:
        raise Fault("VERIFY", "The observed gradient positions or colors differ.")
    return {"shape_id": s.StaticID, "gradient_points": points, "kind": fill.Type, "angle_deg": fill.Angle}
