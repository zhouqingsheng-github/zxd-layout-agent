"""从走廊真实边界和障碍事件产生切分坐标，不采用旧项目的房排模板。"""

import math
import time
from collections import Counter

from shapely import get_coordinates, intersects, prepare
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from .furnishing import make_room, min_width, transform
from .model import parts
from .reference import SINGLE_SIZES
from .room_shape import MIN_BUNK_FRONTAGE, PREFERRED_ASPECT


def frontages(corridor):
    output = []
    for polygon in parts(corridor.simplify(1e-7)):
        for ring in (polygon.exterior, *polygon.interiors):
            xy = list(ring.coords)
            for a, b in zip(xy, xy[1:]):
                if math.dist(a, b) < .9:
                    continue
                if abs(a[1]-b[1]) < 1e-6:
                    start, end, face = min(a[0], b[0]), max(a[0], b[0]), (a[1]+b[1])/2
                    front = "N" if corridor.covers(Point((start+end)/2, face+.01)) else "S"
                elif abs(a[0]-b[0]) < 1e-6:
                    start, end, face = min(a[1], b[1]), max(a[1], b[1]), (a[0]+b[0])/2
                    front = "E" if corridor.covers(Point(face+.01, (start+end)/2)) else "W"
                else:
                    continue
                output.append((front, start, end, face))
    return sorted(output, key=lambda item: (-(item[2]-item[1]), item))


def strip(front, start, end, face, depth):
    return affine_transform(box(0, 0, end-start, depth), transform(front, start, face))


def intervals(space, front, start, end, face, depth):
    blocked = strip(front, start, end, face, depth).difference(space)
    axis = 0 if front in ("N", "S") else 1
    spans = sorted((p.bounds[axis], p.bounds[axis+2]) for p in parts(blocked) if p.area > 1e-8)
    result, cursor = [], start
    for a, b in spans:
        if a > cursor+1e-5:
            result.append((cursor+1e-5, min(a, end)-1e-5))
        cursor = max(cursor, b)
    if cursor < end-1e-5:
        result.append((cursor+1e-5, end-1e-5))
    return [(a, b) for a, b in result if b-a > .9]


def depths(space, frontage, rules):
    front, start, end, face = frontage
    wall = rules.corridor_wall+rules.partition
    values = {wall+rules.bed_width+rules.bed_access+.0001,
              wall+rules.bed_length+rules.bed_access+.0001,
              wall+rules.bed_length+rules.bed_width+.0001,
              wall+rules.bed_length*2+.0001,
              wall+math.sqrt(2*rules.area_per_bed)}
    # 上下铺可利用窄长的剩余空间，进深仍由两人的净面积反推。
    for span in (max(MIN_BUNK_FRONTAGE, rules.bed_width + rules.bed_access),
                 max(MIN_BUNK_FRONTAGE, rules.bed_width + rules.door_width)):
        values.add(wall + max(2 * rules.area_per_bed / span, rules.bed_length + rules.bed_access) + .0001)
    values.update(wall+d for _,d in SINGLE_SIZES.values())
    # 搜索深度上限属于当前候选生成策略，不改变输入的最小面积和家具约束。
    limit = max(12, rules.bed_length*3+rules.bed_access+wall)
    region = space.intersection(strip(front, start, end, face, limit))
    coords = get_coordinates(region)
    axis = 1 if front in ("N", "S") else 0
    sign = -1 if front in ("N", "E") else 1
    events = {(float(xy[axis])-face)*sign for xy in coords}
    for value in events:
        for divisor in (1, 2):
            d = value/divisor+(rules.partition/2 if divisor == 2 else 0)-.00002
            if wall+rules.bed_width+rules.bed_access < d <= limit:
                values.add(round(d, 5))
    # 连续事件附近只留 1 cm 精度不同的候选，减少 CAD 曲线微段造成的重复。
    unique = {}
    for value in sorted(values):
        unique.setdefault(round(value, 2), value)
    target = wall+math.sqrt(2*rules.area_per_bed)
    order = sorted(unique.values(), key=lambda d: (abs(d-target), d))
    # 限时深化先各试一次方形、双层窄长和常规纵列，再遍历相近深度。
    compact = wall + max(2 * rules.area_per_bed / max(MIN_BUNK_FRONTAGE, rules.bed_width + rules.bed_access),
                         rules.bed_length + rules.bed_access) + .0001
    first = [min(order, key=lambda d: abs(d-v)) for v in (target, compact, wall+2*rules.bed_length)]
    return list(dict.fromkeys(first + order))[:20]


