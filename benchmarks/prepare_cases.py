"""仅此离线适配器复用旧项目的图纸识别；新引擎只消费标准输入。"""

import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-loop", action="store_true", help="额外的严格闭环对照，不作为消防规则")
    args = parser.parse_args()
    sys.path.insert(0, str(args.legacy))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
    from layout_ai.infrastructure.cad.workspace import prepare
    from layout_ai.domain.room_geometry import FloorProblem
    from shapely.affinity import scale
    from shapely import make_valid
    from shapely.ops import unary_union
    from shapely.validation import explain_validity
    from layout_core.model import Floor, Rules, parts

    original = json.loads(args.project.read_text())
    source = Path(original["source"])
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    data = prepare(str(source), original["config"])
    problem = FloorProblem.from_data(data)
    convert = lambda g: scale(g, xfact=0.001, yfact=0.001, origin=(0, 0))
    p = problem.params
    rules = Rules(area_per_bed=p["minAreaPerPerson"], bed_access=p["bedAccess"] / 1000,
                  corridor_width=p["corridor"] / 1000, door_width=p["door"] / 1000,
                  partition=p["partition"] / 1000, corridor_wall=p["corridorWall"] / 1000,
                  bed_width=0.98 if p["bedType"] == "mattress" else 1,
                  bed_length=1.88 if p["bedType"] == "mattress" else 2,
                  require_loop=args.require_loop or bool(p.get("requireCorridorLoop", False)))
    tracked = sorted(args.legacy.glob("layout_ai/**/*.py"))
    code_hash = hashlib.sha256()
    for f in tracked:
        code_hash.update(str(f.relative_to(args.legacy)).encode())
        code_hash.update(f.read_bytes())
    repairs = []
    def normalized(name, geometry):
        result = convert(geometry)
        if not result.is_valid:
            repaired = unary_union(parts(make_valid(result)))
            delta = repaired.area - result.area
            if abs(delta) > 1e-6:
                raise ValueError(f"{name} 几何修复改变面积 {delta} ㎡，需要人工确认")
            repairs.append(dict(geometry=name, reason=explain_validity(result),
                                area_delta_m2=delta, method="GEOS make_valid，仅保留面"))
            result = repaired
        if not result.is_empty and result.geom_type not in ("Polygon", "MultiPolygon"):
            def lower_dimensions(g):
                if g.geom_type in ("LineString", "LinearRing", "Point"):
                    return [g]
                return [v for child in getattr(g,"geoms",()) for v in lower_dimensions(child)]
            lower = lower_dimensions(result)
            boundary_band = convert(problem.boundary).boundary.buffer(1e-7)
            if any(g.difference(boundary_band).length > 1e-7 or
                   (g.geom_type=="Point" and not boundary_band.covers(g)) for g in lower):
                raise ValueError(f"{name} 含内部线点几何，需要先确认语义，不能作为零面积对象自动丢弃")
            areal = unary_union(parts(result))
            delta = areal.area-result.area
            if abs(delta) > 1e-7:
                raise ValueError(f"{name} 去除边界零面积分量改变面积，需要核对")
            repairs.append(dict(geometry=name, reason="相交结果包含与外边界重合的零面积线点",
                                area_delta_m2=delta,
                                discarded_boundary_line_length_m=sum(g.length for g in lower),
                                method="显式保留面分量；边界上的零面积线点不作为结构面积"))
            result = areal
        return result
    floor = Floor(source.stem, normalized("boundary", problem.boundary),
                  normalized("fixed", problem.fixed), normalized("columns", problem.columns),
                  normalized("public", problem.public_mask), rules,
                  source=dict(path=str(source), sha256=source_hash, scale=data["scale"],
                              origin=data["analysis"]["origin"]),
                  exits=[(x / 1000, y / 1000) for x, y in problem.entries],
                  provenance=dict(project=str(args.project.resolve()),
                                  project_sha256=hashlib.sha256(args.project.read_bytes()).hexdigest(),
                                  legacy_code_sha256=code_hash.hexdigest(),
                                  extraction="旧项目只读 DXF 识别；未复用任何排房候选或布局算法",
                                  legacy_params=p,
                                  geometry_repairs=repairs,
                                  comparison_policy="双方自由单/双比例；沿用原配置的闭环开关；无缓存；相同床、净面积、墙厚与通路",
                                  unverified=["实际安全出口及疏散距离", "规范适用性及消防审查", "公共配套需求"] ))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(floor.to_dict(), ensure_ascii=False, indent=2))
    if source_hash != hashlib.sha256(source.read_bytes()).hexdigest():
        raise RuntimeError("读取期间源图发生变化")
    print(json.dumps(dict(name=floor.name, input=str(args.output), area=floor.boundary.area,
                          fixed=floor.fixed.area, columns=floor.columns.area,
                          exits=len(floor.exits), digest=floor.digest), ensure_ascii=False))


if __name__ == "__main__":
    main()
