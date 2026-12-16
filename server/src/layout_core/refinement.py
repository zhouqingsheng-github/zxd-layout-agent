"""由剩余空间驱动的大邻域重排：移动、撤除或新增通路并重组周边房间。

通路、候选和整数选择使用本项目的几何合同；不导入上游研究代码或旧排房实现。
搜索工作状态与已验证最好方案分离；中间探索不替换交付方案。
"""

from dataclasses import replace
import math
import time

import numpy as np
import shapely
from shapely.geometry import LineString, box
from shapely.ops import unary_union

from .candidates import generate
from .desks import desks_for
from .furnishing import make_room
from .corridor_search import door_connected, moving_proposals, pruning_proposals
from .model import Layout, parts
from .room_shape import MAX_ENTRY_GAP, conforms, entry_gap
from .routing import RoutingGrid
from .selection import greedy, score, select
from .validation import AREA_TOL, LENGTH_TOL, corridor_envelope, metrics, quality_key, topology, validate


def pockets(floor, layout):
    """先用形态收缩拆开细长连缝，避免一个连通分量把全层余量混在一起。"""
    occupied = unary_union([layout.corridor]+[r.envelope for r in layout.rooms])
    unused = floor.available.difference(occupied)
    radius = max(floor.rules.bed_access, floor.rules.bed_width*.8)
    cores = sorted(parts(unused.buffer(-radius, join_style=2)),
                   key=lambda p: (-p.area, p.bounds))
    return [p for p in cores if p.area >= floor.rules.bed_width*floor.rules.bed_access]


def column_zones(floor):
    """柱体只用于定位周边重排窗口，不计为可用空间。"""
    return sorted(parts(floor.columns), key=lambda p: p.bounds)


def _capacity_candidates(floor, layout):
    """不动走廊和房界，比较增床与缩短入门空距的摆法。"""
    corridor = layout.corridor.buffer(LENGTH_TOL)
    for room in layout.rooms:
        x, y, xx, yy = room.envelope.bounds
        a, b, depth = (x, xx, yy-y) if room.front in ("N", "S") else (y, yy, xx-x)
        face = {"N": yy, "S": y, "E": xx, "W": x}[room.front]
        for count in (room.count + 1, room.count):
            if count == room.count and entry_gap(room) <= MAX_ENTRY_GAP:
                continue
            if count > 3 or (count == 3 and not floor.rules.allow_residual_triples):
                continue
            if room.net.area + AREA_TOL < count * floor.rules.area_per_bed:
                continue
            proposal = make_room(floor, room.front, a, face, b-a, depth, count, corridor=corridor)
            if proposal and proposal.envelope.symmetric_difference(room.envelope).area <= AREA_TOL:
                yield proposal


def _branch_networks(floor, layout, pocket, grid):
    """连接已有中心线，追加穿过剩余区的支路；闭环要求仍交独立校验。"""
    target = pocket.representative_point()
    node = grid.nearest((target.x, target.y), 2.0)
    if node is None:
        return
    distance = shapely.distance(shapely.points(grid.coords), layout.centerlines)
    source_ids = grid.ids[distance < 1e-5]
    if not len(source_ids):
        return
    target_xy = grid.points[node]
    ordered = sorted(source_ids.tolist(),
                     key=lambda i: (float(np.abs(grid.points[i]-target_xy).sum()), i))
    source = ordered[0]
    connector = grid.path(source, node)
    if len(connector) < 2:
        return
    x, y, xx, yy = pocket.bounds
    for axis in (0, 1):
        paths = [connector]
        for value in ((x, xx) if axis == 0 else (y, yy)):
            xy = target_xy.copy()
            xy[axis] = value
            end = grid.nearest(xy, 1.0)
            if end is not None and end != node:
                paths.append(grid.path(node, end))
        if floor.rules.require_loop:
            # 另一端也接入原路网，不能通过关闭闭环检查获得可行结果。
            other = next((i for i in ordered
                          if np.abs(grid.points[i]-grid.points[source]).sum()
                          > floor.rules.corridor_width*3), None)
            if other is None:
                continue
            paths.append(grid.path(node, other))
        segments = [LineString(grid.points[path]).simplify(1e-7)
                    for path in paths if len(path) > 1]
        network = unary_union([layout.centerlines, *segments])
        corridor = corridor_envelope(network, floor.rules.corridor_width)
        if corridor.geom_type != "Polygon" or corridor.difference(floor.available).area > AREA_TOL:
            continue
        if corridor.difference(layout.corridor).area < floor.rules.corridor_width*.25:
            continue
        yield corridor, network, {"operator": "局部通路与房间联合重排",
                                  "branch_axis": "横向" if axis == 0 else "纵向"}


