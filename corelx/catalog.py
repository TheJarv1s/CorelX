from .model import MODELS, READ
from .advanced import DESCRIPTIONS as ADVANCED_DESCRIPTIONS


DESCRIPTIONS = {
    "health": "Read connected CorelDRAW version and document count.",
    "list_documents": "Page through open documents. Indices are for immediate reads only.",
    "inspect_document": "Inspect one page and paginate its layers without changing document units.",
    "list_shapes": "Paginate one page's top-level shapes. Bounds are mm from page top left.",
    "create_document": "Create a new owned test page and return a process-scoped handle and revision.",
    "create_shapes_batch": "Create up to 5000 styled shapes in one undo group on an owned page. Supply shapes or an approved JSON asset ID.",
    "create_rectangle": "Place a rectangle in mm from page top left in an owned test page.",
    "create_text": "Place artistic text by its bounding-box top left in an owned test page.",
    "create_ellipse": "Create an ellipse or circle in the specified bounding box in mm from page top left.",
    "create_path": "Draw an open or closed path. Each segment has an end and optionally two cubic Bezier controls. All coordinates are absolute mm from page top left.",
    "inspect_owned_shape": "Read geometry, stacking, fill, outline and type-specific details by shape ID in the current owned scratch document.",
    "move_shape": "Place a shape's bounding-box top left at absolute page coordinates in mm.",
    "duplicate_shape": "Make an independent copy at absolute x/y in mm and return its new shape ID.",
    "resize_shape": "Set bounding-box width and height in mm while keeping the top left fixed.",
    "rotate_shape": "Set absolute counterclockwise rotation in degrees, then place the rotated bounding box by its top left in mm.",
    "set_fill": "Apply solid RGB (0..255) or CMYK (0..100) fill, or supply null for no fill.",
    "set_outline": "Apply a solid-color outline with width in mm, or supply null color and omit width to remove it.",
    "order_shape": "Move a shape to the front or back of its layer.",
    "edit_text": "Replace artistic text and set point size, retaining the bounding-box top left.",
    "save_as": "Publish a new CDR copy, reopen it to check pages, object nesting and geometry, and return a session template asset ID.",
    "export_preview": "Publish a new PNG preview at the requested DPI.",
    "export_pdf": "Publish one test page using the synthetic-proof PDF settings.",
}
DESCRIPTIONS.update(ADVANCED_DESCRIPTIONS)


def catalog():
    return [{"name": op, "description": DESCRIPTIONS[op], "read_only": op in READ,
             "inputSchema": schema.model_json_schema()} for op, schema in MODELS.items()]
