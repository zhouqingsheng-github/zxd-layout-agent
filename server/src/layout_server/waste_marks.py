"""按排房结果保存人工标记。只读布局几何，不产生图纸版本。"""

import re

from shapely.geometry import box, mapping, shape
from shapely.ops import unary_union

from layout_core.model import Floor, Layout, parts
from .storage import atomic_json, new_id, read_json


RESOLVED_PATCH_M2 = 4.0


def _location(boundary, center):
    x, y, right, top = boundary.bounds
    col = min(2, int((center.x - x) * 3 / (right - x)))
    row = min(2, int((center.y - y) * 3 / (top - y)))
    return (("左下角", "下方", "右下角"), ("左侧", "中部", "右侧"), ("左上角", "上方", "右上角"))[row][col]


def _measure(floor, layout, bounds):
    x, y, right, top = bounds
    if x >= right or y >= top:
        raise ValueError("请拖出一个有宽度和高度的标记框")
    frame = box(*bounds).intersection(floor.boundary)
    if frame.area < 1e-6:
        raise ValueError("框内未覆盖当前方案，请框住图纸内想检查的地方")
    available = floor.available.intersection(frame)
    rooms = unary_union([r.envelope for r in layout.rooms])
    free = available.difference(rooms.union(layout.corridor))
    patches = sorted(parts(free), key=lambda g: -g.area)
    target = patches[0] if patches else frame
    close = sorted(layout.rooms, key=lambda r: (r.envelope.distance(target), r.id))[:6]
    # 框可以跨过房间、过道，也可以标在已有房间上。空余面积仅统计未占用的部分。
    return dict(location=_location(floor.boundary, frame.centroid), bounds=list(frame.bounds),
                geometry=mapping(unary_union(patches)), area_m2=frame.area,
                unused_m2=free.area, largest_m2=patches[0].area if patches else 0,
                corridor_m2=available.intersection(layout.corridor).area,
                reserved_m2=frame.area - available.area,
                room_m2=available.intersection(rooms).area,
                largest_bounds_m=[round(v, 3) for v in target.bounds] if patches else None,
                nearest_rooms=[dict(id=r.id, beds=r.count, distance_m=round(r.envelope.distance(target), 2))
                               for r in close],
                corridor_distance_m=round(target.distance(layout.corridor), 2))


def _path(repo, project_id, result_id):
    return repo.result_dir(project_id, result_id) / "waste-marks.json"


def load_marks(repo, project_id, result_id):
    path = _path(repo, project_id, result_id)
    return read_json(path) if path.is_file() else []


def selected_marks(repo, project_id, selection):
    _current(repo, project_id, selection.result_id)
    marks = load_marks(repo, project_id, selection.result_id)
    if selection.scope == "subset":
        marks = [m for m in marks if m["number"] in selection.numbers]
        if {m["number"] for m in marks} != set(selection.numbers):
            raise ValueError("标记编号不存在，请核实当前方案的标记")
    elif selection.scope != "all":
        marks = [m for m in marks if m["id"] == selection.mark_id]
    if not marks:
        raise ValueError("当前方案中找不到指定标记，请刷新后重新选择")
    return marks


def remeasure_marks(repo, project_id, previous, result_id, floor, layout, *, resolve_gains=True):
    # 只处理本次实际增床的标记。按最终布局重算整个原框，不能把多块零散余地相加。
    marks = load_marks(repo, project_id, previous)
    changes = layout.diagnostics.get("refinement", {}).get("marked_changes", []) if resolve_gains else []
    gained = {change["number"] for change in changes if change["gain"] > 0}
    updated = []
    for mark in marks:
        measured = _measure(floor, layout, mark["bounds"])
        if mark["number"] in gained and measured["largest_m2"] < RESOLVED_PATCH_M2:
            continue
        updated.append(dict(mark, **measured))
    # 只写新方案，保留存续标记的编号和 ID，撤销时可以恢复优化前的全部标记。
    atomic_json(_path(repo, project_id, result_id), updated)


def _current(repo, project_id, result_id):
    project = repo.project(project_id)
    if not result_id or project["latest_result_id"] != result_id:
        raise ValueError("排房方案已更新，请刷新后在当前方案上选择标记")
    return project


def update_marks(repo, project_id, result_id, request):
    with repo.lock:
        project = _current(repo, project_id, result_id)
        if project.get("active_job_id"):
            raise ValueError("正在排房，请等待任务结束后再修改标记")
        path = _path(repo, project_id, result_id)
        marks = load_marks(repo, project_id, result_id)
        if request.action == "remove":
            if not any(m["id"] == request.mark_id for m in marks):
                raise ValueError("标记已移除，请刷新当前方案")
            marks = [m for m in marks if m["id"] != request.mark_id]
        else:
            if request.bounds is None:
                raise ValueError("请先框选需要检查的区域")
            report = read_json(path.parent / "report.json")
            floor = Floor.read(repo.floor_path(project_id, project["revision_id"]))
            if report["revision_id"] != project["revision_id"] or report["case_digest"] != floor.digest:
                raise ValueError("方案与当前图纸不一致，请刷新后重试")
            data = _measure(floor, Layout.from_dict(report["layout"]), request.bounds)
            # 任务结果仍按原编号展示，避免新标记复用刚被取消的编号。
            changes = report["layout"].get("diagnostics", {}).get("refinement", {}).get("marked_changes", [])
            number = max((m["number"] for m in marks + changes), default=0) + 1
            marks.append(dict(id=new_id(), number=number, **data))
        atomic_json(path, marks)
        return marks


