"""在用户框选的余地及相邻客房内试排，保留既有走廊、外部房间和所有验收条件。"""

from itertools import product
import time

from shapely import prepare
from shapely.geometry import shape
from shapely.ops import unary_union

from .candidates import generate, strip
from .furnishing import make_room, min_width
from .model import Layout
from .validation import AREA_TOL, LENGTH_TOL, validate


def _span(bounds, front):
    """沿走廊的起止、门侧位置、背墙位置（正向进深）。"""
    x, y, xx, yy = bounds
    return {"N": (x, xx, yy, -y), "S": (x, xx, y, yy),
            "E": (y, yy, xx, -x), "W": (y, yy, x, xx)}[front]


def _groups(rooms, patch, rules):
    nearby = sorted(rooms, key=lambda r: (patch.distance(r.envelope), r.id))
    seen = set()
    for anchor in nearby[:10]:
        if patch.distance(anchor.envelope) > rules.door_width:
            break
        yield [anchor]
        a, b, face, back = _span(anchor.envelope.bounds, anchor.front)
        for other in rooms:
            if other is anchor or other.front != anchor.front:
                continue
            c, d, side, far = _span(other.envelope.bounds, other.front)
            pair = tuple(sorted((anchor.id, other.id)))
            if pair in seen or abs(face-side) > LENGTH_TOL or abs(back-far) > rules.partition:
                continue
            if min(abs(a-d), abs(c-b)) <= rules.partition + LENGTH_TOL:
                seen.add(pair)
                yield [anchor, other] if a < c else [other, anchor]


def _extensions(floor, layout, group, patch):
    front = group[0].front
    a, b, face, back = _span(unary_union([r.envelope for r in group]).bounds, front)
    lo, hi, _, target = _span(patch.bounds, front)
    signed_face = -face if front in ("N", "E") else face
    initial = (a, b, back-signed_face)
    margin = floor.rules.partition
    limits = (min(a, lo-margin), max(b, hi+margin), max(initial[2], target-signed_face+margin))
    # 冻结邻域外的净房，允许新旧两间共用一层隔墙，最后逐间校验墙厚。
    excluded = {r.id for r in group}
    frozen = [r for r in layout.rooms if r.id not in excluded]
    local = strip(front, limits[0], limits[1], face, limits[2])
    blocked = [r.net for r in frozen if r.net.intersects(local)]
    space = floor.boundary.difference(unary_union([floor.fixed, floor.public, layout.corridor, *blocked]))
    prepare(space)

    def fits(v):
        rect = strip(front, v[0], v[1], face, v[2])
        return space.covers(rect) or rect.difference(space).area < 1e-9

    seen = set()
    for order in ((0, 1, 2), (2, 0, 1)):
        v = list(initial)
        for axis in order:
            if v[axis] == limits[axis]:
                continue
            good, bad = v[axis], limits[axis]
            v[axis] = bad
            if not fits(v):
                while abs(good-bad) > 1e-6:
                    v[axis] = (good+bad)/2
                    if fits(v):
                        good = v[axis]
                    else:
                        bad = v[axis]
                v[axis] = good
            if tuple(v) not in seen and tuple(v) != initial:
                seen.add(tuple(v))
                yield front, face, *v


def _divisions(width, depth, rules, old_beds, size):
    """比较扩间、并房和沿门侧重新分隔，先检查扣墙后的床位净面积。"""
    types = (1, 2, 3) if rules.allow_residual_triples else (1, 2)
    minimum = {n: min_width(depth, n, rules) for n in types}
    net_depth = depth-rules.corridor_wall-rules.partition
    if 3 in minimum and net_depth >= 2*rules.bed_length:
        opposite = max(2*rules.bed_width+rules.bed_access, 3*rules.area_per_bed/net_depth)
        minimum[3] = min(minimum[3] or float("inf"), opposite+2*rules.partition+.00004)
    for count in range(1, size+2):
        total = width+(count-1)*rules.partition
        for mix in product(types, repeat=count):
            if sum(mix) <= old_beds or any(minimum[n] is None for n in mix):
                continue
            spare = total-sum(minimum[n] for n in mix)
            if spare < 0:
                continue
            widths = [minimum[n]+spare/count for n in mix]
            yield zip(mix, widths)
            if count > 1 and spare > .01:
                for end in (0, count-1):
                    yield zip(mix, [minimum[n]+(spare if i == end else 0) for i,n in enumerate(mix)])


