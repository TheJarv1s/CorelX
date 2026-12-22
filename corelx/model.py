from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class Fault(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


Length = Annotated[float, Field(ge=0.1, le=2000)]
Offset = Annotated[float, Field(ge=0, le=2000)]
Key = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Stem = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")]
Dpi = Annotated[int, Field(ge=10, le=600)]


class Slice(Args):
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=20, ge=1, le=100)


class Inspect(Slice):
    document_index: int = Field(ge=1, le=10000)
    page: int = Field(default=1, ge=1, le=10000)


class Sheet(Args):
    width_mm: Length
    height_mm: Length


class Target(Args):
    doc_id: Key
    revision: int = Field(ge=0)


class Rect(Target, Sheet):
    x_mm: Offset
    y_mm: Offset


class Text(Target):
    x_mm: Offset
    y_mm: Offset
    text: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")


class Point(Args):
    x_mm: Offset
    y_mm: Offset


class Cubic(Args):
    end: Point
    control1: Point
    control2: Point


class Line(Args):
    end: Point


class PathShape(Target):
    start: Point
    segments: list[Cubic | Line] = Field(min_length=1, max_length=128)
    closed: bool


class ObjectTarget(Target):
    shape_id: int = Field(ge=1, le=2147483647)


class Place(ObjectTarget, Point):
    pass


class Mirror(ObjectTarget):
    axis: Literal["horizontal", "vertical", "both"]


class Corners(ObjectTarget):
    style: Literal["round", "scallop", "chamfer"]
    radius_mm: Offset


class Resize(ObjectTarget, Sheet):
    pass


class Rotate(Place):
    angle_deg: float = Field(ge=0, lt=360)


Channel = Annotated[int, Field(ge=0, le=255)]
Ink = Annotated[int, Field(ge=0, le=100)]


class RGBColor(Args):
    r: Channel
    g: Channel
    b: Channel


class CMYKColor(Args):
    c: Ink
    m: Ink
    y: Ink
    k: Ink


class Fill(ObjectTarget):
    color: RGBColor | CMYKColor | None


class Outline(Fill):
    width_mm: float | None = Field(default=None, gt=0, le=20)

    @model_validator(mode="after")
    def width_with_color(self):
        if (self.color is None) != (self.width_mm is None):
            raise ValueError("Supply both color and width for a visible outline.")
        return self


class Stacking(ObjectTarget):
    position: Literal["front", "back"]


class Caption(ObjectTarget):
    text: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    size_pt: float = Field(ge=1, le=300)


class Output(Target):
    stem: Stem


class SvgOutput(Output):
    shape_id: int | None = Field(default=None, ge=1, le=2147483647,
                                 description="Omit to export the active page. Supply a top-level shape ID for a standalone SVG.")
    text_as_curves: bool = False


class GuideLine(Target):
    orientation: Literal["vertical", "horizontal"]
    position_mm: Offset


class WordStyle(ObjectTarget):
    word: str = Field(min_length=1, max_length=128, pattern=r"^\S+$")
    occurrence: int = Field(default=1, ge=1, le=4096, description="One-based exact, case-sensitive word occurrence.")
    bold: bool | None = None
    italic: bool | None = None
    size_pt: float | None = Field(default=None, ge=1, le=300)
    color: RGBColor | CMYKColor | None = None

    @model_validator(mode="after")
    def require_format(self):
        if all(v is None for v in (self.bold, self.italic, self.size_pt, self.color)):
            raise ValueError("Supply at least one formatting change.")
        return self


class Preview(Output):
    dpi: Dpi


class PDF(Output):
    preset: Literal["synthetic-proof"]


ObjectID = Annotated[int, Field(ge=1, le=2147483647)]
Label = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w -]+$")]
Body = Annotated[str, Field(min_length=1, max_length=4096, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]+$")]


class LayerName(Target):
    name: Label


class NamedShape(ObjectTarget):
    name: Label


class SymbolPlacement(Rect):
    name: Label


class SymbolFill(LayerName):
    color: RGBColor | CMYKColor


class Many(Target):
    shape_ids: list[ObjectID] = Field(min_length=2, max_length=32)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.shape_ids)) != len(self.shape_ids):
            raise ValueError("Shape IDs must be distinct.")
        return self


class Arrange(Many):
    mode: Literal["left", "right", "top", "bottom", "center_x", "center_y", "space_x", "space_y"]
    reference: Literal["first", "page", "extent"]


class AssetRect(Rect):
    asset: Stem


class Pair(ObjectTarget):
    target_id: ObjectID


class BooleanOp(Pair):
    operation: Literal["weld", "trim", "intersect", "combine"]


class Skew(ObjectTarget):
    axis: Literal["horizontal", "vertical"]
    angle_deg: float = Field(ge=-75, le=75)


class BlendSteps(ObjectTarget):
    steps: int = Field(ge=1, le=64)


class NewBlend(BlendSteps):
    target_id: ObjectID


