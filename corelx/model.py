from math import isclose
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError, model_validator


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


class InlineFill(Args):
    color: RGBColor | CMYKColor


class InlineOutline(InlineFill):
    width_mm: float = Field(gt=0, le=20)


class InlineStyle(Args):
    fill: InlineFill | None = None
    outline: InlineOutline | None = None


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


class StyledRect(Rect, InlineStyle):
    pass


class StyledPath(PathShape, InlineStyle):
    pass


BatchLabel = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w -]+$")]


class BatchBox(Sheet, Point, InlineStyle):
    type: Literal["rect", "ellipse"]
    name: BatchLabel | None = None
    radius_mm: Offset = 0.0

    @model_validator(mode="after")
    def radius_for_rect(self):
        if self.type != "rect" and self.radius_mm:
            raise ValueError("Radius is only valid for a rectangle.")
        return self


class BatchPath(InlineStyle):
    type: Literal["path"]
    name: BatchLabel | None = None
    start: Point
    segments: list[Cubic | Line] = Field(min_length=1, max_length=65536)
    closed: bool


class LegacyOutline(Args):
    color: RGBColor | CMYKColor | None
    width_mm: float | None = Field(default=None, gt=0, le=20)

    @model_validator(mode="after")
    def width_with_color(self):
        if (self.color is None) != (self.width_mm is None):
            raise ValueError("Supply both color and width for a visible outline.")
        return self


class LegacyStyle(Args):
    outline: LegacyOutline | None = None
    fill: RGBColor | CMYKColor | None = None
    apply_fill: bool = False
    name: BatchLabel | None = None


class LegacyRect(Sheet, Point, LegacyStyle):
    kind: Literal["rect"]
    radius_mm: Offset = 0.0


class LegacyEllipse(Sheet, Point, LegacyStyle):
    kind: Literal["ellipse"]


class LegacyPath(LegacyStyle):
    kind: Literal["path"]
    start: Point
    segments: list[Cubic | Line] = Field(min_length=1, max_length=1024)
    closed: bool


CanonicalBatchShape = Annotated[BatchBox | BatchPath, Field(discriminator="type")]
LegacyBatchShape = Annotated[LegacyRect | LegacyEllipse | LegacyPath, Field(discriminator="kind")]
LEGACY_SHAPE = TypeAdapter(LegacyBatchShape)


def normalize_batch_shape(value):
    if not isinstance(value, dict) or "kind" not in value:
        return value
    old = LEGACY_SHAPE.validate_python(value)
    data = old.model_dump(exclude_unset=True)
    data["type"] = data.pop("kind")
    data.pop("apply_fill", None)
    data.pop("fill", None)
    data.pop("outline", None)
    if old.fill is not None:
        data["fill"] = {"color": old.fill.model_dump()}
    elif old.apply_fill:
        data["fill"] = None
    if old.outline is not None:
        data["outline"] = old.outline.model_dump() if old.outline.color is not None else None
    return data


CompatibleBatchShape = Annotated[CanonicalBatchShape, BeforeValidator(
    normalize_batch_shape, json_schema_input_type=CanonicalBatchShape | LegacyBatchShape)]
BATCH_BYTES = 10 * 1024 * 1024
PAGE_SHAPES = 5000
ShapeList = Annotated[list[CompatibleBatchShape], Field(min_length=1, max_length=PAGE_SHAPES)]


class ShapesBatch(Target):
    shapes: ShapeList | None = None
    asset: Stem | None = Field(default=None, description="Operator-approved local JSON file ID.")
    label: BatchLabel = "CorelX batch"
    layer_name: BatchLabel | None = None
    return_ids: bool = False

    @model_validator(mode="after")
    def one_source(self):
        if (self.shapes is None) == (self.asset is None):
            raise ValueError("Supply either shapes or asset.")
        return self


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
    detailed: bool = False
    bleed_mm: float | None = Field(default=None, ge=0, le=25)
    detail_limit: int = Field(default=100, ge=1, le=1000)


class FontSearch(Slice):
    query: str = Field(default="", max_length=64)


class GridSlot(Args):
    page: int = Field(ge=1, le=12)
    rotation_deg: Literal[0, 90, 180, 270] = 0


class ImposeGrid(Target, Sheet):
    rows: int = Field(ge=1, le=12)
    columns: int = Field(ge=1, le=12)
    margin_x_mm: Offset = 0
    margin_y_mm: Offset = 0
    gap_x_mm: Offset = 0
    gap_y_mm: Offset = 0
    slots: list[GridSlot | None] = Field(min_length=1, max_length=144)


class ExtendedImposeGrid(ImposeGrid):
    bleed_mm: float = Field(default=0, ge=0, le=25, description=(
        "Uniform artwork allowance beyond each source trim edge. The full bleed "
        "envelope must fit each cell at 100%; margins and gaps remain clear. "
        "Does not generate missing artwork or prepress marks."))
    allow_powerclips: bool = Field(default=False, description=(
        "Allow supported PowerClip trees with content locked to their frames; "
        "verify hierarchy, lock state and all descendant bounds after transformation."))


class SortNamedGroups(Target, Point):
    layer_name: Label | None = None
    columns: int = Field(ge=1, le=100)
    gap_x_mm: Offset = 0
    gap_y_mm: Offset = 0
    order: Literal["ascending", "descending"] = "ascending"
    return_order: bool = False


class AssetTemplate(Args):
    asset: Stem


Size = Annotated[float, Field(ge=0, le=1_000_000)]
Kind = Annotated[int, Field(ge=0, le=10000)]


