"""合并同排生成房。只替换排房结果，不修改底图、结构和走廊。"""

from dataclasses import replace
import hashlib
import json

from shapely.affinity import affine_transform
from shapely.geometry import box
from shapely.ops import unary_union

from layout_core.candidates import strip
from layout_core.desks import plan_desks
from layout_core.furnishing import make_room, transform
from layout_core.marked import _span
from layout_core.model import Floor, Layout
from layout_core.symbols import display_symbol, room_symbols
from layout_core.validation import AREA_TOL, LENGTH_TOL, furniture_errors, metrics, validate
from .editing import STATE_FIELDS
from .storage import atomic_json, new_id, now, read_json
from .waste_marks import remeasure_marks


def _source(repo, project):
    pid, rid = project["id"], project.get("latest_result_id")
    if not rid:
        raise ValueError("请先生成房间布局。")
    path = repo.result_dir(pid, rid) / "report.json"
    report = read_json(path)
    floor = Floor.read(repo.floor_path(pid, project["revision_id"]))
    if (report["revision_id"] != project["revision_id"] or report["case_digest"] != floor.digest
            or report["project_id"] != pid or not report["validation"]["passed"]):
        raise ValueError("当前方案与图纸版本不一致，请刷新后重新预览。")
    if hashlib.sha256((repo.project_dir(pid) / "源图.dxf").read_bytes()).hexdigest() != floor.source["sha256"]:
        raise ValueError("底图已变化，请核实源图后重试。")
    return floor, report, Layout.from_dict(report["layout"])


def _merge_room(floor, layout, selected, other, beds, keep):
    rules = floor.rules
    front = selected[0].front
    if any(room.front != front for room in selected):
        raise ValueError("目前只支持同向开门的相邻生成房，未改动原方案。")
    sign = -1 if front in ("N", "E") else 1
    spans = sorted(_span(room.envelope.bounds, front) for room in selected)
    # 走廊拐角的门面可能错开。取最靠房内的门面，绝不沿外接框覆盖走廊。
    start, end = spans[0][0], max(s[1] for s in spans)
    face = max(sign * s[2] for s in spans) * sign
    common = min(s[3] for s in spans) - sign * face
    if common <= rules.corridor_wall + rules.partition or any(
            b[0] - a[1] >= rules.corridor_width or b[0] < a[1] - rules.partition - LENGTH_TOL
            for a, b in zip(spans, spans[1:])):
        raise ValueError("这些房间不在同一排相邻位置，请选择相邻房间。")
    depth = max(s[3] for s in spans) - sign * face
    frame = strip(front, start, end, face, depth)
    # 允许共用隔墙，邻房净空间、结构、公区和原走廊必须保持原样。柱位由 make_room 扣除。
    protected = [floor.fixed, floor.public, layout.corridor]
    protected.extend(room.net for room in other if room.net.intersects(frame))
    space = floor.boundary.difference(unary_union(protected))
    if frame.difference(space).area > AREA_TOL:
        low, high = 0., depth
        while high - low > 1e-6:
            middle = (low + high) / 2
            if strip(front, start, end, face, middle).difference(space).area <= AREA_TOL:
                low = middle
            else:
                high = middle
        depth = low
    if depth <= rules.corridor_wall + rules.partition:
        raise ValueError("原走廊、邻房或保护范围隔开了这些房间，无法直接合并。")
    room = make_room(floor, front, start, face, end - start, depth, beds,
                     corridor=layout.corridor.buffer(LENGTH_TOL))
    if not room or not all(room.net.covers(r.net.representative_point()) for r in selected):
        raise ValueError("保留走廊及周边房间后，无法放下所选床位并保证门内通行。")
    room.id = keep
    # 宽房优先分开摆床，留出床侧通道和一块连续空地；保留可用的原门位。
    usable = end - start - 2 * rules.partition
    group = beds * rules.bed_width + (beds - 1) * rules.bed_access
    options = [room.beds]
    if usable >= group + 2 * rules.bed_access:
        y = depth - rules.partition
        x = rules.partition + rules.bed_access
        options.insert(0, [affine_transform(
            box(a, y - rules.bed_length, a + rules.bed_width, y), transform(front, start, face))
            for a in (x + i * (rules.bed_width + rules.bed_access) for i in range(beds))])
    doors = [r.door for r in selected if abs(_span(r.envelope.bounds, front)[2] - face) <= LENGTH_TOL]
    feasible = []
    for door in [*doors, room.door]:
        for arrangement in options:
            candidate = replace(room, door=door, beds=arrangement) if arrangement is room.beds else replace(
                room, door=door, beds=arrangement, bed_layout="flat", bed_levels=None)
            if not furniture_errors(candidate, rules):
                candidate.desks = plan_desks(candidate, rules.bed_access)
                if candidate.desks:
                    feasible.append(candidate)
    if feasible:
        return min(feasible, key=lambda option: option.shape_cost)
    raise ValueError("无法同时满足每床一桌、门位和通行要求，原房间已保留。")


