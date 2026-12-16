"""通过尺寸筛选后先保床位，再减少狭长房和过长的门前空段。"""

from bisect import bisect_right
from collections import defaultdict
import math
import time

import numpy as np
from pyscipopt import Model, quicksum
from shapely import STRtree


def score(rooms):
    return sum(r.count for r in rooms), -sum(r.shape_cost for r in rooms), sum(r.net.area for r in rooms)


def allocation_bounds(room, partition):
    x, y, xx, yy = room.envelope.bounds
    half = partition/2
    return (x+(0 if room.front == "W" else half),
            y+(0 if room.front == "S" else half),
            xx-(0 if room.front == "E" else half),
            yy-(0 if room.front == "N" else half))


def greedy(rooms, rules):
    if not rooms:
        return [], dict(greedy_beds=0)
    bounds = np.array([allocation_bounds(r, rules.partition) for r in rooms])
    area = (bounds[:, 2]-bounds[:, 0])*(bounds[:, 3]-bounds[:, 1])
    tree = STRtree([r.envelope for r in rooms])
    orders = [sorted(range(len(rooms)), key=lambda i: (-rooms[i].count/area[i], -rooms[i].count, i)),
              sorted(range(len(rooms)), key=lambda i: (rooms[i].shape_cost, -rooms[i].count/area[i], i)),
              sorted(range(len(rooms)), key=lambda i: (rooms[i].front, round(bounds[i, 1], 4), bounds[i, 0], -rooms[i].count/area[i])),
              sorted(range(len(rooms)), key=lambda i: (rooms[i].front, round(bounds[i, 0], 4), bounds[i, 1], -rooms[i].count/area[i]))]
    best = []
    neighbor_cache = {}
    def neighbors(i):
        if i not in neighbor_cache:
            js = tree.query(rooms[i].envelope)
            overlap = np.minimum(bounds[js, 2:], bounds[i, 2:])-np.maximum(bounds[js, :2], bounds[i, :2])
            neighbor_cache[i] = js[np.all(overlap > 1e-6, axis=1)]
        return neighbor_cache[i]

    def retain(selected):
        nonlocal best
        regular = [rooms[i] for i in selected if rooms[i].count <= 2]
        fraction = sum(r.count == 1 for r in regular)/max(1, len(regular))
        allowed = (rules.single_fraction_min <= fraction <= rules.single_fraction_max
                   if regular else rules.allow_residual_triples)
        if allowed and score([rooms[i] for i in selected]) > score([rooms[i] for i in best]):
            best = selected

    for order in orders:
        blocked = np.zeros(len(rooms), dtype=bool)
        selected = []
        for i in order:
            if blocked[i]:
                continue
            selected.append(i)
            blocked[neighbors(i)] = True
        retain(selected)
    # 同一门侧的候选形成区间图，可用动态规划精确选择混合宽度及深度的切分。
    groups = defaultdict(list)
    for i, room in enumerate(rooms):
        face = bounds[i, {"S": 1, "N": 3, "W": 0, "E": 2}[room.front]]
        groups[room.front, round(face, 5)].append(i)
    group_orders = [sorted(groups), sorted(groups, key=lambda k: (k[0] in ("N", "S"), k))]
    wall = rules.corridor_wall+rules.partition/2
    for cap in (wall+rules.bed_length+rules.bed_access+.0002,
                wall+math.sqrt(2*rules.area_per_bed)+.05,
                wall+math.sqrt(2*rules.area_per_bed)+.4,
                wall+rules.bed_length*2+.0002):
        for order in group_orders:
            blocked = np.zeros(len(rooms), dtype=bool)
            selected = []
            for limit in (cap, math.inf):
                for key in order:
                    axis = 0 if key[0] in ("N", "S") else 1
                    other = 1-axis
                    candidates = [i for i in groups[key] if not blocked[i]
                                  and bounds[i, other+2]-bounds[i, other] <= limit]
                    candidates.sort(key=lambda i: (bounds[i, axis+2], bounds[i, axis], i))
                    ends = [bounds[i, axis+2] for i in candidates]
                    dp, parents, picked = [(0, 0, 0, 0)], [], []
                    for k, i in enumerate(candidates):
                        p = bisect_right(ends, bounds[i, axis]+1e-6, 0, k)
                        value = (dp[p][0]+rooms[i].count, dp[p][1]-rooms[i].shape_cost,
                                 dp[p][2]-area[i], dp[p][3]+rooms[i].net.area)
                        take = value > dp[-1]
                        dp.append(value if take else dp[-1])
                        parents.append(p)
                        picked.append(take)
                    at = len(candidates)
                    chosen = []
                    while at:
                        if picked[at-1]:
                            chosen.append(candidates[at-1])
                            at = parents[at-1]
                        else:
                            at -= 1
                    for i in chosen:
                        selected.append(i)
                        blocked[neighbors(i)] = True
            retain(selected)
    return best, dict(greedy_beds=sum(rooms[i].count for i in best),
                      orders=len(orders)+len(group_orders)*4, interval_dp=True)