def asks_for_all_marks(text):
    text = re.sub(r"\s+", "", text)
    if re.search(r"(?:不用|不要|别|无需|不必)(?:对)?(?:整体|全部|所有)|只(?:看|分析|考虑)(?:这|当前|第|标记)", text):
        return False
    return bool(re.search(
        r"(?:整体|总体|综合|一起|统一|全部)(?:帮我|给我)?分析|分析(?:下|一下)?(?:整体|全部|所有)|"
        r"(?:全部|所有|各个|这些|这几[处个]|这[一二三四五六七八九十\d]+[处个])(?:的)?(?:浪费)?标记|"
        r"(?:标记|这几处|这几块).{0,8}(?:一起|汇总|对比|整体看)", text))


def optimization_scope(text):
    """明确下达增床请求时由本地排房服务执行。询问和建议仍只读。"""
    text = re.sub(r"\s+", "", text)
    # “不能浪费”描述利用空间的目标；“不能改图”则必须阻止执行。
    text = re.sub(r"(?:不要|不能|别)(?:再)?浪费", "充分利用", text)
    if re.search(r"不要|不许|不能|不改|不用|别|暂不|先不|无需|禁止|停止|取消|不执行|不提交|不想|不可以|"
                 r"建议|讨论|思路|分析|说明|解释|问问|请问|原因|进度|结果|情况|了吗|了么|了没|失败|"
                 r"不[要用再得想可许]*.{0,3}(?:执行|提交|修改|改图|优化|重排|加床)|先看|等我|待确认|"
                 r"只.{0,3}(?:看|问|分析|建议|讨论|评估|测算)|先分析|先问|[？?吗]|能否|能不能|可否|"
                 r"可不可以|行不行|怎么|如何|为什么|是否|假如|如果|多少|例如|比如|意思是", text):
        return None
    if not re.search(r"(?:请|麻烦|帮我|给我|直接|开始|确认|执行|去|想办法|现在|继续|实际|立刻|重新|^)"
                     r"(?:把.{0,12})?(?:优化|重排|增床|加床|多排|利用起来|利用好|改[，,。]?利用)|"
                     r"(?:标记|这几块|这几处|这些|这里|此处|空间).{0,12}(?:重排|优化|加床|增床|利用好|利用起来)|"
                     r"(?:执行|提交).{0,15}(?:局部重排|增床|优化)|^(?:你)?(?:可以|直接|现在)去改[吧啊。！!]*$", text):
        return None
    return "all" if re.search(r"全部|所有|这几[处块个]|这些|一起|整体|全体|都利用", text) else "single"


def optimization_target(repo, project, text, current, previous):
    from .contracts import MarkSelectionDTO
    scope = optimization_scope(text)
    result = project.get("latest_result_id")
    if not scope or not result:
        return None
    marks = load_marks(repo, project["id"], result)
    if not marks:
        return None
    if current and current.result_id != result:
        raise ValueError("方案已更新，请重新选择标记")
    # 用户明确写了标记编号时优先按编号处理，不能因旧选中状态而改错区域。
    labels = re.findall(r"(?:标记|第)\s*(\d+(?:\s*[、，,和与]\s*\d+)*)", text)
    numbers = [int(n) for label in labels for n in re.findall(r"\d+", label)]
    if numbers:
        return MarkSelectionDTO(result_id=result, scope="subset", numbers=numbers)
    if scope == "all":
        return MarkSelectionDTO(result_id=result, scope="all")
    places = {m["location"] for m in marks if m["location"] in text}
    if places:
        return MarkSelectionDTO(result_id=result, scope="subset",
                                numbers=[m["number"] for m in marks if m["location"] in places])
    if current:
        return current
    if re.search(r"此处|这里|这块|这处",text):
        raise ValueError("请先点选要优化的标记，或说“优化标记 1”")
    if (re.fullmatch(r"(?:请|麻烦|帮我|给我|直接|想办法|你想办法)*(?:加床|增床|优化标记|改[，,。]?利用起来)[啊吧。！!]*",text.strip())
            or re.search(r"(?:想办法|帮我|给我)(?:加床|增床)",text)
            or (previous.get("content","").startswith("【全部标记") and previous.get("result_id")==result)):
        return MarkSelectionDTO(result_id=result, scope="all")
    return None


def _brief(mark):
    # 不发送多边形或本地标记 ID。
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in mark.items()
            if k not in ("geometry", "id")}


def analysis_context(repo, project_id, selection):
    with repo.lock:
        _current(repo, project_id, selection.result_id)
        marks = selected_marks(repo, project_id, selection)
        if selection.scope in ("all","subset"):
            if not marks:
                raise ValueError("当前方案没有浪费标记，请先在画布框选")
            free = unary_union([shape(m["geometry"]) for m in marks])
            report = read_json(repo.result_dir(project_id, selection.result_id) / "report.json")
            leftover = report["metrics"]["leftover_m2"]
            return dict(scope="all", count=len(marks), marks=[_brief(m) for m in marks],
                        unique_unused_m2=round(free.area, 4),
                        overlap_m2=round(sum(m["unused_m2"] for m in marks) - free.area, 4),
                        floor_unused_m2=round(leftover, 4),
                        share_pct=round(free.area / leftover * 100, 2) if leftover > 0 else 0)
        for mark in marks:
            if mark["id"] == selection.mark_id:
                return _brief(mark)
        raise ValueError("标记已移除，请重新选择")
