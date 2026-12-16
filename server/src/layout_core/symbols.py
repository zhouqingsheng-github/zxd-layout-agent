"""从排房结果生成床舱、桌椅和编号的显示几何。"""

from shapely.geometry import LineString, Point, Polygon, mapping
from .access import LADDER_WIDTH, bed_opening, landing, reachable_space
from .desks import desks_for
from .model import DESK_HEIGHT, LOFT_HEIGHT

UPPER_ELEVATION = 1.15


def bed_symbol(bed, room_net, opening=None):
    x,y,xx,yy=bed.bounds
    width,height=xx-x,yy-y
    if width>height:
        low=room_net.boundary.distance(Point(x,(y+yy)/2))
        high=room_net.boundary.distance(Point(xx,(y+yy)/2))
        head_left = opening == "E" if opening in ("E", "W") else low <= high + 1e-6
        origin=(x,y) if head_left else (xx,y)
        short=(0,height)
        along=(width,0) if head_left else (-width,0)
    else:
        low=room_net.boundary.distance(Point((x+xx)/2,y))
        high=room_net.boundary.distance(Point((x+xx)/2,yy))
        head_top = opening == "S" if opening in ("N", "S") else high <= low + 1e-6
        origin=(x,yy) if head_top else (x,y)
        short=(width,0)
        along=(0,-height) if head_top else (0,height)
    def xy(s,t):
        return (origin[0]+short[0]*s+along[0]*t,origin[1]+short[1]*s+along[1]*t)
    def rectangle(s,ss,t,tt,radius=0):
        outline=Polygon([xy(s,t),xy(ss,t),xy(ss,tt),xy(s,tt)])
        return outline.buffer(-radius,join_style=2).buffer(radius,quad_segs=6) if radius else outline
    pillow=rectangle(.18,.82,.06,.24,min(.04,min(width,height)*.04))
    cover=rectangle(.06,.94,.32,.96,.025)
    folds=[LineString([xy(.06,t),xy(.94,t)]) for t in (.32,.36)]
    return dict(pillow=pillow,cover=cover,folds=folds)


def _pod(bed, reachable, entry, radius, room_id, index, level, stacked, loft):
    x, y, xx, yy = bed.bounds
    opening = bed_opening(bed, reachable, entry, radius, stacked or loft)
    if not opening:
        raise ValueError(f"{room_id} 第 {index} 床找不到与房门相连的床舱入口")
    _, side, axis, normal, edge, start, stop, center, span, stand = opening
    def xy(t, inset=0):
        v = edge - normal * inset
        return [t, v] if axis == 0 else [v, t]
    left, right = center - span / 2, center + span / 2
    depth = (yy - y) if axis == 0 else (xx - x)
    outline = [xy(left), xy(start), xy(start, depth), xy(stop, depth), xy(stop), xy(right)]
    a, b = left, right
    ladder = []
    if stacked or loft:
        if side in ("S", "E"):
            a += LADDER_WIDTH
            ladder = [xy(left), xy(left,.08), xy(a,.08), xy(a)]
        else:
            b -= LADDER_WIDTH
            ladder = [xy(right), xy(right,.08), xy(b,.08), xy(b)]
    curtains = [[xy(t + sign * (b-a) * i * .026, .04 + .055 * (i % 2)) for i in range(6)]
                for t, sign in ((a, 1), (b, -1))]
    label_y = (y+yy)/2 + ((.18 if level == 2 else -.18) if stacked else 0)
    return dict(id=f"{room_id}-{index:02d}", number=f"{index:02d}", side=side, center=[(x+xx)/2, label_y],
                elevation=LOFT_HEIGHT if loft else UPPER_ELEVATION if level == 2 else 0, ladder=ladder,
                level=level, stacked=stacked, loft=loft, ladder_width=LADDER_WIDTH if ladder else 0,
                opening=[xy(left), xy(right)], stand=list(stand.coords[0]), outline=outline, curtains=curtains)


def desk_symbol(room_id, index, desk):
    return dict(id=f"{room_id}-{index:02d}", number=f"{index:02d}", side=desk.side,
                loft=desk.loft, height=DESK_HEIGHT, top=mapping(desk.top), chair=mapping(desk.chair))


def room_symbols(room, bed_access):
    """书桌与床号共用一个序号。床下有桌的单人间也需要床舱入口和梯位。"""
    desks = desks_for(room, bed_access)
    radius = bed_access / 2
    entry = landing(room, bed_access).centroid
    reachable = reachable_space(room, bed_access, desks)
    if reachable is None:
        raise ValueError(f"{room.id} 门内没有可达的床舱通道")
    symbols = []
    levels = room.levels
    uppers = [b for b, level in zip(room.beds, levels) if level == 2]
    for i, (bed, level) in enumerate(zip(room.beds, levels), 1):
        stacked = any(bed.equals(upper) for upper in uppers)
        desk = desks[i-1] if desks else None
        loft = bool(desk and desk.loft)
        pod = _pod(bed, reachable, entry, radius, room.id, i, level, stacked, loft) if room.count > 1 or loft else None
        if stacked:
            pod["pair"] = [f"{j+1:02d}" for j in sorted(range(room.count), key=lambda j: levels[j])
                           if bed.equals(room.beds[j])]
        symbol = bed_symbol(bed, room.net, pod["side"] if pod else None)
        if pod:
            symbol["pod"] = pod
        if desk:
            symbol["desk"] = desk_symbol(room.id, i, desk)
            symbol["desk"]["stand"] = pod["stand"] if loft else list(desk.clearance(bed_access).centroid.coords[0])
        symbols.append(symbol)
    return symbols, reachable.representative_point()


def display_symbol(value):
    return dict(value, pillow=mapping(value["pillow"]), cover=mapping(value["cover"]),
                folds=[mapping(line) for line in value["folds"]])