def conflict_cliques(rooms, deadline, partition):
    """矩形交叠图的扫描线覆盖，比逐对建立互斥约束少很多。"""
    bounds = [allocation_bounds(r, partition) for r in rooms]
    events = []
    for i, (x, y, xx, yy) in enumerate(bounds):
        events.extend(((round(x+1e-6, 6), 1, i), (round(xx-1e-6, 6), -1, i)))
    events.sort()
    active, cliques = set(), set()
    at = 0
    while at < len(events):
        if time.monotonic() >= deadline:
            return None
        x = events[at][0]
        added = False
        while at < len(events) and events[at][0] == x:
            _, action, i = events[at]
            if action < 0:
                active.discard(i)
            else:
                active.add(i)
                added = True
            at += 1
        if not added or len(active) < 2:
            continue
        vertical = []
        for i in active:
            vertical.extend(((round(bounds[i][1]+1e-6, 6), 1, i),
                             (round(bounds[i][3]-1e-6, 6), -1, i)))
        cover, last_added = set(), False
        for _, action, i in sorted(vertical):
            if action > 0:
                cover.add(i)
                last_added = True
            else:
                if last_added and len(cover) > 1:
                    cliques.add(frozenset(cover))
                cover.discard(i)
                last_added = False
    ordered = sorted(cliques, key=lambda c: (-len(c), tuple(sorted(c))))
    maximal, postings = [], defaultdict(list)
    for clique in ordered:
        if time.monotonic() >= deadline:
            return None
        rare = min(clique, key=lambda i: len(postings[i]))
        if any(clique <= maximal[j] for j in postings[rare]):
            continue
        j = len(maximal)
        maximal.append(clique)
        for i in clique:
            postings[i].append(j)
    return maximal


def select(rooms, floor, deadline, seed=0, incumbent=None):
    start = time.monotonic()
    initial, info = greedy(rooms, floor.rules) if incumbent is None else (incumbent, {})
    if incumbent is not None and rooms and time.monotonic() < deadline-.1:
        # 已有房间只是保底解。先快速利用新候选，防止后续互斥建模到期时
        # 把能够立即找到的可行增床一起丢弃。
        alternative, info = greedy(rooms, floor.rules)
        incumbent_score = score([rooms[i] for i in incumbent])
        if score([rooms[i] for i in alternative]) > incumbent_score:
            initial = alternative
        info.update(incumbent_beds=incumbent_score[0],
                    warm_start_beds=sum(rooms[i].count for i in initial))
    if not rooms or time.monotonic() >= deadline:
        return [rooms[i] for i in initial], dict(**info, status="仅贪心候选")
    cliques = conflict_cliques(rooms, min(deadline-1, start+8), floor.rules.partition)
    if cliques is None or time.monotonic() >= deadline:
        return [rooms[i] for i in initial], dict(**info, status="建模预算到期，保留已验证候选")
    model = Model("独立可变房间选择")
    model.hideOutput()
    model.setIntParam("parallel/maxnthreads", 1)
    model.setIntParam("presolving/maxrounds", 2)
    model.setIntParam("randomization/randomseedshift", seed)
    # 所选净面积之和不超过全层面积，故一床的权重始终高于全部形状扣分及面积奖励。
    area = floor.available.area
    unit = 1 + area * max(r.shape_cost / r.net.area for r in rooms)
    variables = [model.addVar(vtype="B", obj=r.count*unit-r.shape_cost+.001*r.net.area/(area+1), name=f"r{i}")
                 for i, r in enumerate(rooms)]
    for clique in cliques:
        model.addCons(quicksum(variables[i] for i in sorted(clique)) <= 1)
    regular = quicksum(variables[i] for i, r in enumerate(rooms) if r.count <= 2)
    singles = quicksum(variables[i] for i, r in enumerate(rooms) if r.count == 1)
    model.addCons(singles >= floor.rules.single_fraction_min*regular)
    model.addCons(singles <= floor.rules.single_fraction_max*regular)
    model.setMaximize()
    solution = model.createSol()
    for i in initial:
        model.setSolVal(solution, variables[i], 1)
    model.addSol(solution)
    remaining = deadline-time.monotonic()
    if remaining <= .02:
        return [rooms[i] for i in initial], dict(**info, status="建模预算到期，保留已验证候选",
                                               candidates=len(rooms), cliques=len(cliques))
    model.setRealParam("limits/time", remaining)
    model.optimize()
    if model.getNSols():
        selected = [r for r, var in zip(rooms, variables) if model.getVal(var) > .5]
    else:
        selected = [rooms[i] for i in initial]
    return selected, dict(**info, status=str(model.getStatus()), candidates=len(rooms),
                          cliques=len(cliques), seconds=time.monotonic()-start,
                          candidate_pool_gap=float(model.getGap()),
                          global_optimum_proven=False)
