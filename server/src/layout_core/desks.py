"""每铺一桌。沿墙桌与床下桌共同参与房间可行性判断，桌椅按床序分配。"""

from functools import lru_cache
from itertools import combinations, permutations
import math

from shapely.geometry import box

from .access import AREA_TOL, LENGTH_TOL, bed_opening, landing, reachable_space
from .model import DESK_DEPTH, DESK_WIDTH, Desk, Room


def _overlap(a, b):
    return (min(a[2], b[2])-max(a[0], b[0]) > 1e-8 and
            min(a[3], b[3])-max(a[1], b[1]) > 1e-8)


def _along_walls(room, access):
    x, y, xx, yy = room.net.bounds
    occupied = [b.bounds for b in room.beds] + [landing(room, access).bounds]
    span = max(access, DESK_WIDTH)
    for side, start, end, edge, sign in (
            ("S", x, xx, yy, -1), ("N", x, xx, y, 1),
            ("E", y, yy, x, 1), ("W", y, yy, xx, -1)):
        horizontal = side in ("S", "N")
        axis = 0 if horizontal else 1
        # 取墙端、床边和门边的连续空段。保留桌前就座空间，座椅平时收入桌下。
        low, high = start+span/2, end-span/2
        stops = [low, high, (low+high)/2]
        for b in occupied:
            stops += [b[axis]-span/2, b[axis+2]+span/2]
        # 一段墙上可从门边或床尾连续排多张桌，尤其是两铺共用床体的房间。
        if end-start >= 2*span:
            for anchor in (low, *stops[3:]):
                for i in range(1, room.count):
                    stops.extend((anchor + i*(span+.02), anchor - i*(span+.02)))
        for center in dict.fromkeys(stops):
            if not low <= center <= high:
                continue
            a, b = sorted((edge, edge + sign*(DESK_DEPTH+access)))
            left, right = center-span/2, center+span/2
            zone = (left,a,right,b) if horizontal else (a,left,b,right)
            if (zone[0] < x-LENGTH_TOL or zone[1] < y-LENGTH_TOL or
                    zone[2] > xx+LENGTH_TOL or zone[3] > yy+LENGTH_TOL or
                    any(_overlap(zone, other) for other in occupied)):
                continue
            offset = edge + sign*DESK_DEPTH/2
            desk = Desk(center, offset, side) if horizontal else Desk(offset, center, side)
            if box(*zone).difference(room.net).area <= AREA_TOL:
                yield desk, zone


def _under_bed(bed, opening):
    if not opening:
        return None
    _, side, axis, normal, edge, start, stop, _, _, stand = opening
    depth = bed.bounds[3-axis] - bed.bounds[1-axis]
    # 两侧立板、后板、前方的内置梯都要避开，桌面朝向实际可达的开口。
    margin = DESK_WIDTH/2 + .04
    inset = min(.78, depth - DESK_DEPTH - .045)
    if stop-start < 2*margin-LENGTH_TOL or inset < .41:
        return None
    center = min(stop-margin, max(start+margin, stand.coords[0][axis]))
    if abs(center-stand.coords[0][axis]) > .23:
        return None
    along = edge - normal*(inset + DESK_DEPTH/2)
    return Desk(center, along, side, True) if axis == 0 else Desk(along, center, side, True)


def _stacked_indices(room):
    uppers = [b for b, level in zip(room.beds, room.levels) if level == 2]
    return {i for i, b in enumerate(room.beds) if any(b.equals(u) for u in uppers)}