def _neighborhood(floor, layout, pocket, corridor):
    center = pocket.representative_point()
    x, y, xx, yy = pocket.bounds
    # 房间最小品质由 Rules 决定；此窗口大小仅限定一次重排的计算范围。
    half_x = min(10.0, max(5.0, (xx-x)/2+3.0))
    half_y = min(10.0, max(5.0, (yy-y)/2+3.0))
    region = box(center.x-half_x, center.y-half_y, center.x+half_x, center.y+half_y)
    # 用变化分量的矩形计算窗口，避免 CAD 近重合边在尖角缓冲时产生数值警告。
    # 只忽略低于既有面积容差的残片；真实提案几何及最终全层验收均不裁减。
    changed = [p for p in parts(corridor.symmetric_difference(layout.corridor)) if p.area > AREA_TOL]
    if changed:
        windows = [box(x-3, y-3, xx+3, yy+3) for x, y, xx, yy in (p.bounds for p in changed)]
        region = region.union(unary_union(windows)).intersection(floor.boundary)
    frozen, removed = [], []
    for room in layout.rooms:
        if (room.envelope.intersection(region).area > AREA_TOL
                or not door_connected(room, corridor, floor.rules.door_width)):
            removed.append(room)
        else:
            frozen.append(room)
    # 整间释放跨窗房间，禁止把边界切过的半间房作为重排单元。
    region = unary_union([region]+[r.envelope for r in removed]).intersection(floor.boundary)
    protected = unary_union([floor.fixed.intersection(region)]
                            +[r.envelope.intersection(region) for r in frozen if r.envelope.intersects(region)])
    # 仅裁剪临时计算窗口，不修改输入或落盘边界；最终始终用原始 floor 独立验收。
    local_floor = replace(floor, boundary=region, fixed=protected,
                          columns=floor.columns.intersection(region), public=floor.public.intersection(region))
    return local_floor, frozen, removed, region


def _reshape(floor, layout, end, seed):
    """旧版超长房不作保底。先补原走廊两侧空位，再允许重新切分相邻房。"""
    start = time.monotonic()
    kept = [r for r in layout.rooms if conforms(r) and r.desks]
    blocked = unary_union([r.envelope for r in kept])
    extra, _ = generate(floor, layout.corridor, start+(end-start)*.25,
                        extra_blocked=blocked, max_depth_levels=8)
    ids, _ = greedy(extra, floor.rules)
    base = kept+[extra[i] for i in ids]
    candidate = Layout(base, layout.corridor, layout.centerlines, dict(layout.diagnostics))
    valid = base and validate(floor, candidate, enforce_shape=True)["passed"]
    pool, _ = generate(floor, layout.corridor, start+(end-start)*.56, max_depth_levels=5)
    chosen, _ = select(base+pool, floor, end, seed, incumbent=list(range(len(base))) if valid else None)
    proposal = replace(candidate, rooms=chosen)
    if chosen and validate(floor, proposal, enforce_shape=True)["passed"]:
        return proposal
    if valid:
        return candidate
    raise ValueError("原通路下未找到满足房间比例和床型要求的组合，请重新生成整层方案")


