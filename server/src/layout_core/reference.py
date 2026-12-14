"""从人工排房样例提炼的房型比例和空间组织指标。样例不替换项目几何与规则。"""

from shapely.geometry import Polygon, box

from .validation import AREA_TOL, metrics, validate


# 单人间尺寸图标注的净开间、净进深（米），门均位于开间侧。
SINGLE_SIZES = {"A": (2.03, 2.05), "C": (1.30, 3.20)}

# 普通排房建议、深度分析与用户明确要求的试排共用这组经验。
LAYOUT_LESSONS = (
    "沿可用外墙连续排房，进深充足时比较内部背靠背双排，共用隔墙，让同一走廊服务两侧房门。",
    "狭长区域沿长边排房，端部横向连通。遇到固定核心，沿其边缘衔接走廊，避开公共区。",
    "方正区域优先比较紧凑房型，转角、缺口和窄条带可转向或调整开间与进深，尝试用窄长单人间收口。",
    "房间可包柱或贴柱。柱体原位保留并扣除占地，尝试柱两侧分床或横竖错位摆床，床、门和通道均须避柱。",
)


def _paired_rows(layout, rules):
    """按相向房间的门侧、背侧实际重合段判定，统计参与房间数，避免一对多重复计数。"""
    shared, backs = set(), set()
    corridor = layout.corridor.buffer(.0001)
    for positive, negative, axis in (("E", "W", 0), ("N", "S", 1)):
        plus = [(r, r.envelope.bounds) for r in layout.rooms if r.front == positive]
        minus = [(r, r.envelope.bounds) for r in layout.rooms if r.front == negative]
        for a, ab in plus:
            for b, bb in minus:
                lo = max(ab[1-axis], bb[1-axis])
                hi = min(ab[3-axis], bb[3-axis])
                if hi-lo < rules.door_width:
                    continue
                left, right = ab[axis+2], bb[axis]
                if abs(right-left-rules.corridor_width) <= .0001:
                    gap = box(left, lo, right, hi) if axis == 0 else box(lo, left, hi, right)
                    if corridor.covers(gap):
                        shared.update((a.id, b.id))
                # 两间房门朝外，背墙重叠不超过共墙厚度，且相交部分确为墙。
                if -.0001 <= bb[axis+2]-ab[axis] <= rules.partition+.0001:
                    contact = a.envelope.intersection(b.envelope)
                    if not contact.is_empty and contact.bounds[3-axis]-contact.bounds[1-axis] >= rules.door_width:
                        backs.update((a.id, b.id))
    return len(shared), len(backs)


def measure(floor, layout):
    """只对已验收方案计数。柱边凹口和房内完整柱洞分开计，边界接近不推断外墙属性。"""
    check = validate(floor, layout)
    if not check["passed"]:
        raise ValueError("方案未通过独立几何校验，无法测算")
    m = metrics(floor, layout)
    if not m["beds"]:
        raise ValueError("方案中没有可测算的床位")
    shared, backs = _paired_rows(layout, floor.rules)
    wrapped, notched, perimeter = 0, 0, 0
    column_mix = {}
    room_types = dict.fromkeys(SINGLE_SIZES, 0)
    boundary = floor.boundary.boundary
    for room in layout.rooms:
        if room.envelope.distance(boundary) <= .02:
            perimeter += 1
        if any(Polygon(ring).intersection(floor.columns).area > AREA_TOL for ring in room.net.interiors):
            wrapped += 1
            key = str(room.count)
            column_mix[key] = column_mix.get(key, 0)+1
        elif box(*room.net.bounds).intersection(floor.columns).area > AREA_TOL:
            notched += 1
        if room.count == 1:
            x, y, xx, yy = room.net.bounds
            width, depth = (xx-x, yy-y) if room.front in ("N","S") else (yy-y, xx-x)
            for key, (w, d) in SINGLE_SIZES.items():
                if abs(width-w) <= .05 and abs(depth-d) <= .05:
                    room_types[key] += 1
    return dict(rooms=m["rooms"], beds=m["beds"], room_mix=m["room_mix"],
                available_m2=round(m["available_m2"], 3), net_m2=round(m["net_room_m2"], 3),
                utilization_pct=round(100*m["net_utilization"], 3),
                corridor_m2=round(m["corridor_m2"], 3), corridor_per_bed_m2=round(m["corridor_m2"]/m["beds"], 4),
                leftover_m2=round(m["leftover_m2"], 3), small_leftover_m2=round(m["small_leftover_m2"], 3),
                perimeter_rooms=perimeter, opposing_rooms=shared, back_to_back_rooms=backs,
                wrapped_column_rooms=wrapped, wrapped_room_mix=column_mix,
                column_notch_rooms=notched, similar_singles=room_types,
                geometry_passed=True, fire_review=check["fire_review"])


def comparison(floor, layout, trial):
    """只输出汇总数据，不带图纸坐标、路径、项目名和历史会话。"""
    return dict(
        reference=list(LAYOUT_LESSONS),
        reference_sizes_m=SINGLE_SIZES, min_area_per_bed_m2=floor.rules.area_per_bed,
        definitions="perimeter为距排房边界2厘米内；opposing为标准宽走廊两侧相向房间；back_to_back为背墙相接。两种房排统计均要求投影重合至少一个门宽。wrapped为净房内完整柱洞，notch为柱边凹口。similar按净开间、进深各差不超过5厘米判定。各类可能重合。",
        before=measure(floor,layout), trial=measure(floor,trial),
        limits="仅限本次限时搜索，未证明全局最优。余量含分散边角，不能按面积直接折算增床。")