def build_merge(repo, project, params, *, source=None):
    ids = params.get("room_ids")
    if (not isinstance(ids, list) or not 2 <= len(ids) <= 3 or
            not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids)):
        raise ValueError("请选择两间或三间不同的生成房，例如“合并 R164、R184、R165”。")
    beds = params.get("beds", 2)
    if type(beds) is not int or beds not in (1, 2, 3):
        raise ValueError("合并房可选择 1、2 或 3 床。")
    floor, report, old = source or _source(repo, project)
    by_id = {r.id: r for r in old.rooms}
    if not set(ids).issubset(by_id):
        raise ValueError("当前方案中找不到指定房间，请重新核对房号。")
    selected = [by_id[i] for i in ids]
    other = [r for r in old.rooms if r.id not in ids]
    keep = params.get("keep_id") or ids[len(ids) // 2]
    if keep not in ids:
        raise ValueError("保留的房号必须属于所选房间。")
    if beds == 3 and not floor.rules.allow_residual_triples:
        raise ValueError("本图不允许三人房，请选择单床或双床。")
    if not validate(floor, old)["passed"]:
        raise ValueError("原方案未通过独立复核，无法合并。")
    merged = _merge_room(floor, old, selected, other, beds, keep)
    rooms = [merged if r.id == keep else r for r in old.rooms if r.id not in ids or r.id == keep]
    candidate = Layout(rooms, old.corridor, old.centerlines, dict(old.diagnostics))
    check = validate(floor, candidate)
    if not check["passed"]:
        raise ValueError("合并未通过独立复核，原方案已保留。" + "、".join(check["errors"][:3]))
    before = sum(r.count for r in selected)
    total = sum(r.count for r in old.rooms)
    net_before = sum(r.net.area for r in selected)
    dimensions = merged.net.bounds
    geometry = merged.to_dict()
    stamp = hashlib.sha256(json.dumps([floor.digest, report["layout"], geometry],
                                      sort_keys=True, allow_nan=False).encode()).hexdigest()
    topology = check["topology"]
    symbols, _ = room_symbols(merged, floor.rules.bed_access)
    geometry["bed_symbols"] = [display_symbol(value) for value in symbols]
    preview = dict(room_ids=ids, keep_id=keep, beds=beds, merged_room=geometry, merge_digest=stamp,
                   before_beds=before, before_area=net_before, after_area=merged.net.area,
                   rooms_before=len(old.rooms), rooms_after=len(rooms), beds_before=total,
                   beds_after=total - before + beds, loop_ok=topology["loop_ok"],
                   width=dimensions[2]-dimensions[0], depth=dimensions[3]-dimensions[1])
    return preview, floor, report, candidate, check


def merge_variants(repo, project, params):
    source = _source(repo, project)
    requested = params.get("beds")
    options, errors = [], []
    for beds in ([requested] if requested is not None else [2, 3]):
        try:
            preview, *_ = build_merge(repo, project, dict(params, beds=beds), source=source)
        except ValueError as error:
            errors.append(error)
            continue
        if requested is not None or beds <= preview["before_beds"]:
            options.append(preview)
    if not options:
        raise errors[0]
    return options


def apply_merge(repo, project, plan):
    # 重新计算并比对预览，全部检查通过后才一次性切换方案指针。任何失败均不先删房。
    preview, floor, report, candidate, check = build_merge(repo, project, plan)
    if preview["merge_digest"] != plan["merge_digest"]:
        raise ValueError("合并条件已变化，请重新预览。")
    pid, previous, ident = project["id"], project["latest_result_id"], new_id()
    operation = dict(action="merge_rooms", origin="assistant_confirmed", at=now(),
                     room_ids=preview["room_ids"], keep_id=preview["keep_id"], beds=preview["beds"],
                     previous_result_id=previous)
    actual = metrics(floor, candidate)
    output = dict(status="completed", engine="生成房合并后独立复核", case_digest=floor.digest,
                  project_id=pid, revision_id=project["revision_id"], reference=False, manual_edit=operation,
                  rules=report["rules"], layout=candidate.to_dict(), validation=check, metrics=actual,
                  budget_seconds=0, elapsed_seconds=0, cache=False,
                  layout_origin_core_source_sha256=report.get("core_source_sha256") or report.get("layout_origin_core_source_sha256"),
                  total_solver_budget_seconds=report.get("total_solver_budget_seconds", report["budget_seconds"]),
                  total_solver_elapsed_seconds=report.get("total_solver_elapsed_seconds", report["elapsed_seconds"]))
    destination = repo.result_dir(pid, ident, create=True)
    atomic_json(destination / "report.json", output)
    remeasure_marks(repo, pid, previous, ident, floor, candidate, resolve_gains=False)
    history = project.get("edit_history", []) + [{k: project.get(k) for k in STATE_FIELDS}]
    project.update(latest_result_id=ident, has_layout=True, reference=False, edit_history=history[-30:], can_undo=True)
    repo.save_project(project)
    return (f"已合并为 {preview['keep_id']}，净面积 {preview['after_area']:.2f} ㎡，{preview['beds']} 床。"
            f"全层现为 {actual['rooms']} 间、{actual['beds']} 床。走廊未变，几何复核通过，可撤销。")