class DiagnosticScope(Target):
    page: int | None = Field(default=None, ge=1, le=12, description="Omit to inspect all owned document pages.")
    offset: int = Field(default=0, ge=0, le=100000)
    limit: int = Field(default=100, ge=1, le=100)


class PageExtents(DiagnosticScope):
    include_nonprintable: bool = False


class LayerScope(DiagnosticScope):
    include_master: bool = True


class TextFlow(DiagnosticScope):
    overflow_only: bool = False


class BitmapLinks(DiagnosticScope):
    minimum_dpi: Dpi = 300


class CurveMetrics(DiagnosticScope):
    shape_id: ObjectID | None = None
    subpaths_offset: int = Field(default=0, ge=0, le=100000)
    subpaths_limit: int = Field(default=100, ge=1, le=1000)


class ShapeRules(DiagnosticScope):
    kinds: list[Kind] | None = Field(default=None, min_length=1, max_length=50)
    layer_name: str | None = Field(default=None, min_length=1, max_length=128)
    visible: bool | None = None
    locked: bool | None = None
    min_width_mm: Size | None = None
    max_width_mm: Size | None = None
    min_height_mm: Size | None = None
    max_height_mm: Size | None = None
    recursive: bool = True

    @model_validator(mode="after")
    def valid_filters(self):
        if self.kinds is not None and len(set(self.kinds)) != len(self.kinds):
            raise ValueError("Shape types must be distinct.")
        for low, high in ((self.min_width_mm, self.max_width_mm),
                          (self.min_height_mm, self.max_height_mm)):
            if low is not None and high is not None and low > high:
                raise ValueError("Minimum dimension exceeds maximum.")
        return self


Shift = Annotated[float, Field(ge=-2000, le=2000)]
LayerTitle = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")]


class ExtractClip(ObjectTarget):
    offset_x_mm: Shift = 0.0
    offset_y_mm: Shift = 0.0


class RepositionClip(ObjectTarget):
    offset_x_mm: Shift
    offset_y_mm: Shift


class FitFrame(ObjectTarget):
    min_size_pt: float = Field(ge=1, le=300)


class LinkFrames(ObjectTarget):
    target_id: ObjectID
    mode: Literal["link", "unlink"]

    @model_validator(mode="after")
    def distinct(self):
        if self.shape_id == self.target_id:
            raise ValueError("Select two distinct frames.")
        return self


class ResizePage(PageNumber, Sheet):
    pass


class MovePage(PageNumber):
    target_page: int = Field(ge=1, le=12)


class LayerState(Target):
    layer_name: LayerTitle
    visible: bool | None = None
    printable: bool | None = None
    editable: bool | None = None

    @model_validator(mode="after")
    def some_change(self):
        if all(v is None for v in (self.visible, self.printable, self.editable)):
            raise ValueError("Supply at least one layer flag.")
        return self


class ReorderLayer(Target):
    layer_name: LayerTitle
    reference_layer: LayerTitle
    position: Literal["above", "below"]

    @model_validator(mode="after")
    def distinct(self):
        if self.layer_name == self.reference_layer:
            raise ValueError("Select two distinct layers.")
        return self


CurveIndex = Annotated[int, Field(ge=1, le=4096)]


class ReverseCurve(ObjectTarget):
    subpath_index: CurveIndex | None = Field(
        default=None,
        description="Optional one-based subpath index; omit to reverse all subpaths.",
    )


class JoinSubpaths(ObjectTarget):
    tolerance_mm: float = Field(
        default=0.0, ge=0.0, le=500.0,
        description="Maximum gap in mm between touching open endpoints.",
    )
    allow_reversals: bool = True


class ReduceNodesCopy(ObjectTarget):
    amount: float | None = Field(
        default=None, ge=0.0, le=100.0,
        description="Reduction strength 0..100; omit for Corel automatic reduction (-1.0).",
    )
    max_deviation_mm: float | None = Field(
        default=None, gt=0.0, le=500.0,
        description="Fail closed and delete the copy if measured deviation exceeds this limit in mm.",
    )


class RemoveOverlapsCopy(ObjectTarget):
    pass


class InsertCurveNode(ObjectTarget):
    subpath_index: CurveIndex | None = Field(
        default=None,
        description="One-based subpath index; required unless segment_index is supplied.",
    )
    segment_index: CurveIndex | None = Field(
        default=None,
        description="One-based segment index on the curve, or within subpath_index when both are supplied.",
    )
    offset: float = Field(gt=0.0, le=100000.0)
    offset_type: Literal["absolute", "relative", "param"] = "relative"

    @model_validator(mode="after")
    def valid_target_and_offset(self):
        if self.subpath_index is None and self.segment_index is None:
            raise ValueError("Supply subpath_index or segment_index.")
        if self.offset_type in ("relative", "param") and not (0.0 < self.offset < 1.0):
            raise ValueError("Relative or parametric offset must satisfy 0 < offset < 1.")
        return self


class SetBezierHandles(ObjectTarget):
    segment_index: CurveIndex = Field(
        description="One-based segment index on the curve, or within subpath_index when supplied.",
    )
    subpath_index: CurveIndex | None = Field(
        default=None,
        description="Optional one-based subpath index.",
    )
    start_handle: Point | None = None
    end_handle: Point | None = None
    start_node_type: Literal["cusp", "smooth", "symmetrical"] | None = None
    end_node_type: Literal["cusp", "smooth", "symmetrical"] | None = None

    @model_validator(mode="after")
    def some_change(self):
        if all(v is None for v in (self.start_handle, self.end_handle, self.start_node_type, self.end_node_type)):
            raise ValueError("Supply at least one handle coordinate or node type.")
        return self


