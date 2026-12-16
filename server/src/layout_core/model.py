"""以米为单位的输入合同；不读取旧引擎、配置缓存或模型服务。"""

from dataclasses import asdict, dataclass, field
from functools import cached_property
import hashlib
import json
import math
from pathlib import Path
import re

from shapely.geometry import box, mapping, shape

from .room_shape import preference_cost


def parts(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [p for g in getattr(geometry, "geoms", ()) for p in parts(g)]


@dataclass(frozen=True)
class Rules:
    area_per_bed: float = 4.0
    bed_width: float = 1.0
    bed_length: float = 2.0
    bed_access: float = 0.6
    corridor_width: float = 1.4
    door_width: float = 0.8
    partition: float = 0.1
    corridor_wall: float = 0.15
    require_loop: bool = False
    single_fraction_min: float = 0.0
    single_fraction_max: float = 1.0
    allow_residual_triples: bool = True

    def __post_init__(self):
        for name in ("area_per_bed", "bed_width", "bed_length", "bed_access",
                     "corridor_width", "door_width", "partition", "corridor_wall"):
            v = getattr(self, name)
            if isinstance(v, bool) or not math.isfinite(v) or v <= 0:
                raise ValueError(f"规则 {name} 必须为有限正数")
        if not 0 <= self.single_fraction_min <= self.single_fraction_max <= 1:
            raise ValueError("单人房比例范围无效")


@dataclass(frozen=True)
class Floor:
    name: str
    boundary: object
    fixed: object
    columns: object
    public: object
    rules: Rules
    source: dict = field(default_factory=dict)
    exits: list = field(default_factory=list)
    provenance: dict = field(default_factory=dict)

    @cached_property
    def obstacles(self):
        return self.fixed.union(self.columns)

    @cached_property
    def available(self):
        return self.boundary.difference(self.obstacles.union(self.public))

    @cached_property
    def exit_markers(self):
        """出口坐标是几何合同，标记记录保留人工确认来源；旧输入不伪造确认。"""
        if not isinstance(self.exits, (list, tuple)) or len(self.exits) > 50:
            raise ValueError("出口须为最多50个二维坐标")
        points = []
        for point in self.exits:
            if (not isinstance(point, (list, tuple)) or len(point) != 2 or
                    any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                        not math.isfinite(v) for v in point)):
                raise ValueError("出口须为有限的二维米制坐标")
            points.append(list(point))
        if len({tuple(p) for p in points}) != len(points):
            raise ValueError("出口坐标不能重复")
        records = self.provenance.get("exit_markers")
        if records is None:
            return [dict(id=f"E{i+1:02d}", point=p, confirmed_actual_exit=False,
                         origin="既有标准输入") for i, p in enumerate(points)]
        if not isinstance(records, list) or len(records) != len(points):
            raise ValueError("出口标记记录与坐标数量不一致")
        ids = set()
        for record, point in zip(records, points):
            if (not isinstance(record, dict) or not isinstance(record.get("id"), str) or
                    not re.fullmatch(r"E[0-9]{2,6}", record["id"]) or record["id"] in ids or
                    record.get("point") != point or
                    not isinstance(record.get("confirmed_actual_exit"), bool)):
                raise ValueError("出口标记编号、坐标或确认记录无效")
            ids.add(record["id"])
        return [dict(record, point=list(record["point"])) for record in records]

    @cached_property
    def demolition(self):
        from .demolition import confirmed
        return confirmed(self)

    @property
    def digest(self):
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True).encode()).hexdigest()

    def to_dict(self):
        return dict(version=1, unit="m", name=self.name, boundary=mapping(self.boundary),
                    fixed=mapping(self.fixed), columns=mapping(self.columns),
                    public=mapping(self.public), rules=asdict(self.rules),
                    source=self.source, exits=self.exits, provenance=self.provenance)

    @classmethod
    def from_dict(cls, data):
        if data.get("version") != 1 or data.get("unit") != "m":
            raise ValueError("输入须为版本1、单位米的标准化图纸")
        g = {k: shape(data[k]) for k in ("boundary", "fixed", "columns", "public")}
        if g["boundary"].is_empty or not all(v.is_valid for v in g.values()):
            raise ValueError("输入包含空边界或无效多边形，不能静默修复")
        if any(not v.is_empty and v.geom_type not in ("Polygon", "MultiPolygon") for v in g.values()):
            raise ValueError("标准输入只接受面几何；混合维度必须由离线适配器明确处理并记录")
        for name in ("fixed", "columns", "public"):
            if g[name].difference(g["boundary"]).area > 1e-6:
                raise ValueError(f"{name} 超出已确认边界")
        result = cls(data["name"], **g, rules=Rules(**data["rules"]),
                     source=data.get("source", {}), exits=data.get("exits", []),
                     provenance=data.get("provenance", {}))
        result.exit_markers
        result.demolition
        return result

    @classmethod
    def read(cls, path):
        return cls.from_dict(json.loads(Path(path).read_text()))


