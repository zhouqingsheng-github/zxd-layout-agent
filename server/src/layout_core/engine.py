"""限时求解：整层通路搜索、可变切分、全局互斥选择及剩余区补房。"""

import math
import time

from shapely.ops import unary_union

from .candidates import generate
from .model import Layout
from .routing import RoutingGrid, configurations
from .selection import greedy, score, select
from .validation import metrics, quality_key, validate


def solve(floor, seconds=60, seed=0, progress=None):
    if not math.isfinite(seconds) or seconds < 10:
        raise ValueError("首版核心搜索预算至少为10秒")
    if not isinstance(seed, int) or seed < 0:
        raise ValueError("种子必须是非负整数")
    started = time.monotonic()
    deadline = started+seconds
    trace = []
    def notify(stage, **data):
        event = dict(stage=stage, elapsed_seconds=round(time.monotonic()-started, 3), **data)
        trace.append(event)
        if progress:
            progress(event)
    grid = RoutingGrid(floor)
    notify("自由空间图", **grid.stats)
    search_end = started+seconds*.66
    screening_end = started+seconds*.4
    best, pool, initial = None, [], []
    best_quality = None
    trials = 0
    screened = []
    # 先用一层候选比较各通路的排房潜力。这里仅作排序，未验收的粗筛结果
    # 不作为可用方案；避免逐个完整枚举，让后面的通路始终得不到预算。
    for config in configurations():
        if time.monotonic() >= screening_end and screened:
            break
        route = grid.corridor(*config)
        if route is None:
            continue
        corridor, centerlines, routing = route
        rooms, generation = generate(floor, corridor, screening_end, max_depth_levels=1)
        ids, choosing = greedy(rooms, floor.rules)
        trials += 1
        if ids:
            screened.append(dict(rooms=rooms, ids=ids, corridor=corridor, centerlines=centerlines,
                                 routing=routing, score=score([rooms[i] for i in ids]), trial=trials))
        notify("通路粗筛", trial=trials, beds=sum(rooms[i].count for i in ids),
               validated=False, generation=generation, choosing=choosing, routing=routing)
        if time.monotonic() >= deadline-2:
            break
    screened.sort(key=lambda item: item["score"], reverse=True)

    def consider(candidate, rooms, ids, stage, **data):
        nonlocal best, pool, initial, best_quality
        check = validate(floor, candidate)
        candidate_quality = quality_key(metrics(floor, candidate)) if check["passed"] and candidate.rooms else None
        better = candidate_quality is not None and (best_quality is None or candidate_quality > best_quality)
        notify(stage, beds=sum(r.count for r in candidate.rooms),
               accepted=bool(better), valid=check["passed"], errors=check["errors"][:3],
               **data)
        if better:
            best, pool, initial = candidate, rooms, ids
            best_quality = candidate_quality
        return check["passed"] and bool(candidate.rooms)

    # 为极短预算保留一个真正通过全量校验的粗筛方案；保护对象、闭环、出口
    # 和房间硬约束仍由同一个独立验收器检查，不能靠粗筛分数替代。
    for item in screened:
        candidate = Layout([item["rooms"][i] for i in item["ids"]], item["corridor"],
                           item["centerlines"], dict(routing=item["routing"]))
        if consider(candidate, item["rooms"], item["ids"], "粗筛方案验收", trial=item["trial"]):
            break
    for item in screened:
        if time.monotonic() >= search_end-.2:
            break
        rooms, generation = generate(floor, item["corridor"],
                                     min(search_end, time.monotonic()+max(3, seconds*.1)))
        ids, choosing = greedy(rooms, floor.rules)
        candidate = Layout([rooms[i] for i in ids], item["corridor"], item["centerlines"],
                           dict(routing=item["routing"]))
        consider(candidate, rooms, ids, "通路候选深化", trial=item["trial"], generation=generation,
                 choosing=choosing, routing=item["routing"])
    if best is None:
        raise ValueError("在预算内未找到通过独立几何校验的布局；不得把失败视为零床方案")
    if time.monotonic() < started+seconds*.86:
        selected, choosing = select(pool, floor, started+seconds*.86, seed, incumbent=initial)
        candidate = Layout(selected, best.corridor, best.centerlines, dict(best.diagnostics))
        check = validate(floor, candidate)
        candidate_quality = quality_key(metrics(floor, candidate)) if check["passed"] else None
        better = candidate_quality is not None and candidate_quality >= best_quality
        notify("整数互斥选择", beds=sum(r.count for r in selected), accepted=better,
               valid=check["passed"], errors=check["errors"][:3], choosing=choosing)
        if better:
            best = candidate
            best_quality = candidate_quality
    for kinds, fraction, stage in (((1, 2), .95, "剩余区单双人房"), ((3,), .98, "剩余区三人房")):
        if kinds == (3,) and not floor.rules.allow_residual_triples:
            continue
        end = started+seconds*fraction
        if time.monotonic() >= end-.2:
            continue
        frozen = list(best.rooms)
        blocked = unary_union([r.envelope for r in frozen])
        additional, generation = generate(floor, best.corridor, end, kinds, blocked)
        ids, choosing = greedy(additional, floor.rules)
        rooms = frozen+[additional[i] for i in ids]
        candidate = Layout(rooms, best.corridor, best.centerlines, dict(best.diagnostics))
        check = validate(floor, candidate)
        candidate_quality = quality_key(metrics(floor, candidate)) if check["passed"] else None
        if candidate_quality is not None and candidate_quality >= best_quality:
            best = candidate
            best_quality = candidate_quality
        notify(stage, frozen_regular_beds=sum(r.count for r in frozen if r.count <= 2),
               added_beds=sum(additional[i].count for i in ids) if check["passed"] else 0,
               valid=check["passed"], generation=generation)
    best.rooms.sort(key=lambda r: (round(r.net.centroid.y, 4), round(r.net.centroid.x, 4)))
    for i, room in enumerate(best.rooms, 1):
        room.id = f"R{i:03d}"
    final = validate(floor, best, enforce_shape=True)
    if not final["passed"]:
        raise RuntimeError("最终几何校验失败："+"；".join(final["errors"][:5]))
    best.diagnostics.update(engine="通路粗筛与可变切分-0.3.0", case_digest=floor.digest,
                            seed=seed, budget_seconds=seconds, elapsed_seconds=time.monotonic()-started,
                            topology_trials=trials, trace=trace, validation=final,
                            global_optimum_proven=False, agent_enabled=False,
                            quality_priority=["实际床位最多", "减少狭长房和过长门前空段", "小于最低单床面积的零碎余量最少", "客房净面积最大"],
                            limitations=["只搜索正交房间和离散通路候选，未证明全局最优",
                                         "当前图纸的实际出口及规范适用条件尚未完整录入",
                                         "三人房只补入已选单/双人房之外的剩余空间"])
    return best