class RoundCurveCorners(ObjectTarget):
    mode: Literal["fillet", "scallop", "chamfer"] = "fillet"
    radius_mm: float | None = Field(default=None, gt=0.0, le=2000.0)
    distance_a_mm: float | None = Field(default=None, gt=0.0, le=2000.0)
    distance_b_mm: float | None = Field(default=None, gt=0.0, le=2000.0)
    node_indices: list[CurveIndex] | None = Field(
        default=None, min_length=1, max_length=512,
        description="Optional one-based distinct node indices; omit to round all eligible corners.",
    )
    combine_smooth_segments: bool = True

    @model_validator(mode="after")
    def valid_corner_params(self):
        if self.node_indices is not None and len(set(self.node_indices)) != len(self.node_indices):
            raise ValueError("Node indices must be distinct.")
        if self.mode in ("fillet", "scallop"):
            if self.radius_mm is None:
                raise ValueError("Supply radius_mm for fillet or scallop mode.")
            if self.distance_a_mm is not None or self.distance_b_mm is not None:
                raise ValueError("Chamfer distances are only valid in chamfer mode.")
        else:
            if self.distance_a_mm is None:
                raise ValueError("Supply distance_a_mm for chamfer mode.")
            if self.radius_mm is not None:
                raise ValueError("radius_mm is not valid in chamfer mode.")
        return self


class CreateBoundaryCopy(Target):
    shape_id: ObjectID | None = None
    shape_ids: list[ObjectID] | None = Field(default=None, min_length=1, max_length=128)
    offset_x_mm: Shift = 0.0
    offset_y_mm: Shift = 0.0
    place_on_top: bool = False

    @model_validator(mode="after")
    def one_source_and_distinct(self):
        if (self.shape_id is None) == (self.shape_ids is None):
            raise ValueError("Supply either shape_id or shape_ids.")
        if self.shape_ids is not None and len(set(self.shape_ids)) != len(self.shape_ids):
            raise ValueError("Shape IDs must be distinct.")
        return self


class CreatePolygon(Target, InlineStyle):
    center_x_mm: Offset
    center_y_mm: Offset
    radius_mm: float = Field(gt=0.0, le=2000.0)
    sides: int = Field(ge=3, le=500)
    angle_deg: float = Field(default=0.0, ge=-360.0, le=360.0)
    inner_radius_mm: float | None = Field(default=None, gt=0.0, le=2000.0)
    star: bool = False
    sharpness: int = Field(default=0, ge=0, le=100)

    @model_validator(mode="after")
    def valid_polygon(self):
        if self.inner_radius_mm is not None and not (0.0 < self.inner_radius_mm < self.radius_mm):
            raise ValueError("inner_radius_mm must satisfy 0 < inner_radius_mm < radius_mm.")
        if self.star:
            if self.sides < 5:
                raise ValueError("star=True requires sides >= 5.")
            max_sharpness = (self.sides - 3) // 2
            if self.sharpness > max_sharpness:
                raise ValueError(f"sharpness must be <= {max_sharpness} for a {self.sides}-sided star.")
        return self


class CreateSpiral(Target, InlineStyle):
    x_mm: Offset
    y_mm: Offset
    width_mm: float = Field(gt=0.0, le=2000.0)
    height_mm: float = Field(gt=0.0, le=2000.0)
    revolutions: int = Field(default=4, ge=1, le=100)
    spiral_type: Literal["symmetric", "logarithmic"] = "symmetric"
    growth_rate: int = Field(default=50, ge=1, le=100)


class CreateGridBoxes(Target, InlineStyle):
    x_mm: Offset
    y_mm: Offset
    width_mm: float = Field(gt=0.0, le=2000.0)
    height_mm: float = Field(gt=0.0, le=2000.0)
    columns: int = Field(ge=1, le=200)
    rows: int = Field(ge=1, le=200)

    @model_validator(mode="after")
    def within_shape_budget(self):
        if 1 + self.columns * self.rows > PAGE_SHAPES:
            raise ValueError("Grid cell count exceeds page shape budget.")
        return self


class CreateDimension(Target):
    mode: Literal["horizontal", "vertical", "slanted", "angular"]
    point1: Point
    point2: Point
    center: Point | None = None
    text_position: Point | None = None
    precision: int = Field(default=2, ge=0, le=6)
    show_units: bool = True
    placement: Literal["above", "within", "below"] = "within"
    horizontal_text: bool = False
    boxed_text: bool = False
    leading_zero: bool = True
    prefix: str | None = Field(default=None, max_length=32, pattern=r"^[^\x00-\x1f\x7f]*$")
    suffix: str | None = Field(default=None, max_length=32, pattern=r"^[^\x00-\x1f\x7f]*$")

    @model_validator(mode="after")
    def valid_points(self):
        if isclose(self.point1.x_mm, self.point2.x_mm, abs_tol=1e-6) and isclose(self.point1.y_mm, self.point2.y_mm, abs_tol=1e-6):
            raise ValueError("point1 and point2 must be distinct.")
        if self.mode == "horizontal" and isclose(self.point1.x_mm, self.point2.x_mm, abs_tol=1e-6):
            raise ValueError("Horizontal dimension requires distinct X coordinates.")
        if self.mode == "vertical" and isclose(self.point1.y_mm, self.point2.y_mm, abs_tol=1e-6):
            raise ValueError("Vertical dimension requires distinct Y coordinates.")
        if self.mode == "angular":
            if self.center is None:
                raise ValueError("Angular dimension requires center.")
            for pt in (self.point1, self.point2):
                if isclose(self.center.x_mm, pt.x_mm, abs_tol=1e-6) and isclose(self.center.y_mm, pt.y_mm, abs_tol=1e-6):
                    raise ValueError("Angular dimension center must be distinct from point1 and point2.")
            dx1, dy1 = self.point1.x_mm - self.center.x_mm, self.point1.y_mm - self.center.y_mm
            dx2, dy2 = self.point2.x_mm - self.center.x_mm, self.point2.y_mm - self.center.y_mm
            if isclose(dx1 * dy2 - dy1 * dx2, 0.0, abs_tol=1e-6) and (dx1 * dx2 + dy1 * dy2) > 0:
                raise ValueError("Angular dimension rays must not coincide.")
        elif self.center is not None:
            raise ValueError("center is only valid for angular mode.")
        return self


