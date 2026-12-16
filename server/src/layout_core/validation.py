"""与搜索分离的几何验收、通路拓扑和面积账本；不宣称消防审查通过。"""

from collections import Counter
import math

from shapely import STRtree, line_merge, prepare
from shapely.geometry import LineString, Point, box, shape
from shapely.ops import polygonize, unary_union

from .access import AREA_TOL, LENGTH_TOL, bed_opening, landing
from .desks import check_desks, desks_for
from .model import parts
from .room_shape import violations


def lines(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type in ("LineString", "LinearRing"):
        return [geometry]
    return [v for g in getattr(geometry, "geoms", ()) for v in lines(g)]


def network_graph(centerlines):
    graph = {}
    for line in lines(unary_union(lines(centerlines))):
        coords = [tuple(round(v, 6) for v in xy[:2]) for xy in line.coords]
        for a, b in zip(coords, coords[1:]):
            if a != b:
                graph.setdefault(a, set()).add(b)
                graph.setdefault(b, set()).add(a)
    return graph


def components(graph):
    unseen, groups = set(graph), []
    while unseen:
        first = unseen.pop()
        group, queue = {first}, [first]
        for n in queue:
            for v in graph[n]:
                if v in unseen:
                    unseen.remove(v)
                    group.add(v)
                    queue.append(v)
        groups.append(group)
    return groups


def bridges(graph):
    """迭代 Tarjan，避免大图递归深度溢出。"""
    entered, low, parent, answer = {}, {}, {}, []
    counter = 0
    for root in graph:
        if root in entered:
            continue
        entered[root] = low[root] = counter
        counter += 1
        parent[root] = None
        stack = [(root, iter(graph[root]))]
        while stack:
            node, neighbors = stack[-1]
            child = next(neighbors, None)
            if child is None:
                stack.pop()
                p = parent[node]
                if p is not None:
                    low[p] = min(low[p], low[node])
                    if low[node] > entered[p]:
                        answer.append((p, node))
            elif child != parent[node]:
                if child in entered:
                    low[node] = min(low[node], entered[child])
                else:
                    parent[child] = node
                    entered[child] = low[child] = counter
                    counter += 1
                    stack.append((child, iter(graph[child])))
    return answer


def corridor_envelope(centerlines, width):
    merged = line_merge(unary_union(lines(centerlines)))
    return merged.buffer(width / 2, cap_style=3, join_style=2)


def topology(centerlines, width):
    graph = network_graph(centerlines)
    groups = components(graph)
    bridge_edges = bridges(graph)
    faces = list(polygonize(unary_union(lines(centerlines))))
    real = [p for p in faces if p.buffer(-width / 2).area > AREA_TOL]
    support = corridor_envelope(unary_union([p.boundary for p in real]), width)
    collapsed = sum(p.boundary.difference(support.buffer(LENGTH_TOL)).length > LENGTH_TOL
                    for p in faces if p not in real)
    return dict(connected=len(groups) == 1, components=len(groups),
                bridges=len(bridge_edges), dead_ends=sum(len(v) == 1 for v in graph.values()),
                real_cycles=len(real), collapsed_cycles=collapsed,
                loop_ok=bool(graph) and len(groups) == 1 and not bridge_edges
                        and bool(real) and collapsed == 0)


def furniture_errors(room, rules):
    errors = []
    if room.count not in (1, 2, 3):
        return ["床位数不在1至3范围"]
    if room.net.is_empty or room.net.geom_type != "Polygon":
        return ["净空间为空或不连续"]
    if room.net.area + AREA_TOL < rules.area_per_bed * room.count:
        errors.append("人均净面积不足")
    levels = room.levels
    if (not isinstance(levels, list) or len(levels) != room.count or
            any(type(level) is not int or level not in (1, 2) for level in levels)):
        return errors + ["床位层号须与床实体一一对应，且只能为 1 或 2"]
    if room.bed_layout not in ("flat", "staggered", "bunk") or (room.bed_layout == "bunk") != (2 in levels):
        return errors + ["床型与上下铺层号不一致"]
    for i, bed in enumerate(room.beds):
        x, y, xx, yy = bed.bounds
        dims = sorted((xx-x, yy-y))
        required = sorted((rules.bed_width, rules.bed_length))
        if any(abs(a-b) > LENGTH_TOL for a, b in zip(dims, required)) or abs(bed.area - math.prod(required)) > AREA_TOL:
            errors.append("床实体尺寸错误")
        if bed.difference(room.net).area > AREA_TOL:
            errors.append("床不在房间净空间内")
        if any(levels[i] == levels[j] and bed.intersection(room.beds[j]).area > AREA_TOL
               for j in range(i+1, room.count)):
            errors.append("床实体重叠")
        if levels[i] == 2 and sum(level == 1 and bed.equals(lower)
                                  for lower, level in zip(room.beds, levels)) != 1:
            errors.append("上铺必须与唯一的下铺投影完全重合")
    free = room.net.difference(unary_union(room.beds))
    entry = landing(room, rules.bed_access)
    if entry.difference(free).area > AREA_TOL:
        return errors + ["门内净通路不足"]
    radius = rules.bed_access / 2
    core = free.buffer(-radius + LENGTH_TOL, join_style=2)
    reachable = next((g for g in parts(core) if g.buffer(LENGTH_TOL).covers(entry.centroid)), None)
    if reachable is None:
        return errors + ["门内通路无法进入可达空间"]
    # 通行者中心须到达床的真实边段；离床角至少半个通行净宽。
    for bed, level in zip(room.beds, levels):
        if level == 2 and not bed_opening(bed, reachable.buffer(LENGTH_TOL*2), entry.centroid, radius, True):
            errors.append("上下铺入口未留出梯位和床侧净通行宽度")
        x, y, xx, yy = bed.bounds
        targets = []
        if yy-y >= 2*radius:
            targets += [LineString([(a, y+radius), (a, yy-radius)]) for a in (x-radius, xx+radius)]
        if xx-x >= 2*radius:
            targets += [LineString([(x+radius, b), (xx-radius, b)]) for b in (y-radius, yy+radius)]
        if not any(reachable.buffer(LENGTH_TOL*2).intersects(t) for t in targets):
            errors.append("床侧或床尾缺少与门相连的净通路")
    return errors


def validate(floor, layout, *, enforce_shape=False):
    r, errors = floor.rules, []
    try:
        exit_markers = floor.exit_markers
    except ValueError as error:
        errors.append("出口合同无效："+str(error))
        exit_markers = []
    try:
        floor.demolition
    except (ValueError, KeyError, OSError) as error:
        errors.append("拆改合同无效："+str(error))
    corridor = layout.corridor
    available = floor.available
    prepare(available)
    if corridor.is_empty or corridor.geom_type != "Polygon" or not corridor.is_valid:
        errors.append("走廊为空、无效或不连通")
    if not available.covers(corridor) and corridor.difference(available).area > AREA_TOL:
        errors.append("走廊越界或侵占保护区域")
    expected = corridor_envelope(layout.centerlines, r.corridor_width)
    if expected.difference(corridor).area > AREA_TOL:
        errors.append("中心线全宽包络未被走廊覆盖")
    topo = topology(layout.centerlines, r.corridor_width)
    if not topo["connected"] or (r.require_loop and not topo["loop_ok"]):
        errors.append("走廊中心线不满足连通或闭环要求")
    door_zone = corridor.buffer(LENGTH_TOL)
    for marker in exit_markers:
        if not door_zone.covers(Point(marker["point"])):
            errors.append("已录入出口未接入走廊")
    rooms = layout.rooms
    desk_issues = []
    tree = STRtree([v.envelope for v in rooms])
    for i, room in enumerate(rooms):
        tag = room.id or str(i+1)
        local = furniture_errors(room, r)
        if not local:
            issue = check_desks(room, r.bed_access, desks_for(room, r.bed_access))
            if issue:
                desk_issues.append(tag)
                if enforce_shape or room.desks is not None:
                    local.append(issue)
            elif enforce_shape and room.desks is None:
                local.append("新排房结果缺少书桌记录")
        if not room.envelope.is_valid or not room.net.is_valid or not room.door.is_valid:
            local.append("房实体无效")
        if not available.covers(room.envelope) and room.envelope.difference(available).area > AREA_TOL:
            local.append("房间越界或侵占保护区域")
        if room.net.difference(room.envelope).area > AREA_TOL:
            local.append("净空间超出房实体")
        nx, ny, nxx, nyy = room.net.bounds
        thickness = {side: r.partition for side in ("W", "E", "S", "N")}
        thickness[room.front] = r.corridor_wall
        full_wall = box(nx-thickness["W"], ny-thickness["S"],
                        nxx+thickness["E"], nyy+thickness["N"])
        # 只验算缺失的墙条，等价于先裁整面墙再减房界，避免每间房都重裁整层保护几何。
        if not room.envelope.covers(full_wall):
            missing = full_wall.difference(room.envelope)
            if (missing.area > AREA_TOL and
                    missing.intersection(floor.boundary).difference(floor.obstacles).area > AREA_TOL):
                local.append("隔墙或走廊墙厚度不足")
        overlap = room.envelope.intersection(corridor)
        if overlap.area > AREA_TOL and overlap.difference(room.door).area > AREA_TOL:
            local.append("房间侵占走廊")
        x, y, xx, yy = room.door.bounds
        width = xx-x if room.front in ("S", "N") else yy-y
        if width < r.door_width-LENGTH_TOL:
            local.append("门净宽不足")
        if room.door.intersection(floor.columns).area > AREA_TOL:
            local.append("房门与柱体冲突")
        contact = room.door.intersection(door_zone)
        span = (contact.bounds[2]-contact.bounds[0] if room.front in ("S", "N")
                else contact.bounds[3]-contact.bounds[1]) if not contact.is_empty else 0
        if span < r.door_width-LENGTH_TOL:
            local.append("门未以完整净宽接入走廊")
        for j in tree.query(room.envelope):
            if j > i and (room.net.intersection(rooms[j].envelope).area > AREA_TOL or
                          rooms[j].net.intersection(room.envelope).area > AREA_TOL):
                local.append(f"与房间{rooms[j].id or j+1}的净空间或墙冲突")
        errors.extend(f"{tag}: {message}" for message in local)
    regular = [v for v in rooms if v.count <= 2]
    if regular:
        fraction = sum(v.count == 1 for v in regular) / len(regular)
        if not r.single_fraction_min-LENGTH_TOL <= fraction <= r.single_fraction_max+LENGTH_TOL:
            errors.append("单人房比例不满足输入范围")
    if not r.allow_residual_triples and any(v.count == 3 for v in rooms):
        errors.append("配置不允许三人房")
    # 老方案仍可查看、导出、撤销；整层求解落盘前额外执行新版房型硬约束。
    issues = violations(layout)
    if enforce_shape and issues:
        errors.append("净长宽比超过 3 或上下铺净开间不足 1.8 米："+"、".join(issues))
    return dict(passed=not errors, errors=errors, topology=topo, shape_violations=issues, desk_issues=desk_issues,
                fire_review="未验证：需要实际出口、适用规范及疏散距离",
                known_exits=len(exit_markers))


def metrics(floor, layout):
    boundary = floor.boundary
    fixed = floor.obstacles.intersection(boundary)
    # 贴边结构裁剪后可能混入零面积线段。先对原占用面求差，避免空公区与混合几何求差失败。
    reserved = floor.public.difference(floor.obstacles).intersection(boundary)
    forbidden = unary_union([shape(a["geometry"]) for a in floor.provenance.get("public_areas",[])
                             if a["kind"]=="forbidden"]).intersection(reserved)
    public = reserved.difference(forbidden)
    available = floor.available
    net = unary_union([v.net for v in layout.rooms]).intersection(available)
    doors = unary_union([v.door for v in layout.rooms]).intersection(available).difference(net)
    walls = unary_union([v.envelope for v in layout.rooms]).intersection(available).difference(net.union(doors))
    corridor = layout.corridor.intersection(available).difference(net.union(walls).union(doors))
    leftover = available.difference(net.union(walls).union(doors).union(corridor))
    areas = dict(boundary_m2=boundary.area, fixed_m2=fixed.area, public_m2=public.area,
                 forbidden_m2=forbidden.area,
                 available_m2=available.area, net_room_m2=net.area, room_wall_m2=walls.area,
                 door_m2=doors.area, corridor_m2=corridor.area, leftover_m2=leftover.area)
    ledger = fixed.area+public.area+forbidden.area+net.area+walls.area+doors.area+corridor.area+leftover.area
    desks = [d for room in layout.rooms for d in desks_for(room, floor.rules.bed_access)]
    return dict(rooms=len(layout.rooms), beds=sum(v.count for v in layout.rooms),
                desk_count=len(desks), loft_beds=sum(d.loft for d in desks),
                shape_violations=len(violations(layout)),
                shape_cost=sum(v.shape_cost for v in layout.rooms),
                bed_layouts=dict(Counter(v.bed_layout for v in layout.rooms)),
                upper_beds=sum(v.levels.count(2) for v in layout.rooms),
                room_mix=dict(Counter(str(v.count) for v in layout.rooms)), **areas,
                net_utilization=net.area/available.area if available.area else 0,
                gross_net_utilization=net.area/boundary.area,
                ledger_error_m2=abs(ledger-boundary.area),
                leftover_components=len([g for g in parts(leftover) if g.area > 0.1]),
                small_leftover_m2=sum(g.area for g in parts(leftover) if g.area < floor.rules.area_per_bed))


def quality_key(measurements):
    """先满足硬约束，床位相同时优先选择比例合理、入门空距更小的方案。"""
    complete = measurements.get("desk_count", measurements["beds"]) == measurements["beds"]
    return (complete and not measurements.get("shape_violations", 0), measurements["beds"],
            -round(measurements.get("shape_cost", 0), 6), -round(measurements["small_leftover_m2"], 6),
            round(measurements["net_room_m2"], 6))
