"""删除、拉直和侧移既有通路；每个提案保持真实净宽和原输入保护范围。"""

import math
import time

from shapely.geometry import LineString, Point
from shapely.ops import linemerge, substring, unary_union

from .validation import AREA_TOL, LENGTH_TOL, corridor_envelope, lines, topology


def door_connected(room, corridor, width):
    contact = room.door.intersection(corridor.buffer(LENGTH_TOL))
    if contact.is_empty:
        return False
    x, y, xx, yy = contact.bounds
    return (xx-x if room.front in ("S", "N") else yy-y) >= width-LENGTH_TOL


def chains(centerlines):
    network = unary_union(lines(centerlines))
    if network.geom_type == "MultiLineString":
        network = linemerge(network)
    return sorted(lines(network), key=lambda line: (-line.length, line.bounds))


def _proposal(floor, layout, remaining, replacement=None):
    values = list(remaining)
    if replacement is not None and not replacement.is_empty:
        values.append(replacement)
    if not values:
        return None
    network = unary_union(values)
    corridor = corridor_envelope(network, floor.rules.corridor_width)
    if corridor.geom_type != "Polygon" or not corridor.is_valid:
        return None
    if corridor.difference(floor.available).area > AREA_TOL:
        return None
    check = topology(network, floor.rules.corridor_width)
    if not check["connected"] or (floor.rules.require_loop and not check["loop_ok"]):
        return None
    if any(not corridor.buffer(LENGTH_TOL).covers(Point(point)) for point in floor.exits):
        return None
    return corridor, network


def pruning_proposals(floor, layout, deadline):
    """只给出不影响任何现有房门的物理删路方案，供限时搜索的工作状态使用。"""
    current = chains(layout.centerlines)
    for index, chain in enumerate(current):
        if time.monotonic() >= deadline:
            return
        proposal = _proposal(floor, layout, current[:index]+current[index+1:])
        if proposal is None:
            continue
        corridor, network = proposal
        released = layout.corridor.difference(corridor)
        if released.area < .03 or corridor.difference(layout.corridor).area > AREA_TOL:
            continue
        if not all(door_connected(room, corridor, floor.rules.door_width) for room in layout.rooms):
            continue
        yield corridor, network, dict(operator="删除未服务房门的冗余通路",
                                      removed_centerline_m=chain.length,
                                      released_corridor_m2=released.area)


def moving_proposals(floor, layout, pocket, deadline, limit=8, localize=False):
    """保留链端连接，试探拉直、撤除或改变服务线位置，避免只能越加越密。"""
    current = chains(layout.centerlines)
    nearby = sorted(enumerate(current), key=lambda pair: (pair[1].distance(pocket), -pair[1].length))
    target = pocket.representative_point()
    seen, emitted = set(), 0
    for index, chain in nearby[:4]:
        if time.monotonic() >= deadline or emitted >= limit:
            return
        if chain.length < floor.rules.corridor_width*1.1:
            continue
        remaining = current[:index]+current[index+1:]
        original_length = chain.length
        windowed = False
        if localize and chain.length > 16:
            # 只移动需求区附近的一段，保留长链其余部分及窗口两端的连接。
            # 这是搜索窗口，不改变房间最小品质、通路净宽或保护范围。
            x, y, xx, yy = pocket.bounds
            half = max(3.5, min(7.5, max(xx-x, yy-y)/2+3))
            at = chain.project(target)
            start, end = max(0.0, at-half), min(chain.length, at+half)
            # 闭环优先保留窗口外的通路；非闭环仅在窗口足够小时局部化，
            # 避免小幅截短却锁住关键端点，丢失有用的整链侧移。
            windowed = (floor.rules.require_loop or
                        chain.length > 2*(end-start)+LENGTH_TOL)
            if windowed:
                if start > 1e-7:
                    remaining.append(substring(chain, 0, start))
                if end < chain.length-1e-7:
                    remaining.append(substring(chain, end, chain.length))
                chain = substring(chain, start, end)
                if chain.length < floor.rules.corridor_width*1.1:
                    continue
        a, b = tuple(chain.coords[0]), tuple(chain.coords[-1])
        alternatives = [("撤除局部通路后联合排房", None, 0.0)]
        if math.dist(a, b) > 1e-6:
            alternatives.extend(("拉直通路后联合排房", LineString(points).simplify(1e-7), 0.0)
                                for points in ([a, (a[0], b[1]), b], [a, (b[0], a[1]), b]))
            vertical = abs(b[1]-a[1]) >= abs(b[0]-a[0])
            axis = 0 if vertical else 1
            low, high = chain.bounds[axis], chain.bounds[axis+2]
            middle = (low+high)/2
            toward = (target.x if vertical else target.y)-middle
            direction = 1 if toward >= 0 else -1
            values = [middle+direction*delta for delta in (.4, .8, 1.2, 1.6)]
            values += [middle-direction*delta for delta in (.4, .8, 1.2)]
            if abs(toward) <= 5:
                values.insert(0, middle+toward)
            for value in dict.fromkeys(round(v, 5) for v in values):
                points = ([a, (value, a[1]), (value, b[1]), b] if vertical
                          else [a, (a[0], value), (b[0], value), b])
                alternatives.append(("侧移通路后联合排房", LineString(points).simplify(1e-7), value-middle))
        for operator, replacement, shift in alternatives:
            if time.monotonic() >= deadline or emitted >= limit:
                return
            proposal = _proposal(floor, layout, remaining, replacement)
            if proposal is None:
                continue
            corridor, network = proposal
            changed = layout.corridor.symmetric_difference(corridor)
            if changed.area < .03:
                continue
            key = network.normalize().wkb
            if key in seen:
                continue
            seen.add(key)
            emitted += 1
            yield corridor, network, dict(operator=operator, moved_chain_m=chain.length,
                                          lateral_shift_m=shift,
                                          released_corridor_m2=layout.corridor.difference(corridor).area,
                                          windowed=windowed, original_chain_m=original_length)