ConnectorAnchor = Literal[
    "top_left", "top_middle", "top_right",
    "middle_left", "center", "middle_right",
    "bottom_left", "bottom_middle", "bottom_right",
]


class ConnectorEndpoint(Args):
    shape_id: ObjectID | None = None
    anchor: ConnectorAnchor | None = None
    point_mm: Point | None = None

    @model_validator(mode="after")
    def one_target(self):
        if (self.shape_id is None) == (self.point_mm is None):
            raise ValueError("Supply either shape_id or point_mm.")
        if self.point_mm is not None and self.anchor is not None:
            raise ValueError("anchor is only valid with shape_id.")
        return self


class CreateConnector(Target):
    start: ConnectorEndpoint
    end: ConnectorEndpoint
    style: Literal["straight", "right_angle", "bspline", "bezier"] = "straight"
    corner_radius_mm: float = Field(default=0.0, ge=0.0, le=500.0)

    @model_validator(mode="after")
    def valid_connector(self):
        if self.corner_radius_mm > 0.0 and self.style != "right_angle":
            raise ValueError("corner_radius_mm > 0 is only valid for right_angle style.")
        if (self.start.point_mm is not None and self.end.point_mm is not None
                and isclose(self.start.point_mm.x_mm, self.end.point_mm.x_mm, abs_tol=1e-6)
                and isclose(self.start.point_mm.y_mm, self.end.point_mm.y_mm, abs_tol=1e-6)):
            raise ValueError("Connector start and end points must be distinct.")
        if (self.start.shape_id is not None and self.end.shape_id is not None
                and self.start.shape_id == self.end.shape_id
                and (self.start.anchor or "center") == (self.end.anchor or "center")):
            raise ValueError("Connector start and end anchors must be distinct.")
        return self


class RepeatShapes(Target):
    shape_id: ObjectID | None = None
    shape_ids: list[ObjectID] | None = Field(default=None, min_length=1, max_length=128)
    copies: int = Field(ge=1, le=500)
    step_x_mm: Shift = 0.0
    step_y_mm: Shift = 0.0
    mode: Literal["offset", "spacing"] = "offset"
    keep_within_page: bool = False

    @model_validator(mode="after")
    def valid_repeat(self):
        if (self.shape_id is None) == (self.shape_ids is None):
            raise ValueError("Supply either shape_id or shape_ids.")
        if self.shape_ids is not None and len(set(self.shape_ids)) != len(self.shape_ids):
            raise ValueError("Shape IDs must be distinct.")
        if self.step_x_mm == 0.0 and self.step_y_mm == 0.0:
            raise ValueError("Supply a non-zero step_x_mm or step_y_mm.")
        return self


class SetRotationCenter(ObjectTarget):
    center_x_mm: Offset
    center_y_mm: Offset
    angle_deg: float | None = Field(default=None, ge=-360.0, le=360.0)


class CreateAngledGuide(Target):
    x_mm: Offset
    y_mm: Offset
    angle_deg: float = Field(ge=-360.0, le=360.0)


FontName = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")]
FontLineStyle = Literal[
    "none", "single_thin", "single_thin_word", "single_thick",
    "single_thick_word", "double_thin", "double_thin_word",
]
OpenTypeTag = Annotated[str, Field(pattern=r"^[A-Za-z0-9]{4}$")]
OpenTypeState = Annotated[int, Field(ge=0, le=99)]


class FitTextToPath(ObjectTarget):
    path_id: ObjectID
    distance_from_path_mm: float | None = Field(default=None, ge=-500.0, le=500.0)
    offset_mm: float | None = Field(default=None, ge=-2000.0, le=2000.0)
    orientation: Literal["rotate", "vertical_skew", "horizontal_skew", "upright", "transform"] | None = None
    placement: Literal["left", "right", "center"] | None = None
    vert_placement: Literal["custom", "baseline", "ascender", "descender", "center"] | None = None
    place_on_other_side: bool | None = None
    quadrant: Literal["left", "right", "top", "bottom"] | None = None

    @model_validator(mode="after")
    def distinct_shapes(self):
        if self.shape_id == self.path_id:
            raise ValueError("shape_id and path_id must be distinct.")
        return self


class ConvertTextKind(ObjectTarget):
    target: Literal["artistic", "paragraph"]


