"""布局助手的画布操作。预览锁定当前工程、版本、方案和选区，确认只接收决定。"""

from collections import Counter
import math
import re

from shapely.geometry import Point, box, shape
from shapely.ops import unary_union

from .contracts import DemolitionPreviewDTO, DrawingEditDTO, WasteMarkDTO
from .drawing import layer_role
from .room_merge import apply_merge, merge_variants
from .storage import atomic_json
from .waste_marks import load_marks, selected_marks, update_marks


VIEWS = {"zoom_in", "zoom_out", "fit", "plan", "overview", "walk", "pan", "layer", "tool"}
KINDS = {"lobby": "大堂", "reception": "前台", "toilet": "卫生区", "forbidden": "禁区"}
LABELS = {"annotation": "尺寸标注", "text": "文字", "axis": "轴网", "frame": "图框",
          "furniture": "家具", "door": "门线", "window": "窗线", "remnant": "残面"}
DEFAULT_CLEAN = {"annotation", "text", "frame", "axis", "furniture"}


def _category(entity):
    layer = entity["layer"]
    # 顶层图块里任何子对象涉及墙柱、轮廓或未知用途，均不能打包当成杂线删除。
    if entity["role"] == "wall" and layer_role(layer) == "wall":
        if re.search("WALL|WLL|墙", layer, re.I):
            return None
        if re.search("WINDOW|窗", layer, re.I):
            return "window"
        if re.search("DOOR|门", layer, re.I):
            return "door"
    if entity["role"] != "ignore" or layer_role(layer) != "ignore":
        return None
    for key, pattern in (("furniture", "FURN|家具"), ("axis", "AXIS|轴网"),
                         ("frame", "TUKUAN|TITLE|图框"), ("annotation", "DIM|ANNO|标注|尺寸")):
        if re.search(pattern, layer, re.I):
            return key
    if entity["type"] in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF") or re.search("TEXT|文字", layer, re.I):
        return "text"
    return None


def _bounds(values):
    if len(values) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                               not math.isfinite(v) for v in values):
        raise ValueError("请提供米制矩形范围")
    x, y, xx, yy = values
    if xx <= x or yy <= y:
        raise ValueError("范围必须有宽度和高度")
    return list(values)


def _polygon(bounds):
    x, y, xx, yy = bounds
    return [dict(x=a, y=b) for a, b in ((x, y), (xx, y), (xx, yy), (x, yy))]


def inspect_source(editor, scene, frames=(), categories=(), target_id=None, tips_only=False):
    """以完整 DXF 顶层对象为单位，不能因为一条子线命中而移除整层。"""
    allowed = set(categories or DEFAULT_CLEAN)
    if not allowed.issubset(set(LABELS) | {"opening"}):
        raise ValueError("请指定有效的清理对象类别")
    if "opening" in allowed:
        allowed.update(("window", "door"))
    groups = editor._source_groups(scene)
    guides = scene["floor"]["erasure_guides"]
    matched, remnants, counts = [], [], Counter()
    region = unary_union([box(*_bounds(b)) for b in frames]).buffer(1e-6) if frames else None
    for handle, group in groups.items():
        if target_id and not any(e["id"] == target_id for e in group):
            continue
        types = {_category(e) for e in group}
        if not types <= allowed or not re.fullmatch("[0-9A-Fa-f]+", handle):
            continue
        tip = guides["tips"].get(handle)
        if tips_only and tip is None:
            continue
        points = [pt for e in group for pt in (e.get("points") or [e.get("position")])]
        if not points or None in points:
            continue
        x, y = zip(*points)
        bb = [min(x), min(y), max(x), max(y)]
        if region is not None and not region.covers(box(bb[0]-1e-8, bb[1]-1e-8, bb[2]+1e-8, bb[3]+1e-8)):
            if tip is None or not region.covers(Point(tip)):
                continue
        counts["、".join(LABELS[k] for k in sorted(types))] += 1
        matched.append(dict(id=group[0]["id"], handle=handle, layer=group[0]["layer"], bounds=bb))
    if "remnant" in allowed:
        for item in guides["remnants"]:
            if target_id and item["id"] != target_id:
                continue
            if region is None or region.covers(shape(item["geometry"])):
                remnants.append(item["id"])
                counts["残面"] += 1
    return matched, remnants, dict(counts)


def _marks(repo, project, params, selection):
    result = project.get("latest_result_id")
    if selection and selection.result_id != result:
        raise ValueError("标记所属方案已变化，请重新选择")
    if params.get("whole") or params.get("bounds"):
        return []
    if params.get("mark_number") or params.get("all_marks"):
        items = load_marks(repo, project["id"], result) if result else []
        if params.get("mark_number"):
            items = [m for m in items if m["number"] == params["mark_number"]]
        if not items:
            raise ValueError("当前方案找不到指定的浪费标记")
        return items
    return selected_marks(repo, project["id"], selection) if selection else []


