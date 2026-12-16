"""HTTP DTO/VO；不将内部文件路径和求解器对象返回客户端。"""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, SecretStr


T = TypeVar("T")


class ResultVO(BaseModel, Generic[T]):
    code: str = "200"
    message: str = "成功"
    data: T


class PointDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    x: float
    y: float


class ReviewDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    revision_id: str
    auto_boundary: bool = False
    millimeters_per_unit: float | None = Field(default=None, gt=0, le=1000000)
    boundary_source: list[PointDTO] | None = Field(default=None, min_length=3, max_length=5000)
    exclusions_source: list[list[PointDTO]] | None = Field(default=None, max_length=100)
    exits_source: list[PointDTO] | None = Field(default=None, max_length=50)
    # 兼容仍发送旧勾选字段的客户端。
    confirm_geometry: Literal[True] | None = None


class RulesDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    area_per_bed: float = Field(default=4, ge=3, le=30)
    bed_width: float = Field(default=1, ge=.8, le=2)
    bed_length: float = Field(default=2, ge=1.8, le=2.4)
    bed_access: float = Field(default=.6, ge=.5, le=1.5)
    corridor_width: float = Field(default=1.4, ge=1.2, le=4)
    door_width: float = Field(default=.8, ge=.7, le=1.6)
    partition: float = Field(default=.1, ge=.08, le=.4)
    corridor_wall: float = Field(default=.15, ge=.08, le=.4)
    require_loop: bool = False
    single_fraction_min: float = Field(default=0, ge=0, le=1)
    single_fraction_max: float = Field(default=1, ge=0, le=1)
    allow_residual_triples: bool = True


class RulesUpdateDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision_id: str
    rules: RulesDTO


class MarkSelectionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result_id: str
    scope: Literal["single", "all", "subset"] = "single"
    mark_id: str | None = None
    numbers: list[int] = Field(default_factory=list)


class JobDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    revision_id: str
    mode: Literal["solve", "refine"] = "solve"
    seconds: float = Field(default=120, ge=20, le=600)
    seed: int = Field(default=0, ge=0, le=2147483647)
    use_best: bool = True
    waste_mark: MarkSelectionDTO | None = None


class DemolitionPreviewDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    revision_id: str
    polygon: list[PointDTO] = Field(min_length=3, max_length=5000)


class DemolitionPreviewVO(BaseModel):
    preview_id: str
    lines: list[list[tuple[float, float]]]


class DrawingEditDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    revision_id: str
    action: Literal["draw_public", "demolish", "mark_exit", "remove_exit", "erase", "undo"]
    unit: Literal["m"] = "m"
    kind: Literal["lobby", "reception", "toilet", "forbidden"] | None = None
    confirm_non_load_bearing: Literal[True] | None = None
    preview_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    confirm_actual_exit: Literal[True] | None = None
    point: PointDTO | None = None
    polygon: list[PointDTO] | None = Field(default=None, min_length=3, max_length=5000)
    target_type: Literal["public", "room", "source", "remnant"] | None = None
    target_id: str | None = Field(default=None, max_length=120)
    include_source: bool = True
    include_rooms: bool = True


ChatMode = Literal["auto", "normal", "deep"]
ReasoningEffort = Literal["none", "low", "medium", "high", "xhigh"]


class ModelSettingsDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(min_length=8,max_length=2048)
    model: str = Field(min_length=1,max_length=200)
    api_key: SecretStr | None = None
    clear_api_key: bool = False
    reasoning_effort: ReasoningEffort = "none"
    deep_model: str = Field(default="", max_length=200)
    deep_reasoning_effort: ReasoningEffort = "high"
    default_mode: ChatMode = "normal"
    timeout_seconds: int = Field(default=180,ge=10,le=180)
    max_tokens: int = Field(default=8192,ge=512,le=32768)