class Overprint(ObjectTarget):
    fill: bool | None = None
    outline: bool | None = None

    @model_validator(mode="after")
    def selected(self):
        if self.fill is None and self.outline is None:
            raise ValueError("Select fill or outline.")
        return self


class PageNumber(Target):
    page: int = Field(ge=1, le=12)


class NewPage(Target, Sheet):
    name: Label


class Typography(Args):
    font: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    size_pt: float = Field(ge=1, le=300)
    bold: bool
    italic: bool
    alignment: Literal["left", "center", "right", "justify"]


class FormatText(ObjectTarget, Typography):
    pass


class Paragraph(Rect, Typography):
    text: Body


class NodeEdit(ObjectTarget, Point):
    node: int = Field(ge=1, le=4096)


class Contour(ObjectTarget):
    direction: Literal["inside", "outside"]
    offset_mm: Length


class Gradient(ObjectTarget):
    start: RGBColor | CMYKColor
    end: RGBColor | CMYKColor
    kind: Literal["linear", "radial"]
    angle_deg: float = Field(ge=-360, le=360)


class Continuation(Rect, ObjectTarget):
    pass


class Tracking(ObjectTarget):
    spacing: float = Field(ge=-50, le=200, description="Native Corel TextRange.CharSpacing value; zero restores normal spacing.")


class GradientStop(Args):
    position: int = Field(ge=1, le=99)
    color: RGBColor | CMYKColor


class GradientStops(ObjectTarget):
    stops: list[GradientStop] = Field(max_length=16)

    @model_validator(mode="after")
    def ascending(self):
        positions = [s.position for s in self.stops]
        if positions != sorted(set(positions)):
            raise ValueError("Interior positions must be distinct and increasing.")
        return self


class FrameColumns(ObjectTarget):
    columns: int = Field(ge=1, le=8)
    gutter_mm: float = Field(ge=0, le=200)

    @model_validator(mode="after")
    def single_column(self):
        if self.columns == 1 and self.gutter_mm != 0:
            raise ValueError("A single column has no gutter.")
        return self


class FlatShadow(ObjectTarget):
    offset_x_mm: float = Field(ge=-200, le=200)
    offset_y_mm: float = Field(ge=-200, le=200, description="Positive is down the page.")
    opacity: int = Field(ge=0, le=100)
    feather: int = Field(ge=0, le=100, description="Corel feather value.")
    color: RGBColor | CMYKColor


class QuadEnvelope(ObjectTarget):
    corners: list[Point] = Field(min_length=4, max_length=4, description=(
        "Four corners in page mm, clockwise from upper left: upper left, upper right, lower right, lower left."))

    @model_validator(mode="after")
    def convex(self):
        for i in range(4):
            a, b, c = (self.corners[(i+j) % 4] for j in range(3))
            cross = (b.x_mm-a.x_mm)*(c.y_mm-b.y_mm) - (b.y_mm-a.y_mm)*(c.x_mm-b.x_mm)
            if cross <= .0001:
                raise ValueError("Expected a non-degenerate clockwise convex quadrilateral.")
        return self


class Transparency(ObjectTarget):
    percent: int = Field(ge=0, le=100)


class Pen(ObjectTarget):
    caps: Literal["butt", "round", "square"]
    join: Literal["miter", "round", "bevel"]


class Raster(ObjectTarget):
    dpi: Dpi
    mode: Literal["rgb", "cmyk", "grayscale"]


class BitmapEffect(ObjectTarget):
    effect: Literal["invert", "posterize"]
    levels: int = Field(default=4, ge=2, le=64)


class PrintProfile(Args):
    color_mode: Literal["rgb", "cmyk", "native"]
    rgb_profile: str = Field(min_length=1, max_length=128)
    cmyk_profile: str = Field(min_length=1, max_length=128)
    bleed_mm: float = Field(ge=0, le=25)
    crop_marks: bool
    embed_fonts: bool
    text_as_curves: bool
    minimum_dpi: Dpi
    pdf_standard: Literal["default", "pdf-x4", "pdf-x1a"] = "default"
    output_condition: str | None = Field(default=None, min_length=1, max_length=128, description=(
        "Optional exact PDF /OutputConditionIdentifier. Omit unless the job explicitly specifies "
        "this identifier separately. Corel can write 'Custom' while embedding a named ICC."))
    output_icc_profile: str | None = Field(default=None, min_length=1, max_length=128, description=(
        "Expected description of the embedded destination ICC profile, e.g. 'ISO Coated v2 (ECI)'. "
        "Use this field when the job specifies an output ICC profile."))
    convert_spot_colors: bool | None = None
    preserve_overprints: bool | None = None


class Publication(Output):
    profile: PrintProfile


class Variant(Args):
    stem: Stem
    fields: dict[Label, Body] = Field(min_length=1, max_length=16)


class Series(Target):
    profile: PrintProfile
    rows: list[Variant] = Field(min_length=1, max_length=12)