def cuts(a, b, width, shared_wall):
    step = width-shared_wall
    count = int((b-a-shared_wall)/step)
    if count < 1:
        return []
    result = set()
    for n in dict.fromkeys((count, max(1, count-1))):
        fitted = (b-a-shared_wall)/n+shared_wall
        if fitted-width < .9:
            for i in range(n):
                result.add((round(a+i*(fitted-shared_wall), 8), fitted))
    for i in range(count):
        result.add((round(a+i*step, 8), width))
        result.add((round(b-width-i*step, 8), width))
    return sorted(result)


def generate(floor, corridor, deadline, count_types=(1, 2), extra_blocked=None, max_depth_levels=None):
    if max_depth_levels is not None and (isinstance(max_depth_levels, bool)
                                        or not isinstance(max_depth_levels, int) or max_depth_levels < 1):
        raise ValueError("候选深度层数必须是正整数")
    space = floor.boundary.difference(floor.fixed.union(floor.public).union(corridor))
    if extra_blocked is not None:
        space = space.difference(extra_blocked)
    # CAD 自交边缘可能带来数千个微小孤岛；小于最低房间面积的连通分量不可能容纳房间。
    space = unary_union([p for p in parts(space) if p.area >= min(count_types)*floor.rules.area_per_bed])
    prepare(space)
    all_fronts = frontages(corridor)
    probes = []
    for front, start, end, face in all_fronts:
        offset = .00001 if front in ("S", "W") else -.00001
        probes.append(LineString([(start, face+offset), (end, face+offset)]) if front in ("N", "S")
                      else LineString([(face+offset, start), (face+offset, end)]))
    # 房间必须从真实门侧开始。邻域外或被固定几何完全挡住的门侧不必重复枚举深度。
    fronts = [front for front, usable in zip(all_fronts, intersects(space, probes)) if usable]
    schedules = [depths(space, front, floor.rules) for front in fronts]
    available_levels = max(map(len, schedules), default=0)
    level_count = min(available_levels, max_depth_levels) if max_depth_levels is not None else available_levels
    rooms, seen, attempted = [], set(), 0
    for level in range(level_count):
        for frontage, choices in zip(fronts, schedules):
            if level >= len(choices):
                continue
            if time.monotonic() >= deadline:
                return rooms, dict(frontages=len(fronts), all_frontages=len(all_fronts), candidates=len(rooms),
                                   bed_layouts=dict(Counter(r.bed_layout for r in rooms)),
                                   attempted=attempted, depth_levels=level, truncated=True,
                                   available_depth_levels=available_levels, depth_level_limit=max_depth_levels)
            front, start, end, face = frontage
            depth = choices[level]
            spans = intervals(space, front, start, end, face, depth)
            for count in count_types:
                width = min_width(depth, count, floor.rules)
                if width is None:
                    continue
                widths = [width]
                preferred_width = (depth-floor.rules.corridor_wall-floor.rules.partition) / PREFERRED_ASPECT + 2*floor.rules.partition
                if preferred_width > width + 1e-5:
                    widths.append(preferred_width)
                if count > 1:
                    flat = min_width(depth, count, floor.rules, single_level=True)
                    if flat is not None and flat > width + 1e-5:
                        widths.append(flat)
                if count == 1:
                    for sample_width, sample_depth in SINGLE_SIZES.values():
                        depth_net = depth-floor.rules.partition-floor.rules.corridor_wall
                        sample = sample_width+2*floor.rules.partition
                        if abs(depth_net-sample_depth) < .01 and sample > width:
                            widths.append(sample)
                for a, b in spans:
                    for at, w in (cut for size in widths for cut in cuts(a,b,size,floor.rules.partition)):
                        key = (front, round(at, 5), round(face, 5), round(w, 5), round(depth, 5), count)
                        if key in seen:
                            continue
                        seen.add(key)
                        attempted += 1
                        envelope = strip(front, at, at+w, face, depth)
                        if not space.covers(envelope) and envelope.difference(space).area > 1e-7:
                            continue
                        room = make_room(floor, front, at, face, w, depth, count)
                        if room is not None:
                            rooms.append(room)
    return rooms, dict(frontages=len(fronts), all_frontages=len(all_fronts), candidates=len(rooms), attempted=attempted,
                       bed_layouts=dict(Counter(r.bed_layout for r in rooms)),
                       depth_levels=level_count, truncated=False,
                       available_depth_levels=available_levels, depth_level_limit=max_depth_levels)
