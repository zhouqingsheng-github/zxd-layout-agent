"""用真实床与通道反推房间尺寸，再给出可独立复核的家具实体。"""

from itertools import chain

from shapely.affinity import affine_transform
from shapely.geometry import LineString, box

from .model import Room
from .validation import AREA_TOL, furniture_errors


def min_width(depth, count, rules):
    d = depth-rules.corridor_wall-rules.partition
    b, length, a = rules.bed_width, rules.bed_length, rules.bed_access
    spans = []
    for w, h in ((b, length), (length, b)):
        if d >= h+a+1e-5:
            spans.append(count*w)
        if d >= count*h+1e-5:
            spans.append(w+max(a, rules.door_width))
    if not spans:
        return None
    return max(min(spans), count*rules.area_per_bed/d)+2*rules.partition+0.00004


def transform(front, start, face):
    return {"S": [1, 0, 0, 1, start, face], "N": [1, 0, 0, -1, start, face],
            "W": [0, 1, 1, 0, face, start], "E": [0, -1, 1, 0, face, start]}[front]


def _around_column(net_box, count, rules):
    """按人工排房样例，柱边一张床纵放，另一侧横放一至两张。只在常规摆法失败后尝试。"""
    x, y, xx, yy = net_box.bounds
    b, length, access = rules.bed_width, rules.bed_length, rules.bed_access
    if count not in (2, 3) or xx-x < length+b or yy-y < max(length, (count-1)*b)+access:
        return
    for left in (True, False):
        sx, tx = (x, xx-length) if left else (xx-b, x)
        doors = ((x+xx)/2, x+rules.door_width/2, xx-rules.door_width/2)
        for sy in (yy-length, y+access):
            vertical = box(sx, sy, sx+b, sy+length)
            for ty in (y+access, yy-(count-1)*b):
                beds = [vertical]+[box(tx, ty+i*b, tx+length, ty+(i+1)*b) for i in range(count-1)]
                yield beds, doors


def make_room(floor, front, start, face, width, depth, count, *, corridor=None):
    r = floor.rules
    matrix = transform(front, start, face)
    def to_world(g):
        return affine_transform(g, matrix)
    raw = to_world(box(0, 0, width, depth))
    envelope = raw.difference(floor.columns)
    net_box = box(r.partition, r.corridor_wall, width-r.partition, depth-r.partition)
    net = to_world(net_box).difference(floor.columns)
    if net.area < count*r.area_per_bed-1e-7 or net.geom_type != "Polygon":
        return None
    x, y, xx, yy = net_box.bounds
    w, d = xx-x, yy-y
    clear = floor.columns.intersection(raw).area < 1e-9
    placements = []
    for bw, bh in ((r.bed_width, r.bed_length), (r.bed_length, r.bed_width)):
        # 靠后并排：门前保留一条连续通道。
        if w >= count*bw-1e-7 and d >= bh+r.bed_access-1e-7:
            doors = (x+r.door_width/2, xx-r.door_width/2, (x+xx)/2)
            for sx in dict.fromkeys((x, xx-count*bw, (x+xx-count*bw)/2)):
                beds = [box(sx+i*bw, yy-bh, sx+(i+1)*bw, yy) for i in range(count)]
                placements.append((beds, doors))
            # 柱子落在整排床中间时，向两侧分开成 1+1、1+2 或 2+1，门前通路仍逐床验证。
            if not clear and w > count*bw+1e-7:
                for split in range(1,count):
                    left = [box(x+i*bw, yy-bh, x+(i+1)*bw, yy) for i in range(split)]
                    right = [box(xx-(i+1)*bw, yy-bh, xx-i*bw, yy) for i in range(count-split)]
                    placements.append((left+right, doors))
        # 沿侧墙纵列：门必须落在真实侧通道内。
        aisle = max(r.bed_access, r.door_width)
        if w >= bw+aisle-1e-7 and d >= count*bh-1e-7:
            for sx, door_x in ((x, xx-r.door_width/2), (xx-bw, x+r.door_width/2)):
                for sy in dict.fromkeys((y, yy-count*bh)):
                    beds = [box(sx, sy+i*bh, sx+bw, sy+(i+1)*bh) for i in range(count)]
                    placements.append((beds, (door_x,)))
    # 临走廊的窄长房：一侧顺墙两床，另一侧靠后放一床，入口留在单床前方。
    if (corridor is not None and count == 3 and d >= 2*r.bed_length and
            w >= 2*r.bed_width+r.bed_access):
        for pair, single, door in ((x, xx-r.bed_width, xx-r.door_width/2),
                                   (xx-r.bed_width, x, x+r.door_width/2)):
            beds = [box(pair, y+i*r.bed_length, pair+r.bed_width, y+(i+1)*r.bed_length) for i in (0,1)]
            beds.append(box(single, yy-r.bed_length, single+r.bed_width, yy))
            placements.append((beds, (door,)))
    variants = placements if clear else chain(placements, _around_column(net_box, count, r))
    for beds, doors in variants:
        world_beds = [to_world(b) for b in beds]
        if any(b.difference(net).area > 1e-7 for b in world_beds):
            continue
        for door_x in doors:
            if not x+r.door_width/2-1e-7 <= door_x <= xx-r.door_width/2+1e-7:
                continue
            if corridor is not None:
                # 标记区可能越过走廊转角。仅门洞这一段必须全宽接上现有走廊。
                opening = to_world(LineString([(door_x-r.door_width/2, 0), (door_x+r.door_width/2, 0)]))
                if not corridor.covers(opening):
                    continue
            door = to_world(box(door_x-r.door_width/2, -0.00002,
                                door_x+r.door_width/2, r.corridor_wall))
            if not clear and door.intersection(floor.columns).area > AREA_TOL:
                continue
            room = Room(envelope, net, door, world_beds, front)
            # 无柱矩形的两种构造已提供连续通道；有柱时逐一验算连通分量。
            if (clear and corridor is None) or not furniture_errors(room, r):
                return room
    return None
