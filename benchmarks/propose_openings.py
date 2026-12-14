"""标出受保护对象阻隔的通路瓶颈，供确认；不分类墙体、不拆改或另建放宽输入。"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

from shapely.geometry import box, mapping
from shapely.ops import nearest_points

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"server"/"src"))
from layout_core.model import Floor, Layout, parts
from layout_core.refinement import pockets
from layout_core.validation import validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-count", type=int, default=4)
    args = parser.parse_args()
    floor = Floor.read(args.input)
    result = json.loads(args.result.read_text())
    if result.get("case_digest") != floor.digest:
        raise ValueError("图纸指纹不一致")
    layout = Layout.from_dict(result["layout"])
    if not validate(floor, layout)["passed"]:
        raise ValueError("源布局未通过几何验收")
    source = Path(floor.source["path"])
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    if before != floor.source["sha256"]:
        raise ValueError("源 DXF 已变化，请重新导入")
    radius = floor.rules.corridor_width/2
    regions = parts(floor.available.buffer(-radius, join_style=2))
    main_region = max(regions, key=lambda p: p.intersection(layout.centerlines.buffer(.02)).area)
    candidates, seen = [], set()
    for pocket in pockets(floor, layout):
        if len(candidates) >= args.max_count:
            break
        if pocket.area < 8:
            continue
        point = pocket.representative_point()
        region = next((p for p in regions if p.covers(point)), None)
        if region is None or region.equals(main_region):
            continue
        a, b = nearest_points(region, main_region)
        # 本工具先标出近距离、正交的单个瓶颈。斜向或远距离连接另作方案。
        dx, dy = abs(a.x-b.x), abs(a.y-b.y)
        if a.distance(b) > radius*2+1 or min(dx, dy) > 1e-5:
            continue
        width = floor.rules.corridor_width+.2
        if dx > dy:
            mask = box(min(a.x,b.x)-radius, a.y-width/2,
                       max(a.x,b.x)+radius, a.y+width/2)
        else:
            mask = box(a.x-width/2, min(a.y,b.y)-radius,
                       a.x+width/2, max(a.y,b.y)+radius)
        mask = mask.intersection(floor.boundary)
        fixed = mask.intersection(floor.fixed)
        if fixed.is_empty or fixed.area < 1e-6:
            continue
        # 已单列的柱、公区始终排除，其他对象的结构属性一律待确认。
        if mask.intersection(floor.columns.union(floor.public)).area > 1e-7:
            continue
        key = tuple(round(v, 2) for v in mask.bounds)
        if key in seen:
            continue
        seen.add(key)
        origin = floor.source["origin"]
        scale = 1000/floor.source["scale"]
        x, y, xx, yy = mask.bounds
        candidates.append(dict(id=f"A{len(candidates)+1:02d}", status="待确认",
                               confirmed_non_load_bearing=False, can_apply=False,
                               mask=mapping(mask), affected_fixed=mapping(fixed),
                               opening_width_m=width,
                               affected_fixed_area_m2=fixed.area,
                               disconnected_navigation_region_m2=region.area,
                               pocket_core_m2=pocket.area,
                               native_bounds=[origin[0]+x*scale,origin[1]+y*scale,
                                              origin[0]+xx*scale,origin[1]+yy*scale],
                               note="红框仅标核验范围。须确认框内实际对象及非承重属性，不能仅凭图层、线宽或几何认定可拆。"))
    report = dict(version=1, unit="m", case_digest=floor.digest,
                  source_sha256=before, source_layout=str(args.result.resolve()),
                  status="proposed_only", applied=False, candidates=candidates,
                  method="在已保护几何的净宽收缩分量中寻找近距离瓶颈；没有执行 DXF 编辑或约束放宽",
                  unresolved=["各范围内墙体的结构属性及实际对象",
                              "拆改是否涉及防火分隔、楼梯、电梯或其他必须保留的对象",
                              "实际安全出口与完整疏散条件"])
    if hashlib.sha256(source.read_bytes()).hexdigest() != before:
        raise RuntimeError("源文件在核验中发生变化")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(dict(output=str(args.output.resolve()), count=len(candidates),
                          applied=False, source_unchanged=True), ensure_ascii=False))


if __name__ == "__main__":
    main()