class FormatTextRange(ObjectTarget):
    start: int = Field(ge=0, le=100000)
    end: int = Field(ge=1, le=100000)
    bold: bool | None = None
    italic: bool | None = None
    underline: FontLineStyle | None = None
    strikethru: FontLineStyle | None = None
    font: FontName | None = None
    size_pt: float | None = Field(default=None, gt=0.0, le=300.0)
    case: Literal["normal", "small_caps", "all_caps"] | None = None
    position: Literal["normal", "subscript", "superscript"] | None = None
    char_spacing: float | None = Field(default=None, ge=-50.0, le=200.0)
    range_kerning: int | None = Field(default=None, ge=-500, le=500)
    fill: RGBColor | CMYKColor | None = None

    @model_validator(mode="after")
    def valid_range_and_style(self):
        if self.start >= self.end:
            raise ValueError("start must be strictly less than end.")
        if all(
            v is None
            for v in (
                self.bold, self.italic, self.underline, self.strikethru,
                self.font, self.size_pt, self.case, self.position,
                self.char_spacing, self.range_kerning, self.fill,
            )
        ):
            raise ValueError("Supply at least one formatting property.")
        return self


class SetParagraphSpacing(ObjectTarget):
    paragraph_index: int | None = Field(default=None, ge=1, le=4096)
    line_spacing_type: Literal["percent_char_height", "pt", "percent_point_size"] | None = None
    line_spacing: float | None = Field(default=None, gt=0.0, le=1000.0)
    para_before: float | None = Field(default=None, ge=0.0, le=1000.0)
    para_after: float | None = Field(default=None, ge=0.0, le=1000.0)
    first_line_indent_mm: float | None = Field(default=None, ge=-500.0, le=500.0)
    left_indent_mm: float | None = Field(default=None, ge=0.0, le=500.0)
    right_indent_mm: float | None = Field(default=None, ge=0.0, le=500.0)

    @model_validator(mode="after")
    def some_spacing(self):
        if all(
            v is None
            for v in (
                self.line_spacing_type, self.line_spacing, self.para_before,
                self.para_after, self.first_line_indent_mm, self.left_indent_mm,
                self.right_indent_mm,
            )
        ):
            raise ValueError("Supply at least one spacing or indent property.")
        return self


class SetTextFrameAlignment(ObjectTarget):
    alignment: Literal["top", "center", "bottom", "full"]


class SetOpenTypeFeatures(ObjectTarget):
    features: dict[OpenTypeTag, OpenTypeState] = Field(min_length=1, max_length=32)
    start: int | None = Field(default=None, ge=0, le=100000)
    end: int | None = Field(default=None, ge=1, le=100000)

    @model_validator(mode="after")
    def valid_optional_range(self):
        if (self.start is None) != (self.end is None):
            raise ValueError("Supply both start and end, or omit both.")
        if self.start is not None and self.start >= self.end:
            raise ValueError("start must be strictly less than end.")
        return self


class SetBullets(ObjectTarget):
    enabled: bool = True
    paragraph_index: int | None = Field(default=None, ge=1, le=4096)
    symbol: str = Field(default="\u2022", min_length=1, max_length=4, pattern=r"^[^\x00-\x1f\x7f]+$")
    font: FontName | None = None
    size_pt: float = Field(default=0.0, ge=0.0, le=300.0)
    baseline_shift_pt: float = Field(default=0.0, ge=-200.0, le=200.0)
    horizontal_position_mm: float = Field(default=0.0, ge=0.0, le=500.0)
    hanging_indent: bool = True


class SetDropCap(ObjectTarget):
    enabled: bool = True
    paragraph_index: int | None = Field(default=None, ge=1, le=4096)
    lines_dropped: int = Field(default=3, ge=1, le=20)
    distance_from_text_mm: float = Field(default=0.0, ge=0.0, le=200.0)
    hanging_indent: bool = False


PaletteIdName = Literal[
    "custom", "trumatch", "pantone_process", "pantone_corel8", "uniform",
    "focoltone", "spectramaster", "toyo", "dic", "lab", "user_inks", "hks",
    "web_safe", "pantone_metallic", "pantone_pastel_coated",
    "pantone_pastel_uncoated", "pantone_hex_coated", "pantone_hex_uncoated",
    "pantone_matte", "pantone_coated", "pantone_uncoated",
    "pantone_process_euro", "pantone_solid2process_euro", "svg",
]

MergeModeName = Literal[
    "normal", "and", "or", "xor", "invert", "add", "subtract", "multiply",
    "divide", "if_lighter", "if_darker", "texturize", "color", "hue",
    "saturation", "lightness", "red", "green", "blue", "difference", "behind",
    "screen", "overlay", "softlight", "hardlight", "dodge", "burn", "exclusion",
]