@dataclass(frozen=True)
class Desk:
    """按床序绑定。side 是座位所在的方向，架空时桌面仅能位于本床投影内。"""
    x: float
    y: float
    side: str
    loft: bool = False

    @property
    def normal(self):
        return {"N": (0, 1), "S": (0, -1), "E": (1, 0), "W": (-1, 0)}[self.side]

    def rectangle(self, width, depth, offset=0.):
        nx, ny = self.normal
        dx, dy = (width/2, depth/2) if ny else (depth/2, width/2)
        x, y = self.x + nx * offset, self.y + ny * offset
        return box(x-dx, y-dy, x+dx, y+dy)

    @cached_property
    def top(self):
        return self.rectangle(DESK_WIDTH, DESK_DEPTH)

    @cached_property
    def chair(self):
        return self.rectangle(.36, .36, .33 if self.loft else .025)

    def clearance(self, access):
        return self.rectangle(access, access, (access+DESK_DEPTH)/2)


DESK_WIDTH = .80
DESK_DEPTH = .45
DESK_HEIGHT = .74
LOFT_HEIGHT = 1.55


@dataclass
class Room:
    envelope: object
    net: object
    door: object
    beds: list
    front: str
    id: str = ""
    bed_layout: str = "flat"
    bed_levels: list[int] | None = None
    desks: tuple[Desk, ...] | None = None

    @property
    def levels(self):
        # 旧版没有层位字段，不能仅凭两块投影重合推断为上下铺。
        return self.bed_levels if self.bed_levels is not None else [1] * len(self.beds)

    @property
    def count(self):
        return len(self.beds)

    @cached_property
    def shape_cost(self):
        return preference_cost(self)

    def to_dict(self):
        return dict(id=self.id, front=self.front, count=self.count,
                    **({"desks": [asdict(d) for d in self.desks]} if self.desks is not None else {}),
                    bed_layout=self.bed_layout, bed_levels=self.levels,
                    envelope=mapping(self.envelope), net=mapping(self.net),
                    door=mapping(self.door), beds=[mapping(b) for b in self.beds])

    @classmethod
    def from_dict(cls, value):
        return cls(envelope=shape(value["envelope"]), net=shape(value["net"]),
                   door=shape(value["door"]), beds=[shape(b) for b in value["beds"]],
                   front=value["front"], id=value.get("id", ""),
                   bed_layout=value.get("bed_layout", "flat"), bed_levels=value.get("bed_levels"),
                   desks=tuple(Desk(**d) for d in value["desks"]) if "desks" in value else None)


@dataclass
class Layout:
    rooms: list
    corridor: object
    centerlines: object
    diagnostics: dict = field(default_factory=dict)

    def to_dict(self):
        return dict(rooms=[r.to_dict() for r in self.rooms], corridor=mapping(self.corridor),
                    centerlines=mapping(self.centerlines), diagnostics=self.diagnostics)

    @classmethod
    def from_dict(cls, data):
        return cls([Room.from_dict(r) for r in data["rooms"]], shape(data["corridor"]),
                   shape(data["centerlines"]), data.get("diagnostics", {}))