def prepare(editor, project_id, params, selection=None):
    """生成可视化草案。范围缺失时不猜测墙线、房间或出口。"""
    repo = editor.repo
    project = repo.project(project_id)
    action = params["action"]
    result = project.get("latest_result_id")
    base = dict(project_id=project_id, revision_id=project["revision_id"], result_id=result, action=action)
    if action in VIEWS:
        if action in ("overview", "walk"):
            rooms = editor.projects.layout(project_id)["layout"]["rooms"] if result else []
            if not rooms:
                raise ValueError("请先生成房间布局。")
            if params.get("room_id") and not any(r["id"] == params["room_id"] for r in rooms):
                raise ValueError("当前方案中找不到该房间。")
        return dict(base, view=params, status="view", summary="已发送画布视图指令。")
    if action == "protected":
        raise ValueError("清理会保留墙柱、楼梯、电梯和楼层边界。需要拆隔墙时可以单独预览墙线。")
    if project["status"] != "ready":
        raise ValueError("请先确认当前楼层范围")
    editor.projects._idle(project)
    if action == "merge_rooms":
        variants = merge_variants(repo, project, params)
        first = variants[0]
        names = "、".join(first["room_ids"])
        return dict(base, status="pending", title="确认合并", marks=[], variants=variants,
                    summary=f"拟将 {names} 合为 {first['keep_id']}，保留原走廊和其他房间。"
                            "仅调整生成房，未拆底图墙线。请核对面积和床位变化后确认。")
    scene = editor.projects.scene(project_id)
    floor = scene["floor"]
    marks = _marks(repo, project, params, selection)
    frames = [_bounds(params["bounds"])] if params.get("bounds") else [m["bounds"] for m in marks]
    if not frames and action in ("draw", "demolish", "add_mark"):
        if action == "add_mark" and not result:
            raise ValueError("请先生成布局，再添加浪费标记。")
        tool = params.get("kind") if action == "draw" else ("waste" if action == "add_mark" else "demolish")
        if tool not in (*KINDS, "waste", "demolish"):
            raise ValueError("请指定要绘制的区域类型。")
        return dict(base, view=dict(action="tool", tool=tool), status="view",
                    summary="已切换画布工具，请在平面图上拖出范围。")
    if params.get("local") and not frames:
        raise ValueError("还没有选区，请选中一个浪费标记或指定范围。")
    scope = ("标记 " + "、".join(str(m["number"]) for m in marks) + " ") if marks else ("指定范围" if frames else "整张底图")
    plan = dict(base, status="pending", frames=frames,
                marks=[dict(id=m["id"], number=m["number"], bounds=m["bounds"]) for m in marks])
    if action == "clean":
        matches, remnants, counts = inspect_source(editor, scene, frames, params.get("categories"),
                                                  params.get("target_id"), params.get("tips_only", False))
        if not matches and not remnants:
            return dict(base, status="empty", can_expand=bool(frames and not params.get("categories")),
                        summary=f"{scope}内没有可单独清理的匹配对象。已保留墙柱、混合图块、房间和公区，未改图。")
        if len(matches) > 1000:
            raise ValueError("可清理对象超过 1000 个，请指定标记或对象类别分批清理。")
        detail = "、".join(f"{name} {count} 个" for name, count in counts.items())
        return dict(plan, handles=[m["handle"] for m in matches], remnants=remnants,
                    title="确认清理", summary=f"{scope}可清理{detail}。含隐藏图层中的匹配对象，保留墙柱、混合图块、客房、公区和出口。")
    if action == "undo":
        if not project.get("can_undo"):
            raise ValueError("当前没有可以撤销的画布操作")
        return dict(plan, title="确认撤销", summary="将恢复上一次编辑前的图纸和关联方案。")
    if action == "remove_mark":
        if not marks:
            raise ValueError("请指定要移除的标记编号")
        return dict(plan, title="移除标记", summary=f"将移除{scope.strip()}，不影响房间和床位。")
    if action in ("erase_room", "erase_rooms"):
        if not result:
            raise ValueError("当前没有排房方案")
        rooms = editor.projects.layout(project_id)["layout"]["rooms"]
        if action == "erase_room":
            targets = [r for r in rooms if r["id"] == params["target_id"]]
        else:
            targets = [r for r in rooms if any(box(*b).buffer(1e-6).covers(shape(r["envelope"])) for b in frames)]
        if not targets:
            raise ValueError("未找到指定房间，请提供房号或框住整间房的标记。")
        ids = [r["id"] for r in targets]
        beds = sum(len(r["beds"]) for r in targets)
        return dict(plan, room_ids=ids, title="确认抹除", summary=f"将抹除 {len(ids)} 间客房、{beds} 张床（{'、'.join(ids[:12])}）。")
    if action == "erase_public":
        areas = [a for a in floor.get("public_areas", []) if (not params.get("kind") or a["kind"] == params["kind"])
                 and (not frames or any(box(*b).buffer(1e-6).covers(shape(a["geometry"])) for b in frames))]
        if len(areas) != 1:
            raise ValueError("无法唯一确定要删除的公区，请指定包含该区域的标记或范围。")
        return dict(plan, target_id=areas[0]["id"], title="确认抹除", summary=f"将抹除所选{areas[0]['name']}。")
    if action == "mark_exit":
        point = params.get("point")
        if not point:
            raise ValueError("请提供已核实的出口坐标，例如“标出口 (12.5, 8.2)”。不能用选区中心代替出口。")
        if len(point) != 2 or not all(isinstance(n,(int,float)) and not isinstance(n,bool) and math.isfinite(n) for n in point):
            raise ValueError("出口坐标须为两个有效数字")
        return dict(plan, point=point, title="标记出口", summary=f"拟在 ({point[0]}, {point[1]}) 米标记实际出口，若未接入走廊需重新排房。")
    if action == "remove_exit":
        target = next((m for m in floor.get("exit_markers", []) if m["id"] == params.get("target_id")), None)
        if not target:
            raise ValueError("请提供图上的出口编号，例如 E01。")
        return dict(plan, target_id=target["id"], point=target["point"], title="移除出口", summary=f"将移除出口标记 {target['id']}。")
    if len(frames) != 1:
        raise ValueError("请指定一个浪费标记，或给出矩形对角点，例如 (1, 2) 到 (4, 6)。")
    if action == "draw":
        kind = params["kind"]
        return dict(plan, kind=kind, title="确认绘制", summary=f"将按{scope}画{KINDS[kind]}。重叠客房可能被移除，通路冲突时需重新排房。")
    if action == "add_mark":
        if not result:
            raise ValueError("请先生成布局，再添加浪费标记。")
        return dict(plan, title="添加标记", summary="将按预览范围添加浪费标记，不改变排房。")
    if action == "demolish":
        preview = editor.preview_demolition(project_id, DemolitionPreviewDTO(
            revision_id=project["revision_id"], polygon=_polygon(frames[0])))
        return dict(plan, **preview, title="确认拆改", summary=f"已识别 {len(preview['lines'])} 段可选墙线，请核对标红范围。")
    raise ValueError("不支持的画布操作")