class ModelSettingsVO(BaseModel):
    base_url: str
    model: str
    has_api_key: bool
    configured: bool
    reasoning_effort: ReasoningEffort
    deep_model: str
    deep_reasoning_effort: ReasoningEffort
    default_mode: ChatMode
    timeout_seconds: int
    max_tokens: int
    source: str


class WasteMarkDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    action: Literal["add", "remove"]
    bounds: tuple[float, float, float, float] | None = None
    mark_id: str | None = None


class ChatMessageDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1,max_length=12000)
    mode: ChatMode | None = None
    reference_check: bool = False
    waste_mark: MarkSelectionDTO | None = None


class CanvasDecisionDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decision: Literal["apply", "cancel"]
    merge_beds: int | None = Field(default=None, ge=1, le=3)
    confirm_non_load_bearing: bool = False
    confirm_actual_exit: bool = False


class ChatRunVO(BaseModel):
    id: str
    project_id: str
    status: Literal["running","completed","failed","canceled","interrupted"]
    message: str
    content: str
    events: list[dict]
    model: str
    mode: ChatMode = "normal"
    resolved_mode: Literal["normal", "deep"] = "normal"
    read_only: bool = False
    created_at: str
    finished_at: str | None = None
    error: str | None = None


class ChatHistoryVO(BaseModel):
    messages: list[dict]
    active_run_id: str | None = None


class ProjectVO(BaseModel):
    id: str
    revision_id: str
    name: str
    filename: str
    source_sha256: str
    status: Literal["needs_review", "ready"]
    created_at: str
    updated_at: str
    unit_confirmed: bool
    geometry_confirmed: bool
    known_exits: int
    findings: list[str]
    latest_result_id: str | None = None
    active_job_id: str | None = None
    has_layout: bool = False
    reference: bool = False
    can_undo: bool = False


class MetricsVO(BaseModel):
    rooms: int
    beds: int
    room_mix: dict[str, int]
    bed_layouts: dict[str, int] = Field(default_factory=dict)
    upper_beds: int = 0
    desk_count: int = 0
    loft_beds: int = 0
    boundary_m2: float
    fixed_m2: float
    public_m2: float
    forbidden_m2: float = 0
    available_m2: float
    net_room_m2: float
    room_wall_m2: float
    door_m2: float
    corridor_m2: float
    leftover_m2: float
    net_utilization: float
    gross_net_utilization: float
    ledger_error_m2: float
    leftover_components: int
    small_leftover_m2: float


class JobVO(BaseModel):
    id: str
    project_id: str
    revision_id: str
    mode: str
    status: Literal["queued", "running", "completed", "canceled", "timed_out", "failed", "unknown"]
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    elapsed_seconds: float = 0
    budget_seconds: float
    stage: str
    events: list[dict] = Field(default_factory=list)
    error: str | None = None
    metrics: MetricsVO | None = None
    validation: dict | None = None
    result_id: str | None = None
    mark_numbers: list[int] = Field(default_factory=list)
    marked_changes: list[dict] = Field(default_factory=list)
    baseline_result_id: str | None = None
    baseline_beds: int | None = None
    retained_previous: bool = False


class SceneVO(BaseModel):
    project_id: str
    revision_id: str
    bounds: list[float]
    frame: dict
    layers: list[dict]
    entities: list[dict]
    boundary_candidates: list[dict]
    floor: dict | None
    findings: list[str]


class LayoutVO(BaseModel):
    project_id: str
    revision_id: str
    result_id: str
    reference: bool
    metrics: MetricsVO
    validation: dict
    layout: dict
    waste_marks: list[dict] = Field(default_factory=list)
    seconds: float
    budget_seconds: float
    case_digest: str


class ExampleVO(BaseModel):
    id: str
    name: str
    filename: str
    beds: int
    note: str


class CapabilitiesVO(BaseModel):
    version: str = "0.2.0"
    architecture: str = "C/S"
    tools: list[str]
    agent_enabled: bool = False
    complete_fire_review: bool = False