class Substitutions(Target):
    fields: dict[Label, Body] = Field(min_length=1, max_length=16)


class Audit(Target):
    minimum_dpi: Dpi


class FontSearch(Slice):
    query: str = Field(default="", max_length=64)


class AssetTemplate(Args):
    asset: Stem


class InlineOutline(Args):
    color: RGBColor | CMYKColor | None
    width_mm: float | None = Field(default=None, gt=0, le=20)

    @model_validator(mode="after")
    def width_with_color(self):
        if (self.color is None) != (self.width_mm is None):
            raise ValueError("Supply both color and width for a visible outline.")
        return self


class BatchStyle(Args):
    outline: InlineOutline | None = None
    fill: RGBColor | CMYKColor | None = None
    apply_fill: bool = False
    name: Label | None = None


class BatchRect(BatchStyle, Sheet):
    kind: Literal["rect"]
    x_mm: Offset
    y_mm: Offset
    radius_mm: Offset = 0.0


class BatchEllipse(BatchStyle, Sheet):
    kind: Literal["ellipse"]
    x_mm: Offset
    y_mm: Offset


class BatchPath(BatchStyle):
    kind: Literal["path"]
    start: Point
    segments: list[Cubic | Line] = Field(min_length=1, max_length=1024)
    closed: bool


BatchShape = Annotated[BatchRect | BatchEllipse | BatchPath, Field(discriminator="kind")]


class ShapesBatch(Target):
    shapes: list[BatchShape] = Field(min_length=1, max_length=5000)
    label: Label = "CorelX batch"
    layer_name: Label | None = None
    return_ids: bool = False


MODELS = {
    "health": Args, "list_documents": Slice, "inspect_document": Inspect,
    "list_shapes": Inspect, "create_document": Sheet, "create_rectangle": Rect,
    "create_text": Text, "save_as": Output, "export_preview": Preview,
    "export_pdf": PDF,
    "create_ellipse": Rect, "create_path": PathShape, "move_shape": Place,
    "duplicate_shape": Place, "resize_shape": Resize, "rotate_shape": Rotate,
    "set_fill": Fill, "set_outline": Outline, "order_shape": Stacking, "edit_text": Caption,
    "inspect_owned_shape": ObjectTarget,
}
ADVANCED = {
    "set_frame_columns": FrameColumns, "set_drop_shadow": FlatShadow, "set_envelope": QuadEnvelope,
    "extend_text_frame": Continuation, "set_text_tracking": Tracking, "set_gradient_stops": GradientStops,
    "skew_shape": Skew, "create_blend": NewBlend, "set_blend_steps": BlendSteps, "set_overprint": Overprint,
    "outline_to_object_copy": Place, "break_apart_curve_copy": ObjectTarget,
    "define_symbol": NamedShape, "place_symbol": SymbolPlacement, "set_symbol_fill": SymbolFill,
    "format_word": WordStyle, "create_guide": GuideLine, "export_svg": SvgOutput,
    "mirror_shape": Mirror, "set_rectangle_corners": Corners, "convert_to_curves_copy": Place,
    "document_tree": Target, "create_layer": LayerName, "move_to_layer": NamedShape,
    "group_shapes": Many, "ungroup_shapes": ObjectTarget, "arrange_shapes": Arrange,
    "list_assets": Args, "import_asset": AssetRect, "open_template_copy": AssetTemplate,
    "name_shape": NamedShape, "powerclip": Pair, "list_fonts": FontSearch,
    "add_page": NewPage, "activate_page": PageNumber, "create_paragraph": Paragraph,
    "format_text": FormatText, "inspect_nodes": ObjectTarget, "move_node": NodeEdit,
    "boolean_shapes": BooleanOp, "offset_contour": Contour, "gradient_fill": Gradient,
    "set_transparency": Transparency, "set_pen_style": Pen, "rasterize_copy": Raster,
    "bitmap_effect_copy": BitmapEffect, "replace_fields": Substitutions,
    "preflight_document": Audit, "publish_pdf": Publication, "publish_series": Series,
    "create_shapes_batch": ShapesBatch,
}
MODELS.update(ADVANCED)
READ = {"health", "list_documents", "inspect_document", "list_shapes", "inspect_owned_shape"}
READ.update({"document_tree", "list_assets", "list_fonts", "inspect_nodes", "preflight_document"})


def validate(op, args, write):
    if not isinstance(op, str) or op not in MODELS:
        raise Fault("UNKNOWN_OPERATION", "Unknown operation.")
    if op not in READ and not write:
        raise Fault("READ_ONLY", "Restart the local process with --allow-test-write.")
    try:
        return MODELS[op].model_validate(args)
    except ValidationError as e:
        fields = [err["loc"][0] for err in e.errors() if err["loc"] and err["loc"][0] in MODELS[op].model_fields]
        raise Fault("INVALID", "Invalid arguments" + (": " + ", ".join(fields) if fields else ".")) from None
