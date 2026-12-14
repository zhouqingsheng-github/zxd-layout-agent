"""在真实全宽自由空间上寻路，再从路网提取可实现的闭环。"""

import heapq
import math
import time

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Point, Polygon
from shapely.ops import linemerge, nearest_points, polygonize, unary_union

from .validation import AREA_TOL, LENGTH_TOL, components, corridor_envelope, lines, network_graph, topology
from .model import parts


class RoutingGrid:
    def __init__(self, floor, step=0.4):
        start = time.monotonic()
        self.step, self.floor = step, floor
        x, y, xx, yy = floor.boundary.bounds
        self.xs = np.arange(math.floor(x/step)*step, xx+step/2, step)
        self.ys = np.arange(math.floor(y/step)*step, yy+step/2, step)
        radius = floor.rules.corridor_width/2
        # 均匀栅格会漏掉略宽于最低净宽的开口；从净宽收缩后的几何事件补坐标。
        inset = floor.available.buffer(-radius-0.00002, join_style=2).simplify(0.002)
        events = [set(), set()]
        for p in parts(inset):
            if p.area < 1:
                continue
            for ring in (p.exterior, *p.interiors):
                for a, b in zip(ring.coords, list(ring.coords)[1:]):
                    if abs(a[0]-b[0]) < .002 and abs(a[1]-b[1]) > .6:
                        events[0].add(round((a[0]+b[0])/2, 5))
                    if abs(a[1]-b[1]) < .002 and abs(a[0]-b[0]) > .6:
                        events[1].add(round((a[1]+b[1])/2, 5))
        axes = []
        for base, event in zip((self.xs, self.ys), events):
            event = sorted(event)
            extra = [(a+b)/2 for a, b in zip(event, event[1:]) if .0001 < b-a < step*1.2]
            axes.append(np.unique(np.concatenate((base, extra))))
        # 出口可能落在边界上；补入可覆盖出口的全宽落点，避免 0.4m 栅格漏掉边缘出口。
        if floor.exits:
            terminals = floor.available.buffer(-radius-LENGTH_TOL*.25, join_style=2)
            if not terminals.is_empty:
                anchors = [nearest_points(terminals, Point(point))[0] for point in floor.exits]
                axes = [np.unique(np.concatenate((axis, [p.coords[0][i] for p in anchors])))
                        for i, axis in enumerate(axes)]
        self.xs, self.ys = axes
        self.ny = len(self.ys)
        xs, ys = np.meshgrid(self.xs, self.ys, indexing="ij")
        self.points = np.column_stack((xs.ravel(), ys.ravel()))
        available = floor.available
        shapely.prepare(available)
        cells = shapely.box(xs-radius, ys-radius, xs+radius, ys+radius)
        valid = shapely.covers(available, cells)
        graph = {}
        for di, dj in ((1, 0), (0, 1)):
            nx, ny = len(self.xs)-di, len(self.ys)-dj
            mask = valid[:nx, :ny] & valid[di:di+nx, dj:dj+ny]
            ix, iy = np.nonzero(mask)
            a = ix*self.ny+iy
            b = (ix+di)*self.ny+iy+dj
            boxes = shapely.box(xs[ix, iy]-radius, ys[ix, iy]-radius,
                                xs[ix+di, iy+dj]+radius, ys[ix+di, iy+dj]+radius)
            ok = shapely.covers(available, boxes)
            for u, v in zip(a[ok].tolist(), b[ok].tolist()):
                graph.setdefault(u, []).append(v)
                graph.setdefault(v, []).append(u)
        groups = components(graph)
        largest = max(groups, key=len) if groups else set()
        self.graph = {u: [v for v in graph[u] if v in largest] for u in largest}
        self.ids = np.array(sorted(self.graph), dtype=np.int64)
        self.coords = self.points[self.ids]
        self.stats = dict(grid_step_m=step, route_nodes=len(self.graph),
                          all_route_components=len(groups),
                          omitted_route_nodes=sum(len(g) for g in groups)-len(largest),
                          grid_seconds=time.monotonic()-start)

    def nearest(self, xy, radius):
        if not len(self.ids):
            return None
        dist = np.sum((self.coords-np.asarray(xy))**2, axis=1)
        at = int(np.argmin(dist))
        return int(self.ids[at]) if dist[at] <= radius*radius else None

    def path(self, start, goal, avoid=None, penalties=None):
        if start == goal:
            return [start]
        target = self.points[goal]
        best, parent = {start: 0}, {}
        def estimate(node):
            return float(np.abs(self.points[node]-target).sum())/self.step
        queue = [(estimate(start), estimate(start), 0, start)]
        while queue:
            _, _, cost, node = heapq.heappop(queue)
            if cost > best[node]:
                continue
            if node == goal:
                route = [node]
                while route[-1] != start:
                    route.append(parent[route[-1]])
                return route[::-1]
            for nxt in self.graph[node]:
                if avoid is not None and nxt in avoid:
                    continue
                new = cost+float(np.abs(self.points[node]-self.points[nxt]).sum())/self.step
                if penalties is not None:
                    new += penalties.get(nxt, 0)
                if new < best.get(nxt, math.inf):
                    best[nxt], parent[nxt] = new, node
                    # 越接近目标越先展开，仅影响等长路径的确定性选择。
                    h = estimate(nxt)
                    heapq.heappush(queue, (new+h, h, new, nxt))
        return []

    def connect_exits(self, corridor, centerlines):
        """将已录入出口接入路网；闭环模式只接受独立拓扑检查通过的双路接入。"""
        for point in self.floor.exits:
            exit_point = Point(point)
            if corridor.buffer(LENGTH_TOL).covers(exit_point):
                continue
            terminal = self.nearest(point, self.floor.rules.corridor_width/math.sqrt(2)+LENGTH_TOL)
            if terminal is None:
                return None
            distance = shapely.distance(shapely.points(self.coords), centerlines)
            network_ids = self.ids[distance < LENGTH_TOL]
            if not len(network_ids):
                return None
            ordered = sorted(network_ids.tolist(),
                             key=lambda n: (float(np.abs(self.points[n]-self.points[terminal]).sum()), n))
            first = self.path(terminal, ordered[0])
            if len(first) < 2:
                return None
            primary = LineString(np.round(self.points[first], 6)).simplify(1e-7)
            alternatives = [primary]
            if self.floor.rules.require_loop:
                # 第二条路避开首路内部节点，并惩罚贴边绕回；最终仍检查物理环及所有桥边。
                avoid = set(first[1:-1])
                spacing = self.floor.rules.corridor_width
                dist = shapely.distance(shapely.points(self.coords), primary)
                near = np.maximum(0, spacing*1.1-dist)/self.step
                goals = [ordered[0]]
                for n in ordered:
                    if np.abs(self.points[n]-self.points[goals[-1]]).sum() >= spacing*2:
                        goals.append(n)
                    if len(goals) >= 4:
                        break
                alternatives = []
                for factor in (8, 24):
                    penalties = dict(zip(self.ids.tolist(), (near*factor).tolist()))
                    for goal in goals:
                        second = self.path(terminal, goal, avoid, penalties)
                        if len(second) < 2:
                            continue
                        replacement = unary_union([primary, LineString(np.round(self.points[second], 6))])
                        candidate = unary_union([centerlines, replacement])
                        if topology(candidate, spacing)["loop_ok"]:
                            alternatives.append(replacement)
                            break
                    if alternatives:
                        break
            accepted = None
            for replacement in alternatives:
                network = unary_union([centerlines, replacement])
                envelope = corridor_envelope(network, self.floor.rules.corridor_width)
                if (envelope.geom_type == "Polygon" and envelope.is_valid
                        and envelope.difference(self.floor.available).area <= AREA_TOL
                        and envelope.buffer(LENGTH_TOL).covers(exit_point)):
                    accepted = envelope, network
                    break
            if accepted is None:
                return None
            corridor, centerlines = accepted
        return corridor, centerlines

    def corridor(self, pitch, offset, vertical=False, middle_spine=False):
        if not self.graph:
            return None
        low, high = self.coords.min(axis=0), self.coords.max(axis=0)
        if vertical:
            low, high = low[::-1], high[::-1]
        depth = max(1.8, (pitch-self.floor.rules.corridor_width)/2)
        left, right = low[0]+depth, high[0]-depth
        if right-left < self.floor.rules.corridor_width*2:
            return None
        along = list(np.arange(low[1]+depth+offset, high[1]-1.6, pitch))
        if not along:
            return None
        if along[-1] < high[1]-depth-1.2:
            along.append(high[1]-depth)
        if len(along) < 2:
            return None
        anchors = {}
        oriented = self.coords[:, ::-1] if vertical else self.coords
        for j, b in enumerate(along):
            near = oriented[np.abs(oriented[:, 1]-b) <= self.step*.6]
            if not len(near):
                continue
            # 每条服务线使用当地可通行截面；台阶形外边界不能套整层包围盒。
            local_left, local_right = near[:, 0].min()+depth, near[:, 0].max()-depth
            if local_right-local_left < self.floor.rules.corridor_width*1.1:
                local_left, local_right = near[:, 0].min()+.2, near[:, 0].max()-.2
            cross = [local_left, local_right]
            if middle_spine:
                cross.insert(1, (local_left+local_right)/2)
            for i, a in enumerate(cross):
                xy = (b, a) if vertical else (a, b)
                node = self.nearest(xy, max(pitch*0.55, 3))
                if node is not None:
                    anchors[i, j] = node
        edges = set()
        for (i, j), node in anchors.items():
            for other in ((i+1, j), (i, j+1)):
                if other not in anchors:
                    continue
                route = self.path(node, anchors[other])
                edges.update(tuple(sorted((a, b))) for a, b in zip(route, route[1:]))
        if not edges:
            return None
        if not self.floor.rules.require_loop:
            graph = {}
            for u, v in edges:
                graph.setdefault(u, set()).add(v)
                graph.setdefault(v, set()).add(u)
            groups = sorted(components(graph), key=len, reverse=True)
            connected = set(groups[0])
            for group in groups[1:]:
                a, b = np.array(sorted(connected)), np.array(sorted(group))
                distances = np.sum((self.points[a][:, None, :]-self.points[b][None, :, :])**2, axis=2)
                i, j = np.unravel_index(np.argmin(distances), distances.shape)
                route = self.path(int(a[i]), int(b[j]))
                edges.update(tuple(sorted((u, v))) for u, v in zip(route, route[1:]))
                connected.update(group)
                connected.update(route)
        segments = [LineString([self.points[a], self.points[b]]) for a, b in sorted(edges)]
        network = unary_union(segments)
        if not self.floor.rules.require_loop:
            centerlines = linemerge(network) if network.geom_type == "MultiLineString" else network
            corridor = corridor_envelope(centerlines, self.floor.rules.corridor_width)
            if corridor.geom_type != "Polygon" or corridor.difference(self.floor.available).area > 1e-7:
                return None
            connected = self.connect_exits(corridor, centerlines)
            if connected is None:
                return None
            corridor, centerlines = connected
            return corridor, centerlines, dict(pitch_m=pitch, offset_m=offset,
                        orientation="纵向" if vertical else "横向", middle_spine=middle_spine,
                        forced_loop=False, **self.stats)
        radius = self.floor.rules.corridor_width/2
        faces = [p for p in polygonize(network) if p.buffer(-radius).area > 1e-7]
        if not faces:
            return None
        # 只有能容纳全宽走廊的实体环参与排房，移除不构成环的树枝。
        cycle_lines = unary_union([p.boundary for p in faces])
        graph = network_graph(cycle_lines)
        groups = components(graph)
        group = max(groups, key=lambda g: sum(math.dist(u, v) for u in g for v in graph[u]))
        centerlines = unary_union([LineString((u, v)) for u in group for v in graph[u] if u < v])
        if centerlines.geom_type == "MultiLineString":
            centerlines = linemerge(centerlines)
        corridor = corridor_envelope(centerlines, self.floor.rules.corridor_width)
        if corridor.geom_type != "Polygon" or corridor.difference(self.floor.available).area > 1e-7:
            return None
        connected = self.connect_exits(corridor, centerlines)
        if connected is None:
            return None
        corridor, centerlines = connected
        return corridor, centerlines, dict(pitch_m=pitch, offset_m=offset,
                                          orientation="纵向" if vertical else "横向",
                                          middle_spine=middle_spine, **self.stats)


def configurations():
    # 两个方向及不同排距交错，防止预算耗尽前只探索一种拓扑。
    for pitch, offset in ((7.2, 0), (8.0, 0), (6.4, 0.8), (8.8, 0.8),
                          (7.2, 1.6), (6.4, 0), (8.0, 1.6), (9.6, 0)):
        for vertical in (False, True):
            yield pitch, offset, vertical, False
    for pitch in (7.2, 8.8):
        for vertical in (False, True):
            yield pitch, 0, vertical, True