def refine(floor, layout, seconds=60, seed=0, progress=None, *, priority_zone=None):
    if not math.isfinite(seconds) or seconds < 5:
        raise ValueError("邻域重排预算至少为5秒")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ValueError("种子必须是非负整数")
    initial_check = validate(floor, layout)
    if not initial_check["passed"]:
        raise ValueError("只允许从通过独立几何校验的方案开始重排")
    started = time.monotonic()
    deadline = started+seconds
    columns = column_zones(floor)
    priority = None
    if priority_zone is not None:
        zones = {f"P{i}": p for i,p in enumerate(pockets(floor, layout), 1)}
        zones.update({f"C{i}": p for i,p in enumerate(columns, 1)})
        priority = zones.get(priority_zone)
        if priority is None:
            raise ValueError("优先区域不属于当前基线")
    best = Layout.from_dict(layout.to_dict())
    initial_metrics = metrics(floor, best)
    for room in best.rooms:
        room.desks = desks_for(room, floor.rules.bed_access)
        if room.id in initial_check["desk_issues"]:
            room.desks = ()
    trace, accepted, trials = [], 0, 0
    work_moves, pruned, released_targets = 0, 0, []
    grid = None
    visited = set()
    seen_working = set()

    def notify(stage, **data):
        event = dict(stage=stage, elapsed_seconds=round(time.monotonic()-started, 3), **data)
        trace.append(event)
        if progress:
            progress(event)

    notify("剩余空间重排开始", beds=score(layout.rooms)[0], seconds=seconds)
    rebuild = set(initial_check["shape_violations"]) | set(initial_check["desk_issues"])
    if rebuild:
        best = _reshape(floor, best, started+min(24, seconds*.46), seed)
        notify("重新切分狭长房和缺桌房间", affected=len(rebuild), beds=score(best.rooms)[0])
    working = best
    best_score = score(best.rooms)
    best_measurements = metrics(floor, best) if rebuild else initial_metrics
    best_quality = quality_key(best_measurements)
    if priority_zone is None:
        upgrades = list(_capacity_candidates(floor, best))
        if upgrades:
            pool = best.rooms + upgrades
            chosen, _ = select(pool, floor, min(deadline-1, time.monotonic()+1), seed,
                               incumbent=list(range(len(best.rooms))))
            trial = Layout(chosen, best.corridor, best.centerlines, dict(best.diagnostics))
            if score(chosen) > best_score and validate(floor, trial, enforce_shape=True)["passed"]:
                best = working = trial
                best_measurements = metrics(floor, best)
                best_quality = quality_key(best_measurements)
                best_score = score(chosen)
                accepted += 1
            notify("原房界内比较床位摆法", candidates=len(upgrades), best_beds=best_score[0])
    pruning_end = min(deadline-4, started+min(6.0, seconds*.12))
    while time.monotonic() < pruning_end:
        changed = False
        for corridor, network, operator in pruning_proposals(floor, working, pruning_end):
            candidate = Layout(list(working.rooms), corridor, network, dict(working.diagnostics))
            check = validate(floor, candidate)
            if not check["passed"]:
                continue
            released_targets.extend(parts(working.corridor.difference(corridor)))
            working = candidate
            pruned += 1
            changed = True
            notify("搜索工作通路简化", **operator, beds=score(working.rooms)[0],
                   corridor_m2=corridor.area, committed=False)
            break
        if not changed:
            break
    inset = floor.available.buffer(-floor.rules.corridor_width/2+LENGTH_TOL*2, join_style=2)
    navigable = unary_union([region for region in parts(inset) if region.intersects(working.centerlines)])
    def route_reachable(pocket):
        return navigable.covers(pocket.representative_point())
    seen_working.add(working.centerlines.normalize().wkb)
    while time.monotonic() < deadline-3:
        demands = sorted(pockets(floor, working)+released_targets,
                         key=lambda p: (not route_reachable(p), -p.area, p.bounds))
        # 现有搜索处理完空余区域后，再尝试柱旁重组。指定优先区只改变首轮顺序。
        demands.extend(columns)
        if priority is not None:
            demands.insert(0,priority)
            priority = None
        target = next((p for p in demands
                       if tuple(round(v, 1) for v in p.bounds) not in visited), None)
        if target is None:
            break
        key = tuple(round(v, 1) for v in target.bounds)
        visited.add(key)
        base = working
        around_column = any(target is column for column in columns)
        reachable = not around_column and route_reachable(target)
        target_deadline = min(deadline-2, time.monotonic()+max(5.0, min(12.0, (deadline-time.monotonic())*.3)))
        def proposals():
            nonlocal grid
            yield base.corridor, base.centerlines, {"operator": "共享剩余区房间重排"}
            if not reachable:
                return
            if time.monotonic() < target_deadline-4:
                if grid is None:
                    grid = RoutingGrid(floor)
                yield from _branch_networks(floor, base, target, grid)
            yield from moving_proposals(floor, base, target, target_deadline, limit=6, localize=True)
        notify("柱旁房间重排" if around_column else "剩余区提案",
               core_area_m2=0 if around_column else target.area, bounds=list(target.bounds),
               movable_corridors=reachable, best_beds=best_score[0],
               route_reachable=reachable,
               note="柱体原位保留，重组相邻房间" if around_column else
                    None if reachable else "当前净宽通路模型未连通；仍尝试相邻房间重组，不认定空间不可利用")
        for corridor, network, operator in proposals():
            if time.monotonic() >= min(deadline-3, target_deadline):
                break
            route_check = topology(network, floor.rules.corridor_width)
            if not route_check["connected"] or (floor.rules.require_loop and not route_check["loop_ok"]):
                notify("跳过不满足通路约束的提案", **operator)
                continue
            local_floor, frozen, removed, region = _neighborhood(floor, base, target, corridor)
            # 追加通路改变邻域内房间，只有仍完整合法的旧房才可作为热启动。
            retained = [r for r in removed
                        if r.envelope.difference(r.door).intersection(corridor).area <= AREA_TOL
                        and door_connected(r, corridor, floor.rules.door_width)]
            remaining = deadline-time.monotonic()
            per_trial = min(5.0, remaining)
            trial_end = min(deadline-2, target_deadline, time.monotonic()+per_trial)
            candidates, generation = generate(local_floor, corridor,
                                               min(trial_end-1, time.monotonic()+per_trial*.4))
            initial = list(range(len(candidates), len(candidates)+len(retained)))
            candidates.extend(retained)
            selected, choosing = select(candidates, floor, trial_end, seed+trials,
                                        incumbent=initial)
            supplemental = 0
            if floor.rules.allow_residual_triples and time.monotonic() < trial_end-.15:
                blocked = unary_union([room.envelope for room in selected])
                triples, _ = generate(local_floor, corridor, min(trial_end, time.monotonic()+.4),
                                      count_types=(3,), extra_blocked=blocked)
                extra, _ = greedy(triples, floor.rules)
                selected.extend(triples[index] for index in extra)
                supplemental = sum(triples[index].count for index in extra)
            proposal = Layout(frozen+selected, corridor, network, dict(base.diagnostics))
            candidate_score = score(proposal.rooms)
            gain = candidate_score[0]-best_score[0]
            deficit = -gain
            saved = working.corridor.area-corridor.area
            work_key = network.normalize().wkb
            can_explore = (0 <= deficit <= 2 and time.monotonic() < deadline-10
                           and saved >= max(2.0, deficit*floor.rules.area_per_bed*1.5)
                           and work_key not in seen_working)
            if gain < 0 and not can_explore:
                # 床位严格优先。这类提案既不能改善交付方案，也不满足既有
                # 中间探索条件，无需再花时间全层验收；绝不保存为可行结果。
                trials += 1
                notify("跳过无改进可能的提案", trial=trials, **operator,
                       beds=candidate_score[0], best_beds=best_score[0], gain_beds=gain,
                       accepted=False, working_accepted=False, validated=False)
                continue
            check = validate(floor, proposal)
            candidate_metrics = metrics(floor, proposal) if check["passed"] and gain >= 0 else None
            candidate_quality = quality_key(candidate_metrics) if candidate_metrics else None
            better = candidate_quality is not None and candidate_quality > best_quality
            trials += 1
            if better:
                best = proposal
                best_score = candidate_score
                best_quality = candidate_quality
                best_measurements = candidate_metrics
                working = proposal
                accepted += 1
                seen_working.add(network.normalize().wkb)
                if gain > 0:
                    visited.clear()
            else:
                # 允许限量试探更省通路的中间状态，交付仍保留独立验收过的最好方案。
                if (check["passed"] and 0 <= deficit <= 2 and time.monotonic() < deadline-10
                        and saved >= max(2.0, deficit*floor.rules.area_per_bed*1.5)
                        and work_key not in seen_working):
                    released_targets.extend(p for p in parts(base.corridor.difference(corridor)) if p.area >= .5)
                    working = proposal
                    seen_working.add(work_key)
                    work_moves += 1
            notify("邻域重排结果", trial=trials, **operator, released_rooms=len(removed),
                   frozen_rooms=len(frozen), beds=score(proposal.rooms)[0], gain_beds=gain,
                   accepted=better, valid=check["passed"], errors=check["errors"][:3],
                   region_bounds=list(region.bounds), generation=generation, choosing=choosing,
                   added_corridor_m2=corridor.difference(base.corridor).area,
                   supplemental_triple_beds=supplemental, best_beds=best_score[0],
                   working_accepted=working is proposal,
                   small_leftover_m2=candidate_metrics["small_leftover_m2"] if candidate_metrics else None)
        # 接受后重新检测剩余区；未接受则继续下一个真实剩余区。
    # 旧图可能只剩细缝，没有足够大的搜索核心区。固定通路重新生成候选，
    # 把原方案作为保底解，避免在比较床型之前直接结束。
    if trials == 0 and priority_zone is None and time.monotonic() < deadline-3:
        start = time.monotonic()
        end = min(deadline-1, start+30)
        # 互斥建模有独立的时间预算，先比较三种典型进深及附近事件，
        # 避免大量几乎同尺寸的候选挤掉整数求解时间。
        pool, generation = generate(floor, best.corridor, start+(end-start)*.4, max_depth_levels=4)
        initial = list(range(len(pool), len(pool)+len(best.rooms)))
        pool.extend(best.rooms)
        chosen, choosing = select(pool, floor, end, seed, incumbent=initial)
        proposal = Layout(chosen, best.corridor, best.centerlines, dict(best.diagnostics))
        check = validate(floor, proposal)
        measured = metrics(floor, proposal) if check["passed"] else None
        better = measured is not None and quality_key(measured) > best_quality
        trials += 1
        if better:
            best = proposal
            best_measurements = measured
            accepted += 1
        notify("固定走廊比较单层、错位和上下铺", trial=trials, generation=generation, choosing=choosing,
               accepted=better, valid=check["passed"], best_beds=score(best.rooms)[0])
    best.rooms.sort(key=lambda r: (round(r.net.centroid.y, 4), round(r.net.centroid.x, 4)))
    for i, room in enumerate(best.rooms, 1):
        room.id = f"R{i:03d}"
    final = validate(floor, best, enforce_shape=True)
    if not final["passed"]:
        raise RuntimeError("重排结果未通过最终几何校验")
    elapsed = time.monotonic()-started
    best.diagnostics = dict(best.diagnostics, engine="候选剪枝与通路房间联合重排-0.4.3",
                            case_digest=floor.digest, budget_seconds=seconds, seed=seed,
                            elapsed_seconds=elapsed, trace=trace, progress=trace,
                            quality_priority=["实际床位最多", "减少狭长房和过长门前空段", "小于最低单床面积的零碎余量最少", "客房净面积最大"],
                            refinement=dict(engine="候选剪枝与通路房间联合重排-0.4.3",
                                            priority_zone=priority_zone,
                                            seconds=elapsed,
                                            budget_seconds=seconds, seed=seed, trials=trials,
                                            accepted=accepted, trace=trace,
                                            pruned_working_routes=pruned,
                                            exploratory_work_moves=work_moves,
                                            visited_pockets=len(visited),
                                            routing_grid=grid.stats if grid is not None else None,
                                            baseline_small_leftover_m2=initial_metrics["small_leftover_m2"],
                                            final_small_leftover_m2=best_measurements["small_leftover_m2"],
                                            baseline_beds=score(layout.rooms)[0],
                                            final_beds=score(best.rooms)[0]),
                            validation=final, global_optimum_proven=False, agent_enabled=False)
    return best
