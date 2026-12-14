"""按源图对象抹除，更新相邻闭合空间和占用，保留未选对象的重叠部分。"""

from collections import defaultdict

from shapely import set_precision, union_all
from shapely.geometry import LineString, mapping, shape
from shapely.ops import polygonize, unary_union

from layout_core.model import Floor, parts
from layout_core.validation import lines
from .drawing import analyze, entity_obstacle


def _adjacent_space(boundary, remaining, removed, obstacles):
    # CAD 坐标换算后重合端点可能有浮点尾差。只对构面线网作微米级对齐。
    grid = 1e-6
    near = removed.buffer(.1)
    if not near.intersects(boundary.boundary):
        return boundary
    border = set_precision(boundary.boundary, grid)
    edges = list(lines(border))
    for entity in remaining:
        points = entity.get("points")
        if entity["role"] not in ("boundary", "column", "wall", "fixed") or not points:
            continue
        edge = LineString(points + points[:1] if entity.get("closed") else points)
        if not boundary.contains(edge) or edge.intersects(boundary.boundary):
            edges.append(edge)
    # 仅合并原边界外、与本次抹除处有真实开口、其余外轮廓可闭合的面。
    # 无法闭合时不向空白画布扩张，保留上一次的有效排房轮廓。
    openings = border.intersection(near).difference(obstacles)
    if openings.length < .01:
        return boundary
    adjacent = []
    for face in polygonize(union_all(edges, grid_size=grid)):
        if boundary.contains(face.representative_point()) or face.buffer(-.05).is_empty:
            continue
        if face.boundary.intersection(openings).length < .01:
            continue
        if face.difference(obstacles).is_empty:
            continue
        adjacent.append(face)
    if not adjacent:
        return boundary
    merged = union_all([boundary, *adjacent], grid_size=grid)
    return set_precision(merged, 0)


def _occupancy(entities, selected, exclusions):
    keep, remove = defaultdict(list), defaultdict(list)
    for entity in entities:
        obstacle = entity_obstacle(entity)
        if obstacle is None:
            continue
        key = "columns" if entity["role"] == "column" else "fixed"
        target = remove if entity["source_handle"] in selected else keep
        target[key].append(obstacle)
    keep["fixed"].extend(shape(v) for v in exclusions)
    return tuple({k: unary_union(group[k]) for k in ("fixed", "columns")} for group in (keep, remove))


def _updated(previous, kept, removed, added):
    # 不能从合并后的占用里直接扣一块矩形，别的对象可能同址或相交。
    kept_area = previous.difference(removed.difference(kept))
    return unary_union([kept_area, *parts(kept.intersection(added))])


def erase_sources(floor, scene, value, selected, operation):
    provenance = value["provenance"]
    previous = provenance.get("source_erasure", {})
    erased = set(previous.get("handles", []))
    handles = sorted(erased | selected)
    if len(handles) > 10000:
        raise ValueError("底图累计抹除超过一万个对象，无法导出副本")
    record = dict(version=2, source_sha256=floor.source["sha256"], handles=handles,
                  direct_handles=sorted(set(previous.get("direct_handles", [])) | selected),
                  confirmation="用户通过画布直接抹除所选底图对象，可撤销，原始 DXF 保留")
    provenance["source_erasure"] = record
    original = scene["entities"]
    remaining = [e for e in original if e["source_handle"] not in selected]
    scene["entities"] = remaining
    scene["boundary_candidates"] = [c for c in scene.get("boundary_candidates", [])
                                    if c.get("source_handle") not in selected]
    if not any(e["source_handle"] in selected and e["role"] != "ignore" for e in original):
        return None

    # 有拆隔墙记录时先在其关联的完整底图上抹除，再重放已确认的裁切。
    approval = floor.demolition
    base = floor
    if approval:
        base = Floor.read(approval["base_input"])
        source = analyze(floor.source["path"], floor=base)
        original = [e for e in source["entities"] if e["source_handle"] not in erased]
    keep, remove = _occupancy(original, selected, provenance.get("exclusions", []))
    touched = remove["fixed"].union(remove["columns"])
    for e in original:
        if e["source_handle"] in selected and e["role"] == "boundary" and e.get("points"):
            touched = touched.union(LineString(e["points"]))
    boundary = _adjacent_space(floor.boundary, remaining, touched, keep["fixed"].union(keep["columns"]))
    added = boundary.difference(floor.boundary)
    fixed = _updated(base.fixed, keep["fixed"], remove["fixed"], added)
    columns = _updated(base.columns, keep["columns"], remove["columns"], added)
    value.update(boundary=mapping(boundary), fixed=mapping(fixed), columns=mapping(columns))
    operation["added_boundary_m2"] = added.area
    if not approval:
        return None
    edited = base.to_dict()
    edited.update(boundary=value["boundary"], fixed=value["fixed"], columns=value["columns"])
    edited["provenance"]["source_erasure"] = record
    cut = fixed.difference(approval["effective_geometry"])
    value["fixed"] = mapping(cut)
    provenance["demolition"]["removed_fixed"] = mapping(fixed.difference(cut))
    return edited