def _best_change(floor, layout, patch, corridor, deadline):
    options = []
    for group in _groups(layout.rooms, patch, floor.rules):
        if time.monotonic() >= deadline:
            break
        old_beds = sum(r.count for r in group)
        for front, face, a, b, depth in _extensions(floor, layout, group, patch):
            for split in _divisions(b-a, depth, floor.rules, old_beds, len(group)):
                rooms, start = [], a
                for n, width in split:
                    room = make_room(floor, front, start, face, width, depth, n, corridor=corridor)
                    if room is None:
                        break
                    rooms.append(room)
                    start += width-floor.rules.partition
                else:
                    used = unary_union([r.envelope for r in rooms]).intersection(patch).area
                    if used <= AREA_TOL:
                        continue
                    rank = (sum(r.count for r in rooms)-old_beds, -sum(r.shape_cost for r in rooms),
                            used, -sum(r.count==3 for r in rooms),
                            -len(group), sum(r.net.area for r in rooms))
                    options.append((rank, group, rooms))
    # 空余处也可能独立开门。只搜索标记周边，候选必须实际使用本处余地。
    if patch.area > AREA_TOL and time.monotonic() < deadline:
        neighborhood = patch.envelope.buffer(floor.rules.bed_length, join_style=2)
        blocked = unary_union([floor.boundary.difference(neighborhood), *(r.envelope for r in layout.rooms)])
        new_rooms, _ = generate(floor, layout.corridor, min(deadline, time.monotonic()+1),
                                count_types=(1,2,3) if floor.rules.allow_residual_triples else (1,2),
                                extra_blocked=blocked)
        for room in new_rooms:
            used = room.net.intersection(patch).area
            if used > AREA_TOL:
                options.append(((room.count,-room.shape_cost,used,-int(room.count==3),0,room.net.area),[],[room]))
    for _, group, rooms in sorted(options, key=lambda v: v[0], reverse=True):
        remove = {r.id for r in group}
        frozen = [r for r in layout.rooms if r.id not in remove]
        serial = len(layout.rooms)
        taken = {r.id for r in layout.rooms}
        for i, room in enumerate(rooms):
            if i < len(group):
                room.id = group[i].id
            else:
                while f"R{serial:03d}" in taken:
                    serial += 1
                room.id = f"R{serial:03d}"
                taken.add(room.id)
        candidate = Layout(sorted(frozen+rooms, key=lambda r:r.id), layout.corridor, layout.centerlines)
        if validate(floor, candidate)["passed"]:
            return candidate
        if time.monotonic() >= deadline:
            break
    return layout


def refine_marks(floor, layout, marks, seconds, progress=None):
    if not marks or not validate(floor, layout)["passed"]:
        raise ValueError("标记重排需要有效标记和已通过校验的原方案")
    started = time.monotonic()
    deadline = started+seconds
    corridor = layout.corridor.buffer(LENGTH_TOL)
    prepare(corridor)
    current = Layout(list(layout.rooms), layout.corridor, layout.centerlines, dict(layout.diagnostics))
    changes = []
    for i, mark in enumerate(marks):
        limit = time.monotonic()+max(0, deadline-time.monotonic())/(len(marks)-i)
        target = shape(mark["geometry"])
        before = current
        for _ in range(4):
            if time.monotonic() >= limit:
                break
            free = target.difference(unary_union([r.envelope for r in current.rooms]))
            if free.area <= AREA_TOL:
                break
            trial = _best_change(floor, current, free, corridor, limit)
            if trial is current:
                break
            current = trial
        gain = sum(r.count for r in current.rooms) - sum(r.count for r in before.rooms)
        touched = sorted(r.id for r in current.rooms if all(r is not prev for prev in before.rooms))
        remaining = target.difference(unary_union([r.envelope for r in current.rooms])).area
        changes.append(dict(number=mark["number"], gain=gain, room_ids=touched,
                            before_m2=target.area, after_m2=remaining))
        if progress:
            progress(dict(stage=f"标记 {mark['number']} 复核完成，增加 {gain} 床", elapsed_seconds=time.monotonic()-started,
                          beds=sum(r.count for r in current.rooms)))
    current.diagnostics = dict(layout.diagnostics, refinement=dict(seconds=time.monotonic()-started,
                               marked_changes=changes, global_optimum_proven=False))
    return current
