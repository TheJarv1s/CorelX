"""Native v26 geometry constructors: polygons, spirals, grids, dimensions, and connectors."""
from math import hypot

from .draw import bounds, check_size
from .editing import apply_style, inside
from .layout import row, shape
from .model import Fault, PAGE_SHAPES
from .tree import walk
from .vectors import (
    _command_group,
    _delete_quietly,
    _is_dirty,
    _restore_dirty,
    from_page_xy,
    mm_to_doc,
    to_page_xy,
)

_SPIRAL_TYPES = {"symmetric": 0, "logarithmic": 1}
_LINEAR_DIM_TYPES = {"horizontal": 0, "vertical": 1, "slanted": 2}
_DIM_PLACEMENTS = {"above": 0, "within": 1, "below": 2}
_CONNECTOR_TYPES = {"straight": 0, "right_angle": 1, "bspline": 2, "bezier": 3}
_ANCHORS = {
    "top_right": 1,
    "top_middle": 2,
    "top_left": 3,
    "middle_left": 4,
    "bottom_left": 5,
    "bottom_middle": 6,
    "bottom_right": 7,
    "middle_right": 8,
    "center": 9,
}


def page_room(page, extra):
    if sum(1 for _ in walk(page.Shapes)) + extra > PAGE_SHAPES:
        raise Fault("LIMIT", "Test page shape budget exceeded.")


def create_polygon(c, a):
    """Create a native polygon or star centered at (center_x_mm, center_y_mm) with explicit sides, radius, angle, and optional style."""
    p = c.doc.ActivePage
    inside(p, a.center_x_mm, a.center_y_mm)
    page_room(p, 1)
    cx, cy = to_page_xy(c.doc, p, a.center_x_mm, a.center_y_mm)
    radius = mm_to_doc(c.doc, a.radius_mm)
    inner_radius = mm_to_doc(c.doc, a.inner_radius_mm) if a.inner_radius_mm is not None else 0.0
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create polygon"):
        s = c.doc.ActiveLayer.CreatePolygon2(
            cx, cy, radius, a.sides, float(a.angle_deg), inner_radius, a.star, a.sharpness
        )
        if s is None or s.Type != 4:
            if s is not None:
                _delete_quietly(s, c.doc, was_dirty)
            else:
                _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create a native polygon shape.")
        try:
            inside(p, *bounds(p, s))
            apply_style(c.app, s, a)
        except Exception:
            _delete_quietly(s, c.doc, was_dirty)
            raise
    poly = s.Polygon
    return {
        **row(p, s),
        "sides": poly.Sides,
        "polygon_type": poly.Type,
        "sharpness": poly.Sharpness,
        "star": bool(a.star),
        "angle_deg": float(a.angle_deg),
    }


