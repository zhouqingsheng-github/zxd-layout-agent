"""床舱、书桌和独立几何验收共用的门内通路模型。"""

from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union

from .model import parts

AREA_TOL = 1e-7
LENGTH_TOL = 1e-5


def landing(room, width):
    x, y, xx, yy = room.door.bounds
    if room.front == "S":
        return box(x, yy, xx, yy + width)
    if room.front == "N":
        return box(x, y - width, xx, y)
    if room.front == "W":
        return box(xx, y, xx + width, yy)
    if room.front == "E":
        return box(x - width, y, x, yy)
    raise ValueError("未知房门朝向")


LADDER_WIDTH = .28


def bed_opening(bed, reachable, entry, radius, stacked=False):
    """从门内可达通道选床舱开口。短边朝通道时从床尾进，纵排靠墙时可侧进。"""
    x, y, xx, yy = bed.bounds
    candidates = []
    for side, start, stop, edge, normal, axis in (
            ("N", x, xx, yy, 1, 0), ("S", x, xx, y, -1, 0),
            ("E", y, yy, xx, 1, 1), ("W", y, yy, x, -1, 1)):
        if stop - start < 2 * radius:
            continue
        a, b = start + radius, stop - radius
        probe = edge + normal * radius
        ends = [(a, probe), (b, probe)] if axis == 0 else [(probe, a), (probe, b)]
        target = Point(ends[0]) if a == b else LineString(ends)
        contact = reachable.intersection(target)
        for piece in getattr(contact, "geoms", [contact]):
            if piece.is_empty:
                continue
            lo, hi = piece.bounds[axis], piece.bounds[axis + 2]
            # 留出两端立板，开口中心对应真实可达的站立点。
            mid = (lo + hi) / 2
            span = min(1.48, hi - lo + 2 * radius, stop - start - .09)
            if stacked and span + LENGTH_TOL < 2 * radius + LADDER_WIDTH:
                continue
            center = min(stop - .045 - span / 2, max(start + .045 + span / 2, mid))
            # 梯位设在面朝床舱的左侧，站立点须对准扣除梯位后的净开口。
            access = center + (LADDER_WIDTH / 2 if side in ("S", "E") else -LADDER_WIDTH / 2) if stacked else mid
            point = Point(access, probe) if axis == 0 else Point(probe, access)
            if stacked and not reachable.covers(point):
                continue
            # 优先正对门内通道的开口，避免狭长房必须沿封闭床尾绕到侧面爬梯。
            facing_entry = normal * ((entry.y if axis == 0 else entry.x) - edge) > 0
            score = min(span, .9) - .18 * point.distance(entry) + (.25 if facing_entry else 0)
            candidates.append((score, side, axis, normal, edge, start, stop, center, span, point))
    return max(candidates, key=lambda c: c[0], default=None)


def reachable_space(room, access, desks=()):
    """架空床下只供就座，不能把不足站立高度的区域算作走道。"""
    obstacles = [*room.beds, *(desk.top for desk in desks if not desk.loft)]
    free = room.net.difference(unary_union(obstacles))
    entry = landing(room, access)
    if entry.difference(free).area > AREA_TOL:
        return None
    core = free.buffer(-access / 2 + LENGTH_TOL, join_style=2)
    return next((g.buffer(LENGTH_TOL * 2) for g in parts(core)
                 if g.buffer(LENGTH_TOL).covers(entry.centroid)), None)