def _design(room, access):
    walls = list(_along_walls(room, access))
    stacked = _stacked_indices(room)
    entry = landing(room, access).centroid
    # 上下铺共用地面投影，两铺都必须另配沿墙桌。其余床可混合采用上床下桌。
    for count in range(min(room.count, len(walls)), len(stacked)-1, -1):
        for group in combinations(walls, count):
            if any(_overlap(a[1], b[1]) for a,b in combinations(group, 2)):
                continue
            desks = [v[0] for v in group]
            reachable = reachable_space(room, access, desks)
            if reachable is None or any(not reachable.covers(d.clearance(access).centroid) for d in desks):
                continue
            lofts, required = {}, set(stacked)
            for i, bed in enumerate(room.beds):
                opening = None
                if i in stacked or count < room.count:
                    opening = bed_opening(bed, reachable, entry, access/2, True)
                if not opening and (i in stacked or not bed_opening(bed, reachable, entry, access/2)):
                    break
                loft = _under_bed(bed, opening) if i not in stacked else None
                if loft:
                    lofts[i] = loft
                else:
                    required.add(i)
            else:
                if len(required) > count:
                    continue
                # 每张桌只分配一次，优先匹配最近床位。
                indices = min((ids for ids in permutations(range(room.count), count)
                               if required.issubset(ids)), key=lambda ids: sum(
                                   room.beds[i].distance(d.top) for i, d in zip(ids, desks)))
                lofts.update(zip(indices, desks))
                return tuple(lofts[i] for i in range(room.count))
    return ()


@lru_cache(maxsize=8192)
def _rectangle(width, depth, door, front, beds, levels, access):
    net = box(0,0,width,depth)
    room = Room(net, net, box(*door), [box(*b) for b in beds], front, bed_levels=list(levels))
    return _design(room, access)


def plan_desks(room, access):
    """平移相同的矩形房共用搜索结果。柱边房直接按扣柱后的原始轮廓计算。"""
    x,y,xx,yy = room.net.bounds
    if (xx-x)*(yy-y) - room.net.area > AREA_TOL:
        return _design(room, access)
    def local(g):
        a,b,c,d = g.bounds
        return tuple(round(n, 8) for n in (a-x,b-y,c-x,d-y))
    result = _rectangle(round(xx-x, 8), round(yy-y, 8), local(room.door), room.front,
                        tuple(local(b) for b in room.beds), tuple(room.levels), access)
    return tuple(Desk(d.x+x, d.y+y, d.side, d.loft) for d in result)


def desks_for(room, access):
    # 没有桌位字段的历史版本只在读取时补算，保持原文件和床号不变。
    return plan_desks(room, access) if room.desks is None else room.desks


def check_desks(room, access, desks):
    """按最终实体复算门内通路和梯位，不使用候选缓存的验收结论。"""
    if len(desks) != room.count:
        return "每个床位必须有一张独立书桌"
    if any(d.side not in ("N","S","W","E") or type(d.loft) is not bool or
           not all(math.isfinite(v) for v in (d.x,d.y)) for d in desks):
        return "书桌坐标或朝向无效"
    stacked = _stacked_indices(room)
    entry = landing(room, access)
    reachable = reachable_space(room, access, desks)
    if reachable is None:
        return "书桌阻挡房门或门内通道"
    zones = []
    for i, (bed, desk) in enumerate(zip(room.beds, desks)):
        opening = bed_opening(bed, reachable, entry.centroid, access/2, desk.loft or i in stacked)
        if not opening:
            return "放桌后床舱或梯位无法到达"
        if desk.loft:
            expected = _under_bed(bed, opening)
            if (i in stacked or not expected or desk.side != expected.side or
                    desk.top.hausdorff_distance(expected.top) > LENGTH_TOL or
                    desk.top.union(desk.chair).difference(bed).area > AREA_TOL):
                return "床下桌与床体或梯位冲突"
        else:
            zone = desk.top.union(desk.clearance(access))
            if (zone.difference(room.net).area > AREA_TOL or zone.intersection(entry).area > AREA_TOL or
                    any(zone.intersection(b).area > AREA_TOL for b in room.beds) or
                    any(zone.intersection(other).area > AREA_TOL for other in zones) or
                    not reachable.covers(desk.clearance(access).centroid)):
                return "书桌或座位越界、重叠或无法到达"
            zones.append(zone)
    return None