class SetSpotColor(ObjectTarget):
    mode: Literal["fixed", "by_name", "registration"]
    palette_id: PaletteIdName | None = None
    palette_index: int | None = Field(default=None, ge=1, le=100000)
    palette_identifier: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    spot_color_name: str | None = Field(default=None, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
    tint: int = Field(default=100, ge=0, le=100)
    target: Literal["fill", "outline", "both"] = "fill"
    outline_width_mm: float | None = Field(default=None, gt=0.0, le=20.0)

    @model_validator(mode="after")
    def valid_mode_fields(self):
        if self.mode == "fixed":
            if self.palette_id is None or self.palette_index is None:
                raise ValueError("fixed mode requires palette_id and palette_index.")
            if self.palette_identifier is not None or self.spot_color_name is not None:
                raise ValueError("palette_identifier and spot_color_name are only valid for by_name mode.")
        elif self.mode == "by_name":
            if self.palette_identifier is None or self.spot_color_name is None:
                raise ValueError("by_name mode requires palette_identifier and spot_color_name.")
            if self.palette_id is not None or self.palette_index is not None:
                raise ValueError("palette_id and palette_index are only valid for fixed mode.")
        else:
            if any(v is not None for v in (self.palette_id, self.palette_index, self.palette_identifier, self.spot_color_name)):
                raise ValueError("registration mode does not accept palette or spot name fields.")
        if self.target == "fill" and self.outline_width_mm is not None:
            raise ValueError("outline_width_mm is only valid when target is outline or both.")
        return self


class SetFountainTransparency(ObjectTarget):
    start_pct: int = Field(default=0, ge=0, le=100)
    end_pct: int = Field(default=100, ge=0, le=100)
    type: Literal["linear", "radial", "conical", "square"] = "linear"
    angle_deg: float = Field(default=0.0, ge=-360.0, le=360.0)
    steps: int = Field(default=0, ge=0, le=999)
    edge_pad: int = Field(default=0, ge=0, le=49)
    midpoint: int = Field(default=50, ge=1, le=99)
    center_offset_x_pct: float = Field(default=0.0, ge=-100.0, le=100.0)
    center_offset_y_pct: float = Field(default=0.0, ge=-100.0, le=100.0)
    merge_mode: MergeModeName = "normal"
    applied_to: Literal["fill", "outline", "both"] = "both"


class AdjustColorTone(ObjectTarget):
    mode: Literal["bci", "hsl", "color_balance", "gamma"]
    brightness: int | None = Field(default=None, ge=-100, le=100)
    contrast: int | None = Field(default=None, ge=-100, le=100)
    intensity: int | None = Field(default=None, ge=-100, le=100)
    hue: int | None = Field(default=None, ge=-180, le=180)
    saturation: int | None = Field(default=None, ge=-100, le=100)
    lightness: int | None = Field(default=None, ge=-100, le=100)
    cyan_red: int | None = Field(default=None, ge=-100, le=100)
    magenta_green: int | None = Field(default=None, ge=-100, le=100)
    yellow_blue: int | None = Field(default=None, ge=-100, le=100)
    shadows: bool = True
    midtones: bool = True
    highlights: bool = True
    preserve_luminance: bool = True
    gamma: float | None = Field(default=None, ge=0.1, le=10.0)

    @model_validator(mode="after")
    def valid_tone_mode(self):
        bci = (self.brightness, self.contrast, self.intensity)
        hsl = (self.hue, self.saturation, self.lightness)
        cb = (self.cyan_red, self.magenta_green, self.yellow_blue)
        if self.mode == "bci":
            if all(v is None for v in bci):
                raise ValueError("bci mode requires at least one of brightness, contrast, or intensity.")
            if any(v is not None for v in (*hsl, *cb, self.gamma)):
                raise ValueError("Unexpected parameters for bci mode.")
        elif self.mode == "hsl":
            if all(v is None for v in hsl):
                raise ValueError("hsl mode requires at least one of hue, saturation, or lightness.")
            if any(v is not None for v in (*bci, *cb, self.gamma)):
                raise ValueError("Unexpected parameters for hsl mode.")
        elif self.mode == "color_balance":
            if all(v is None for v in cb):
                raise ValueError("color_balance mode requires at least one of cyan_red, magenta_green, or yellow_blue.")
            if not (self.shadows or self.midtones or self.highlights):
                raise ValueError("color_balance mode requires at least one tonal range enabled.")
            if any(v is not None for v in (*bci, *hsl, self.gamma)):
                raise ValueError("Unexpected parameters for color_balance mode.")
        else:
            if self.gamma is None:
                raise ValueError("gamma mode requires gamma.")
            if any(v is not None for v in (*bci, *hsl, *cb)):
                raise ValueError("Unexpected parameters for gamma mode.")
        return self


class ResampleBitmap(ObjectTarget):
    width_px: int = Field(default=0, ge=0, le=16000)
    height_px: int = Field(default=0, ge=0, le=16000)
    resolution_x_dpi: float = Field(default=0.0, ge=0.0, le=2400.0)
    resolution_y_dpi: float = Field(default=0.0, ge=0.0, le=2400.0)
    anti_alias: bool = True

    @model_validator(mode="after")
    def some_dimension(self):
        if self.width_px == 0 and self.height_px == 0 and self.resolution_x_dpi == 0.0 and self.resolution_y_dpi == 0.0:
            raise ValueError("Supply at least one positive pixel dimension or DPI resolution.")
        return self


class ConvertBitmapMode(ObjectTarget):
    mode: Literal["grayscale", "rgb", "cmyk", "lab"]


class TraceBitmapCopy(ObjectTarget):
    trace_type: Literal[
        "line_art", "logo", "detailed_logo", "clipart",
        "low_quality_image", "high_quality_image", "technical", "line_drawing",
    ] = "logo"
    smoothing: int = Field(default=-1, ge=-1, le=100)
    detail_level_percent: int = Field(default=0, ge=0, le=100)
    color_mode: Literal["mixed", "cmyk", "rgb", "gray"] = "mixed"
    palette_id: PaletteIdName = "custom"
    color_count: int = Field(default=0, ge=0, le=256)
    remove_background: bool = True
    remove_entire_back_color: bool = False


class CreateContourEffect(ObjectTarget):
    direction: Literal["inside", "outside", "to_center"] = "outside"
    offset_mm: float = Field(gt=0.0, le=500.0)
    steps: int = Field(default=1, ge=1, le=64)
    blend_type: Literal["direct", "rainbow_cw", "rainbow_ccw"] = "direct"
    outline_color: RGBColor | CMYKColor | None = None
    fill_color: RGBColor | CMYKColor | None = None
    fill_color2: RGBColor | CMYKColor | None = None
    spacing_accel: int = Field(default=0, ge=-100, le=100)
    color_accel: int = Field(default=0, ge=-100, le=100)
    end_cap: Literal["butt", "round", "square"] = "square"
    corner_type: Literal[
        "bevel", "offset_bevel", "round", "mitered_bevel",
        "mitered_offset_bevel", "mitered_round",
    ] = "mitered_offset_bevel"
    miter_limit: float = Field(default=0.0, ge=0.0, le=500.0)


class SetLensEffect(ObjectTarget):
    enabled: bool = True
    lens_type: Literal[
        "magnify", "fish_eye", "wireframe", "color_limit", "color_add",
        "invert", "brighten", "tinted_grayscale", "heat_map",
        "transparency", "custom_color_map",
    ] = "transparency"
    rate_or_magnification: float = Field(default=50.0, ge=-100.0, le=1000.0)
    color1: RGBColor | CMYKColor | None = None
    color2: RGBColor | CMYKColor | None = None
    color_map_palette: Literal["direct", "rainbow_cw", "rainbow_ccw"] = "direct"


MODELS = {
    "health": Args, "list_documents": Slice, "inspect_document": Inspect,
    "list_shapes": Inspect, "create_document": Sheet, "create_rectangle": StyledRect,
    "create_text": Text, "save_as": Output, "export_preview": Preview,
    "export_pdf": PDF,
    "create_ellipse": StyledRect, "create_path": StyledPath, "create_shapes_batch": ShapesBatch, "move_shape": Place,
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
    "impose_grid": ExtendedImposeGrid, "sort_named_groups": SortNamedGroups,
}
DIAGNOSTIC_MODELS = {
    "inspect_page_extents": PageExtents, "inspect_layers": LayerScope,
    "inspect_text_flow": TextFlow, "inspect_powerclips": DiagnosticScope,
    "inspect_color_usage": DiagnosticScope, "inspect_bitmap_links": BitmapLinks,
    "inspect_curve_metrics": CurveMetrics, "find_shapes_by_rules": ShapeRules,
}
CDR_EDIT_MODELS = {
    "extract_powerclip_copy": ExtractClip, "reposition_powerclip_content": RepositionClip,
    "fit_text_to_frame": FitFrame, "link_text_frames": LinkFrames,
    "resize_page": ResizePage, "move_page": MovePage,
    "set_layer_state": LayerState, "reorder_layer": ReorderLayer,
}
CURVE_MODELS = {
    "reverse_curve": ReverseCurve, "join_subpaths": JoinSubpaths,
    "reduce_nodes_copy": ReduceNodesCopy, "remove_overlaps_copy": RemoveOverlapsCopy,
    "insert_curve_node": InsertCurveNode, "set_bezier_handles": SetBezierHandles,
    "round_curve_corners": RoundCurveCorners, "create_boundary_copy": CreateBoundaryCopy,
}
GEOMETRY_MODELS = {
    "create_polygon": CreatePolygon, "create_spiral": CreateSpiral,
    "create_grid_boxes": CreateGridBoxes, "create_dimension": CreateDimension,
    "create_connector": CreateConnector, "repeat_shapes": RepeatShapes,
    "set_rotation_center": SetRotationCenter, "create_angled_guide": CreateAngledGuide,
}
TEXT_MODELS = {
    "fit_text_to_path": FitTextToPath, "convert_text_kind": ConvertTextKind,
    "format_text_range": FormatTextRange, "set_paragraph_spacing": SetParagraphSpacing,
    "set_text_frame_alignment": SetTextFrameAlignment, "set_opentype_features": SetOpenTypeFeatures,
    "set_bullets": SetBullets, "set_drop_cap": SetDropCap,
}
COLOR_EFFECT_MODELS = {
    "set_spot_color": SetSpotColor, "set_fountain_transparency": SetFountainTransparency,
    "adjust_color_tone": AdjustColorTone, "resample_bitmap": ResampleBitmap,
    "convert_bitmap_mode": ConvertBitmapMode, "trace_bitmap_copy": TraceBitmapCopy,
    "create_contour_effect": CreateContourEffect, "set_lens_effect": SetLensEffect,
}
class ConvertColors(Args):
    values: list[str] = Field(min_length=1, max_length=300)
    target: Literal["cmyk", "rgb"] = "cmyk"


class ListArrowheads(Slice):
    query: str = Field(default="", max_length=128)


class DiffPage(Target):
    action: Literal["snapshot", "diff"] = "diff"
    update_baseline: bool = True


class DeleteShape(Target):
    shape_ids: list[int] = Field(min_length=1, max_length=200)


class DeleteLayer(Target):
    name: str = Field(min_length=1, max_length=64)


class DeletePage(Target):
    page_index: int = Field(ge=1, le=1000)


class DeleteGuides(Target):
    scope: Literal["all", "horizontal", "vertical", "slanted"] = "all"


class SetLocked(Target):
    shape_ids: list[int] = Field(min_length=1, max_length=200)
    locked: bool


class SelectShapes(Target):
    action: Literal["get", "set", "clear", "all"] = "get"
    shape_ids: list[int] | None = Field(default=None, max_length=200)


class ZoomView(Target):
    target: Literal["page", "all_objects", "selection", "percent"] = "page"
    percent: float | None = Field(default=None, gt=1, le=10000)


class ReplaceText(Target):
    find: str = Field(min_length=1, max_length=500)
    replacement: str = Field(max_length=50000)
    all_pages: bool = False
    case_sensitive: bool = True


class CopyToPage(Target):
    shape_ids: list[int] = Field(min_length=1, max_length=200)
    from_page: int = Field(ge=1, le=1000)
    to_page: int = Field(ge=1, le=1000)
    to_layer: str | None = Field(default=None, min_length=1, max_length=64)


class SetOutlineArrow(Target):
    shape_id: int = Field(ge=1, le=2147483647)
    start_arrow: str | int | None = None
    end_arrow: str | int | None = None


class CopyProperties(Target):
    source_id: int = Field(ge=1, le=2147483647)
    target_ids: list[int] = Field(min_length=1, max_length=200)
    fill: bool = True
    outline: bool = True
    text: bool = False


class PlaceTextInside(Target):
    text_id: int = Field(ge=1, le=2147483647)
    container_id: int = Field(ge=1, le=2147483647)


class CloneShape(Target):
    shape_id: int = Field(ge=1, le=2147483647)
    offset_x_mm: float = Field(default=10.0, ge=-2000, le=2000)
    offset_y_mm: float = Field(default=0.0, ge=-2000, le=2000)


class ExtrudeShape(Target):
    shape_id: int = Field(ge=1, le=2147483647)
    extrude_type: Literal["small_back", "small_front", "big_back", "big_front", "back_parallel", "front_parallel"] = "small_back"
    depth: float = Field(default=20.0, gt=0, le=100)
    vp_x_mm: float = Field(default=120.0, ge=-2000, le=4000)
    vp_y_mm: float = Field(default=20.0, ge=-2000, le=4000)
    bevel_depth_mm: float = Field(default=0.0, ge=0, le=50)


class DistortShape(Target):
    shape_id: int = Field(ge=1, le=2147483647)
    distort_type: Literal["push_pull", "twister", "zipper"] = "push_pull"
    amplitude: int = Field(default=20, ge=-100, le=100)
    angle_deg: float = Field(default=60.0, ge=-3600, le=3600)
    frequency: int = Field(default=6, ge=1, le=100)


class ClearEffect(Target):
    shape_id: int = Field(ge=1, le=2147483647)
    effect: Literal[
        "all", "blend", "extrude", "envelope", "text_on_path", "control_path",
        "drop_shadow", "contour", "distortion", "perspective", "lens",
        "custom_effect", "inner_shadow",
    ] = "all"
    separate: bool = False


OBJECT_OPS_MODELS = {
    "convert_colors": ConvertColors,
    "list_arrowheads": ListArrowheads,
    "diff_page": DiffPage,
    "delete_shape": DeleteShape,
    "delete_layer": DeleteLayer,
    "delete_page": DeletePage,
    "delete_guides": DeleteGuides,
    "set_locked": SetLocked,
    "select_shapes": SelectShapes,
    "zoom_view": ZoomView,
    "replace_text": ReplaceText,
    "copy_to_page": CopyToPage,
    "set_outline_arrow": SetOutlineArrow,
    "copy_properties": CopyProperties,
    "place_text_inside": PlaceTextInside,
    "clone_shape": CloneShape,
    "extrude_shape": ExtrudeShape,
    "distort_shape": DistortShape,
    "clear_effect": ClearEffect,
}
ADVANCED.update(CDR_EDIT_MODELS)
ADVANCED.update(CURVE_MODELS)
ADVANCED.update(GEOMETRY_MODELS)
ADVANCED.update(TEXT_MODELS)
ADVANCED.update(COLOR_EFFECT_MODELS)
ADVANCED.update(DIAGNOSTIC_MODELS)
ADVANCED.update(OBJECT_OPS_MODELS)
MODELS.update(ADVANCED)
READ = {"health", "list_documents", "inspect_document", "list_shapes", "inspect_owned_shape"}
READ.update({"document_tree", "list_assets", "list_fonts", "inspect_nodes", "preflight_document"})


READ.update(DIAGNOSTIC_MODELS)
READ.update({"convert_colors", "list_arrowheads", "diff_page"})


def validate(op, args, write):
    if not isinstance(op, str) or op not in MODELS:
        raise Fault("UNKNOWN_OPERATION", "Unknown operation.")
    if op not in READ and not write:
        raise Fault("READ_ONLY", "Restart the local process with --allow-test-write.")
    if op == "create_shapes_batch":
        import json
        try:
            size = len(json.dumps(args, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except (ValueError, TypeError, RecursionError):
            raise Fault("INVALID", "Invalid batch JSON.") from None
        if size > BATCH_BYTES:
            raise Fault("LIMIT", "Batch exceeds 10 MiB.")
    try:
        return MODELS[op].model_validate(args)
    except ValidationError as e:
        if op == "create_shapes_batch":
            loc = e.errors(include_input=False, include_context=False)[0]["loc"]
            index = loc[1] if len(loc) > 1 and loc[0] == "shapes" and isinstance(loc[1], int) else None
            where = f" at shapes[{index}]" if index is not None else ""
            raise Fault("INVALID", "Invalid batch arguments" + where + "; no objects created.") from None
        fields = [err["loc"][0] for err in e.errors() if err["loc"] and err["loc"][0] in MODELS[op].model_fields]
        raise Fault("INVALID", "Invalid arguments" + (": " + ", ".join(fields) if fields else ".")) from None