def create_spiral(c, a):
    """Create a symmetric or logarithmic spiral in the given bounding box in mm from page top left."""
    p = c.doc.ActivePage
    inside(p, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    page_room(p, 1)
    left, top = to_page_xy(c.doc, p, a.x_mm, a.y_mm)
    right = left + mm_to_doc(c.doc, a.width_mm)
    bottom = top - mm_to_doc(c.doc, a.height_mm)
    stype = _SPIRAL_TYPES[a.spiral_type]
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create spiral"):
        s = c.doc.ActiveLayer.CreateSpiral(left, top, right, bottom, a.revolutions, stype, a.growth_rate)
        if s is None or s.Type != 3 or s.Curve.Nodes.Count < 2:
            if s is not None:
                _delete_quietly(s, c.doc, was_dirty)
            else:
                _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create a native spiral curve.")
        try:
            apply_style(c.app, s, a)
        except Exception:
            _delete_quietly(s, c.doc, was_dirty)
            raise
    return {
        **row(p, s),
        "revolutions": a.revolutions,
        "spiral_type": a.spiral_type,
        "growth_rate": a.growth_rate,
        "nodes": s.Curve.Nodes.Count,
    }


def create_grid_boxes(c, a):
    """Create a grouped grid of columns x rows boxes in mm from page top left after checking the page shape budget."""
    p = c.doc.ActivePage
    inside(p, a.x_mm, a.y_mm, a.width_mm, a.height_mm)
    expected_cells = a.columns * a.rows
    page_room(p, 1 + expected_cells)
    left, top = to_page_xy(c.doc, p, a.x_mm, a.y_mm)
    right = left + mm_to_doc(c.doc, a.width_mm)
    bottom = top - mm_to_doc(c.doc, a.height_mm)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create grid boxes"):
        g = c.doc.ActiveLayer.CreateGridBoxes(left, top, right, bottom, a.columns, a.rows)
        if g is None or g.Type != 7 or g.Shapes.Count != expected_cells:
            if g is not None:
                _delete_quietly(g, c.doc, was_dirty)
            else:
                _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create the expected grid group.")
        try:
            apply_style(c.app, g, a)
            check_size(bounds(p, g), (a.x_mm, a.y_mm, a.width_mm, a.height_mm), tolerance=0.05)
        except Exception:
            _delete_quietly(g, c.doc, was_dirty)
            raise
    return {
        **row(p, g),
        "columns": a.columns,
        "rows": a.rows,
        "cell_count": g.Shapes.Count,
    }


def _angular_default_text_mm(page, center, p1, p2):
    v1x, v1y = p1.x_mm - center.x_mm, p1.y_mm - center.y_mm
    v2x, v2y = p2.x_mm - center.x_mm, p2.y_mm - center.y_mm
    r1, r2 = hypot(v1x, v1y), hypot(v2x, v2y)
    u1x, u1y = v1x / r1, v1y / r1
    u2x, u2y = v2x / r2, v2y / r2
    bx, by = u1x + u2x, u1y + u2y
    blen = hypot(bx, by)
    if blen <= 1e-6:
        # 180-degree rays: use a perpendicular unit vector.
        bx, by = -u1y, u1x
    else:
        bx, by = bx / blen, by / blen
    dist = 0.6 * min(r1, r2)
    tx = min(max(center.x_mm + bx * dist, 0.0), float(page.SizeWidth))
    ty = min(max(center.y_mm + by * dist, 0.0), float(page.SizeHeight))
    return tx, ty


def create_dimension(c, a):
    """Create a native editable linear (horizontal, vertical, slanted) or angular dimension (type 14) on the active page."""
    p = c.doc.ActivePage
    inside(p, a.point1.x_mm, a.point1.y_mm)
    inside(p, a.point2.x_mm, a.point2.y_mm)
    if a.center is not None:
        inside(p, a.center.x_mm, a.center.y_mm)
    if a.text_position is not None:
        inside(p, a.text_position.x_mm, a.text_position.y_mm)
    page_room(p, 1)
    p1x, p1y = to_page_xy(c.doc, p, a.point1.x_mm, a.point1.y_mm)
    p2x, p2y = to_page_xy(c.doc, p, a.point2.x_mm, a.point2.y_mm)
    sp1 = c.doc.CreateFreeSnapPoint(p1x, p1y)
    sp2 = c.doc.CreateFreeSnapPoint(p2x, p2y)
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create dimension"):
        if a.mode == "angular":
            cx, cy = to_page_xy(c.doc, p, a.center.x_mm, a.center.y_mm)
            spc = c.doc.CreateFreeSnapPoint(cx, cy)
            if a.text_position is not None:
                tx, ty = to_page_xy(c.doc, p, a.text_position.x_mm, a.text_position.y_mm)
            else:
                tx_mm, ty_mm = _angular_default_text_mm(p, a.center, a.point1, a.point2)
                tx, ty = to_page_xy(c.doc, p, tx_mm, ty_mm)
            # Pass all 18 parameters explicitly: v26.2 rejects omitted Prefix/Suffix/TextFont (TYPE_E_TYPEMISMATCH)
            # and non-null default 0 for Arrows/OutlineColor/TextColor interface pointers.
            s = c.doc.ActiveLayer.CreateAngularDimension(
                spc, sp1, sp2, tx, ty, a.precision, a.show_units, 0, a.boxed_text, a.leading_zero,
                a.prefix or "", a.suffix or "", -1.0, None, None, "", 0.0, None,
            )
        else:
            text_centered = a.text_position is None
            if a.text_position is not None:
                tx, ty = to_page_xy(c.doc, p, a.text_position.x_mm, a.text_position.y_mm)
            else:
                tx, ty = (p1x + p2x) / 2.0, (p1y + p2y) / 2.0
            # Units=15 is cdrDimensionUnitMM; pass all 22 parameters explicitly for v26.2 COM marshaling.
            s = c.doc.ActiveLayer.CreateLinearDimension(
                _LINEAR_DIM_TYPES[a.mode], sp1, sp2, text_centered, tx, ty,
                0, a.precision, a.show_units, 15, _DIM_PLACEMENTS[a.placement],
                a.horizontal_text, a.boxed_text, a.leading_zero,
                a.prefix or "", a.suffix or "", -1.0, None, None, "", 0.0, None,
            )
        if s is None or s.Type != 14:
            if s is not None:
                _delete_quietly(s, c.doc, was_dirty)
            else:
                _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create a native dimension shape.")
        try:
            dim = s.Dimension
            if a.prefix is not None:
                dim.Prefix = a.prefix
            if a.suffix is not None:
                dim.Suffix = a.suffix
            expected_dim_type = 1 if a.mode == "angular" else 0
            if dim.Type != expected_dim_type:
                raise Fault("VERIFY", "Corel returned an unexpected dimension type.")
            text_shape = dim.TextShape
            text_val = text_shape.Text.Story.Text if text_shape is not None else ""
        except Exception:
            _delete_quietly(s, c.doc, was_dirty)
            raise
    return {
        **row(p, s),
        "mode": a.mode,
        "dimension_type": dim.Type,
        "text": text_val,
        "precision": a.precision,
        "show_units": a.show_units,
    }


def _resolve_connector_endpoint(c, page, endpoint):
    if endpoint.shape_id is not None:
        src = shape(c.doc, endpoint.shape_id)
        return src.SnapPoints.BBox(_ANCHORS[endpoint.anchor or "center"])
    inside(page, endpoint.point_mm.x_mm, endpoint.point_mm.y_mm)
    return c.doc.CreateFreeSnapPoint(*to_page_xy(c.doc, page, endpoint.point_mm.x_mm, endpoint.point_mm.y_mm))


def create_connector(c, a):
    """Create a native straight, right-angle, B-spline, or Bezier connector (type 19) between shape anchors and/or free points."""
    p = c.doc.ActivePage
    page_room(p, 1)
    start_sp = _resolve_connector_endpoint(c, p, a.start)
    end_sp = _resolve_connector_endpoint(c, p, a.end)
    if hypot(start_sp.PositionX - end_sp.PositionX, start_sp.PositionY - end_sp.PositionY) <= 1e-6:
        raise Fault("GEOMETRY", "Connector endpoints coincide.")
    was_dirty = _is_dirty(c.doc)
    with _command_group(c.doc, "create connector"):
        if a.style == "right_angle" and a.corner_radius_mm > 0.0:
            s = c.doc.ActiveLayer.CreateRightAngleConnector(
                start_sp, end_sp, mm_to_doc(c.doc, a.corner_radius_mm)
            )
        else:
            s = c.doc.ActiveLayer.CreateConnectorEx(_CONNECTOR_TYPES[a.style], start_sp, end_sp)
        if s is None or s.Type != 19:
            if s is not None:
                _delete_quietly(s, c.doc, was_dirty)
            else:
                _restore_dirty(c.doc, was_dirty)
            raise Fault("VERIFY", "Corel did not create a native connector shape.")
        try:
            conn = s.Connector
            if conn.Type != _CONNECTOR_TYPES[a.style]:
                raise Fault("VERIFY", "Corel returned an unexpected connector style.")
            start_mm = list(from_page_xy(c.doc, p, conn.StartPoint.PositionX, conn.StartPoint.PositionY))
            end_mm = list(from_page_xy(c.doc, p, conn.EndPoint.PositionX, conn.EndPoint.PositionY))
        except Exception:
            _delete_quietly(s, c.doc, was_dirty)
            raise
    return {
        **row(p, s),
        "style": a.style,
        "connector_type": conn.Type,
        "corner_radius_mm": a.corner_radius_mm,
        "start_mm": start_mm,
        "end_mm": end_mm,
    }
