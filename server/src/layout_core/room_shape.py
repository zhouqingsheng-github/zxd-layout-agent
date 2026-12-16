"""床位房设计约束。按扣墙后的净尺寸衡量，开间始终平行于房门所在墙。"""

MAX_ASPECT = 3.0
PREFERRED_ASPECT = 2.5
MAX_ENTRY_GAP = 2.5
MIN_BUNK_FRONTAGE = 1.8
EPS = 1e-5


def dimensions(room):
    x, y, xx, yy = room.net.bounds
    return (xx-x, yy-y) if room.front in ("N", "S") else (yy-y, xx-x)


def fits_shape(width, depth, bunk=False):
    return (min(width, depth) > 0 and max(width, depth) <= MAX_ASPECT * min(width, depth) + EPS
            and (not bunk or width + EPS >= MIN_BUNK_FRONTAGE))


def conforms(room):
    return fits_shape(*dimensions(room), bunk=room.bed_layout == "bunk")


def entry_gap(room):
    return min((room.door.distance(bed) for bed in room.beds), default=0.0)


def preference_cost(room):
    width, depth = dimensions(room)
    ratio = max(width, depth) / max(EPS, min(width, depth))
    return max(0., ratio-PREFERRED_ASPECT) + max(0., entry_gap(room)-MAX_ENTRY_GAP)


def violations(layout):
    return [r.id for r in layout.rooms if not conforms(r)]
