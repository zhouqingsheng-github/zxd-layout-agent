"""用真实床与通道反推房间尺寸，再给出可独立复核的家具实体。"""

from itertools import chain

from shapely.affinity import affine_transform
from shapely.geometry import LineString, box

from .desks import plan_desks
from .model import Room
from .room_shape import MAX_ASPECT, MAX_ENTRY_GAP, MIN_BUNK_FRONTAGE, conforms, entry_gap, fits_shape
from .validation import AREA_TOL, furniture_errors


def min_width(depth, count, rules, *, single_level=False):
    d = depth-rules.corridor_wall-rules.partition
    b, length, a = rules.bed_width, rules.bed_length, rules.bed_access
    spans = []
    # 上下铺节省地面投影，但面积下限始终按实际入住人数计算。
    footprints = (count, count-1) if count > 1 and not single_level else (count,)
    for n in footprints:
        minimum = MIN_BUNK_FRONTAGE if n < count else 0.
        for w, h in ((b, length), (length, b)):
            if d >= h+a+1e-5:
                spans.append(max(n*w, rules.door_width, minimum))
            if d >= n*h+1e-5:
                spans.append(max(w+max(a, rules.door_width), minimum))
        if n == 2 and d >= length + b:
            spans.append(max(length, b + max(a, rules.door_width), minimum))
    if not spans:
        return None
    net_width = max(min(spans), count*rules.area_per_bed/d, d/MAX_ASPECT)
    if not fits_shape(net_width, d):
        return None
    return min(net_width+.00004, d*MAX_ASPECT)+2*rules.partition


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


def _placements(net_box, count, r, clear, along_corridor):
    x, y, xx, yy = net_box.bounds
    w, d = xx-x, yy-y
    aisle = max(r.bed_access, r.door_width)
    # 门侧一床与后排错开，左右镜像。中间必须留出连续净通路。
    if count > 1:
        for bw, bh in ((r.bed_width, r.bed_length), (r.bed_length, r.bed_width)):
            if w < count*bw + r.bed_access or w < bw + aisle or d < bh + r.bed_access:
                continue
            for left in (True, False):
                near = x if left else xx-bw
                far = xx-(count-1)*bw if left else x
                door = xx-r.door_width/2 if left else x+r.door_width/2
                beds = [box(near, y, near+bw, y+bh)]
                beds.extend(box(far+i*bw, yy-bh, far+(i+1)*bw, yy) for i in range(count-1))
                yield beds, (door,), "staggered"
    for bw, bh in ((r.bed_width, r.bed_length), (r.bed_length, r.bed_width)):
        # 靠后并排：门前保留一条连续通道。
        if w >= count*bw-1e-7 and d >= bh+r.bed_access-1e-7:
            doors = (x+r.door_width/2, xx-r.door_width/2, (x+xx)/2)
            for sx in dict.fromkeys((x, xx-count*bw, (x+xx-count*bw)/2)):
                beds = [box(sx+i*bw, yy-bh, sx+(i+1)*bw, yy) for i in range(count)]
                yield beds, doors, "flat"
            # 柱子落在整排床中间时，向两侧分开成 1+1、1+2 或 2+1，门前通路仍逐床验证。
            if not clear and w > count*bw+1e-7:
                for split in range(1,count):
                    left = [box(x+i*bw, yy-bh, x+(i+1)*bw, yy) for i in range(split)]
                    right = [box(xx-(i+1)*bw, yy-bh, xx-i*bw, yy) for i in range(count-split)]
                    yield left+right, doors, "flat"
        # 沿侧墙纵列：门必须落在真实侧通道内。
        if w >= bw+aisle-1e-7 and d >= count*bh-1e-7:
            for sx, door_x in ((x, xx-r.door_width/2), (xx-bw, x+r.door_width/2)):
                for sy in dict.fromkeys((y, yy-count*bh)):
                    beds = [box(sx, sy+i*bh, sx+bw, sy+(i+1)*bh) for i in range(count)]
                    yield beds, (door_x,), "flat"
    # 纵床靠门侧、横床靠后，适用于并排放不下且纵向不够两张床长的房间。
    b, length = r.bed_width, r.bed_length
    if count == 2 and d >= length+b and w >= max(length, b+aisle):
        for near, far, door in ((x, xx-length, xx-r.door_width/2), (xx-b, x, x+r.door_width/2)):
            yield [box(near,y,near+b,y+length),box(far,yy-b,far+length,yy)], (door,), "staggered"
    # 临走廊的窄长房：一侧顺墙两床，另一侧靠后放一床，入口留在单床前方。
    if (along_corridor and count == 3 and d >= 2*r.bed_length and
            w >= 2*r.bed_width+r.bed_access):
        for pair, single, door in ((x, xx-r.bed_width, xx-r.door_width/2),
                                   (xx-r.bed_width, x, x+r.door_width/2)):
            beds = [box(pair, y+i*r.bed_length, pair+r.bed_width, y+(i+1)*r.bed_length) for i in (0,1)]
            beds.append(box(single, yy-r.bed_length, single+r.bed_width, yy))
            yield beds, (door,), "staggered"
    if not clear:
        for beds, doors in _around_column(net_box, count, r):
            yield beds, doors, "staggered"


def make_room(floor, front, start, face, width, depth, count, *, corridor=None):
    r = floor.rules
    if count not in (1, 2, 3) or (count == 3 and not r.allow_residual_triples):
        return None
    if not fits_shape(width-2*r.partition, depth-r.partition-r.corridor_wall):
        return None
    matrix = transform(front, start, face)
    def to_world(g):
        return affine_transform(g, matrix)
    raw = to_world(box(0, 0, width, depth))
    envelope = raw.difference(floor.columns)
    net_box = box(r.partition, r.corridor_wall, width-r.partition, depth-r.partition)
    net = to_world(net_box).difference(floor.columns)
    if net.area < count*r.area_per_bed-AREA_TOL or net.geom_type != "Polygon":
        return None
    x, _, xx, _ = net_box.bounds
    clear = floor.columns.intersection(raw).area < 1e-9
    # 同一房界、同床数的候选对外部排房等价。优先有独立进出面的单层，
    # 需要叠放时减一个地面投影，并分别核验每一种下铺位置。
    can_stack = count > 1 and xx-x+1e-5 >= MIN_BUNK_FRONTAGE
    variants = (_placements(net_box, n, r, clear, corridor is not None)
                for n in ([count, count-1] if can_stack else [count]))
    best, shortest = None, float("inf")
    for beds, doors, kind in chain.from_iterable(variants):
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
            if len(beds) == count:
                options = [Room(envelope, net, door, world_beds, front, bed_layout=kind)]
            else:
                options = []
                for i, lower in enumerate(world_beds):
                    stacked = world_beds[:i+1] + [lower] + world_beds[i+1:]
                    levels = [1]*count
                    levels[i+1] = 2
                    options.append(Room(envelope, net, door, stacked, front, bed_layout="bunk", bed_levels=levels))
            for room in options:
                if not clear and not conforms(room):
                    continue
                if not (room.bed_layout == "flat" and clear and corridor is None) and furniture_errors(room, r):
                    continue
                gap = entry_gap(room)
                if gap >= shortest:
                    continue
                room.desks = plan_desks(room, r.bed_access)
                if not room.desks:
                    continue
                if gap <= MAX_ENTRY_GAP + 1e-5:
                    return room
                best, shortest = room, gap
    return best
