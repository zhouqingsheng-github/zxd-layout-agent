"""按源图对象抹除，更新相邻闭合空间和占用，保留未选对象的重叠部分。"""

from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
from pathlib import Path
import re

from shapely import set_precision, union_all
from shapely.geometry import LineString, Point, Polygon, mapping, shape
from shapely.ops import polygonize, unary_union

from layout_core.model import Floor, parts
from layout_core.validation import lines
from .drawing import analyze, entity_obstacle


def _opening_line(entity):
    return (entity["role"] == "wall" and entity.get("points")
            and re.search(r"WINDOW|DOOR|门|窗", entity["layer"], re.I))


def _opening_trace(entities, handles):
    # 仅容忍 CAD 转米和构面时的微米级误差，不以包围框替代真实轮廓。
    return unary_union([LineString(e["points"]) for e in entities
                        if e["source_handle"] in handles and _opening_line(e)]).buffer(2e-6)


@lru_cache(maxsize=4)
def _original_openings(path, digest, scale, origin):
    # 历史版本仅保存了抹除编号。按原图指纹和坐标系缓存门窗线，避免每次刷新重读整个 DXF。
    if hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest:
        return ()
    source = analyze(path, millimeters_per_unit=scale, origin=list(origin))
    return tuple(e for e in source["entities"] if _opening_line(e))


def _erased_trace(floor):
    record = floor.provenance.get("source_erasure", {})
    source = floor.source
    if not record.get("handles") or record.get("source_sha256") != source.get("sha256"):
        return Polygon()
    entities = _original_openings(source["path"], source["sha256"], source["scale"], tuple(source["origin"]))
    return _opening_trace(entities, set(record["handles"]))


def erasure_guides(floor, entities):
    """同一份可选几何供画布预览和服务端命中使用，不接收客户端指定的补面。"""
    counts = Counter(e["source_handle"] for e in entities)
    tips = {}
    for entity in entities:
        handle = entity["source_handle"]
        if counts[handle] != 1 or entity["type"] != "LINE" or not _opening_line(entity):
            continue
        segment = LineString(entity["points"])
        if segment.length > 1:
            continue
        # 仅放宽一端埋在边界外的独立短门窗线。整块门、长线、墙和柱仍须完整框入。
        inside = [p for p in entity["points"] if floor.boundary.distance(Point(p)) <= 1e-6]
        if len(inside) == 1:
            tips[handle] = inside[0]

    remnants = []
    holes = [Polygon(r) for p in parts(floor.boundary) for r in p.interiors
             if Polygon(r).buffer(-.05).is_empty]
    if holes:
        trace = _erased_trace(floor)
        for hole in holes:
            if trace.covers(hole.boundary):
                remnants.append(dict(id=str(len(remnants)), geometry=mapping(hole)))
    return dict(tips=tips, remnants=remnants)


def _adjacent_space(boundary, remaining, removed, obstacles, opening_trace=None):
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
        if boundary.contains(face.representative_point()):
            continue
        if face.boundary.intersection(openings).length < .01:
            continue
        if face.difference(obstacles).is_empty:
            continue
        if face.buffer(-.05).is_empty:
            # 门扇留下的细孔、窗线留下的窄凹口也可恢复。仅一条外墙擦边不构成依据。
            if opening_trace is None or face.boundary.intersection(opening_trace).length <= face.length / 2 + grid:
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
    # 边界量化后可能产生宽度接近浮点误差的碎面，不能带进下一次碰撞计算。
    extra = [p for p in parts(kept.intersection(added)) if p.area > 1e-10]
    if removed.is_empty and not extra:
        return previous
    kept_area = previous.difference(removed.difference(kept))
    return unary_union([p for p in parts(kept_area) if p.area > 1e-12] + extra)


def erase_sources(floor, scene, value, selected, operation, remnants=()):
    provenance = value["provenance"]
    previous = provenance.get("source_erasure", {})
    erased = set(previous.get("handles", []))
    handles = sorted(erased | selected)
    if len(handles) > 10000:
        raise ValueError("底图累计抹除超过一万个对象，无法导出副本")
    record = previous
    if selected:
        record = dict(version=2, source_sha256=floor.source["sha256"], handles=handles,
                      direct_handles=sorted(set(previous.get("direct_handles", [])) | selected),
                      confirmation=("用户确认助手预览后抹除所选底图对象，可撤销，原始 DXF 保留"
                                    if operation.get("origin") == "assistant_confirmed" else
                                    "用户通过画布直接抹除所选底图对象，可撤销，原始 DXF 保留"))
        provenance["source_erasure"] = record
    original = scene["entities"]
    remaining = [e for e in original if e["source_handle"] not in selected]
    scene["entities"] = remaining
    scene["boundary_candidates"] = [c for c in scene.get("boundary_candidates", [])
                                    if c.get("source_handle") not in selected]
    if not remnants and not any(e["source_handle"] in selected and e["role"] != "ignore" for e in original):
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
    start = unary_union([floor.boundary, *(shape(item["geometry"]) for item in remnants)]) if remnants else floor.boundary
    trace = _opening_trace(original, selected)
    if trace.intersects(start.boundary):
        # 凹口两侧可能是分两次点掉的窗线，一起核对，仍只处理本次触及的位置。
        trace = trace.union(_erased_trace(floor))
    boundary = _adjacent_space(start, remaining, touched, keep["fixed"].union(keep["columns"]), trace)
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