def apply_plan(editor, project_id, plan, decision):
    repo = editor.repo
    with repo.lock:
        project = repo.project(project_id)
        if (project["id"] != plan["project_id"] or project["revision_id"] != plan["revision_id"]
                or project.get("latest_result_id") != plan["result_id"]):
            raise ValueError("图纸或排房方案已变化，请重新发起操作")
        editor.projects._idle(project)
        action = plan["action"]
        result = plan["result_id"]
        if action == "merge_rooms":
            variant = next((v for v in plan["variants"] if v["beds"] == decision.merge_beds), None)
            if not variant:
                raise ValueError("请选择已预览的合并床位数。")
            return apply_merge(repo, project, variant)
        if plan["marks"]:
            active = load_marks(repo, project_id, result)
            if any(not any(m["id"] == ref["id"] and m["bounds"] == ref["bounds"] for m in active)
                   for ref in plan["marks"]):
                raise ValueError("标记范围已变化，请重新发起操作")
        if action == "remove_mark":
            removed = {m["id"] for m in plan["marks"]}
            atomic_json(repo.result_dir(project_id, result)/"waste-marks.json", [m for m in active if m["id"] not in removed])
            return f"已移除 {len(removed)} 处浪费标记。"
        if action == "add_mark":
            items = update_marks(repo, project_id, result, WasteMarkDTO(action="add", bounds=plan["frames"][0]))
            return f"已添加浪费标记 {items[-1]['number']}。"
        kwargs = {}
        if action == "demolish":
            request = dict(action="demolish", polygon=_polygon(plan["frames"][0]), preview_id=plan["preview_id"],
                           confirm_non_load_bearing=decision.confirm_non_load_bearing)
        elif action == "draw":
            request = dict(action="draw_public", kind=plan["kind"], polygon=_polygon(plan["frames"][0]))
        elif action == "mark_exit":
            x, y = plan["point"]
            request = dict(action=action, point=dict(x=x, y=y), confirm_actual_exit=decision.confirm_actual_exit)
        elif action == "remove_exit":
            request = dict(action=action, target_id=plan["target_id"])
        elif action == "erase_public":
            request = dict(action="erase", target_type="public", target_id=plan["target_id"])
        elif action in ("clean", "erase_room", "erase_rooms"):
            request = dict(action="erase")
            kwargs["confirmed_selection"] = plan
        elif action == "undo":
            request = dict(action="undo")
        else:
            raise ValueError("无效的画布请求")
        updated = editor.apply(project_id, DrawingEditDTO(revision_id=plan["revision_id"], **request), **kwargs)
        label = {"clean": "已清理底图", "draw": "已绘制" + KINDS.get(plan.get("kind"), ""),
                 "demolish": "已拆改确认的隔墙", "mark_exit": "已标记出口", "remove_exit": "已移除出口",
                 "undo": "已撤销上次编辑"}.get(action, "已抹除所选对象")
        if action == "clean":
            label += f" {len(plan['handles']) + len(plan['remnants'])} 个对象"
        if updated.get("has_layout"):
            metrics = editor.projects.layout(project_id)["metrics"]
            label += f"，当前 {metrics['rooms']} 间、{metrics['beds']} 床"
        elif result:
            label += "，原方案与新条件冲突，需重新排房"
        return label + ("。" if action == "undo" else "。可撤销。")
