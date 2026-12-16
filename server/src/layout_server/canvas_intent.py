"""把有明确对象的画布指令交给本地工具，查询、建议和否定句优先。"""

import re

from .model_routing import _QUESTION, _QUERY


_VIEW = {
    "放大": "zoom_in", "缩小": "zoom_out", "适应画布": "fit", "显示全图": "fit",
    "平移": "pan", "鸟瞰": "overview", "3D": "overview", "三维": "overview",
    "漫游": "walk", "VR": "walk", "2D": "plan", "返回平面": "plan",
}
_KINDS = {"大堂": "lobby", "前台": "reception", "卫生间": "toilet", "卫生区": "toilet", "禁区": "forbidden"}
_LAYERS = {"底图": "source", "原始图纸": "source", "房间": "rooms", "床位": "beds", "走廊": "corridor",
           "拆改范围": "demolition", "剩余区域": "remaining", "剩余空间": "remaining"}
_TOOLS = {"抹除":"erase", "标记浪费":"waste", "拆隔墙":"demolish", "标出口":"exit",
          **{"画" + name: kind for name, kind in _KINDS.items()}}
_CATEGORIES = {"家具": "furniture", "标注": "annotation", "文字": "text", "轴网": "axis",
               "图框": "frame", "门窗": "opening", "窗线": "window", "门线": "door", "残面": "remnant"}
_PAIR = re.compile(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*[,，]\s*(-?\d+(?:\.\d+)?)(?![\d.])")


def canvas_query(text):
    text = re.sub(r"\s+", "", text)
    return bool(_QUERY.search(text) or _QUESTION.search(text) or re.search(
        r"只给|只提|只需分析|建议|先分析|先看看|先评估|能否|是否|[?？]|哪些|有没有|"
        r"能清理吗|清理了没|清理过|清理完成|清理结果|清理记录|清理情况|清理前后|清理方案|"
        r"(?:不要|别|禁止|先不|暂不|无需|不许|不用|不准|不需要|勿|不想|不能|不可以|不做|不进行|不执行|不)"
        r"(?:帮我|给我|直接|自动|实际|再|先|进行|做|去|随便|擅自|任何|对.{0,10}){0,3}"
        r"(?:清|删除|抹|擦|移除|去掉|拆|绘|画|标|撤销|修改|动|执行|处理|变更|合并|并房|合房|打通|并入)", text))


_MERGE = re.compile(r"合并|合房|并房|合为一间|合成一间|并为一间|并成一间|并入|打通|[两二三23]间合一|[两二三23]合一")
_CHOICE = re.compile(r"(?:我|就|请|按|选|选择|确认|采用|执行|接受|预览|用|第|方案|走)*([ABC])(?:方案|执行|吧|[。！!])*", re.I)


def _merge_parameters(text):
    ids = list(dict.fromkeys(re.findall(r"R\d{1,6}(?!\d)", text.upper())))
    params = dict(action="merge_rooms", room_ids=ids)
    keep = re.search(r"(?:保留|并入|沿用)\s*(?:房号)?\s*(R\d+)", text.upper())
    if keep:
        params["keep_id"] = keep[1]
    count = re.search(r"(?<![0-9R])([0-9]+|一|单|二|两|双|三)\s*(?:张|个)?\s*床", text.upper())
    if count:
        params["beds"] = int(count[1]) if count[1].isdigit() else {"一":1,"单":1,"二":2,"两":2,"双":2,"三":3}[count[1]]
    return params


def merge_choices(messages, result_id):
    """仅沿用同一排房结果上最近一组明确列出房号的选项，不能跨轮猜房号。"""
    if not result_id:
        return {}
    for user, reply in reversed(list(zip(messages[:-1], messages[1:]))):
        if user["role"] != "user" or reply["role"] != "assistant":
            continue
        if user.get("result_id") != result_id or reply.get("status") != "completed":
            break
        previous = next((e for e in reply.get("events", []) if e.get("type") == "merge_choices"), None)
        if previous:
            return previous["options"]
        content = re.sub(r"[ \t*‘’\x60]", "", reply.get("content", ""))
        options = {}
        if _MERGE.search(content):
            for line in content.splitlines():
                match = re.match(r"^[-•>]*(?:方案)?([ABC])(?=[（(｜|.、：:=）)])(.+)", line, re.I)
                if not match:
                    continue
                # 只取选项中的房号组合，忽略后文举例、邻房和其它方案引用。
                group = re.search(r"R\d+(?:(?:并入|与|和|跟|及|、|[+＋/，,])R\d+)+", match[2], re.I)
                if not group:
                    continue
                params = _merge_parameters(group[0])
                if 2 <= len(params["room_ids"]) <= 3:
                    options[match[1].upper()] = params
        if options:
            return options
        if not re.fullmatch(r"(?:接受|确认|好的?|同意|可以|执行|[ABC]|方案[ABC])[。！!]*", user["content"].strip(), re.I):
            break
    return {}


def canvas_intent(text, messages=(), result_id=None):
    """只生成预览或视图指令，绝不把用户的文字转换成现场确认。"""
    if canvas_query(text):
        return None
    t = re.sub(r"\s+", "", text).upper()
    choice = _CHOICE.fullmatch(t)
    if choice or t in ("确认", "接受", "同意", "好的", "可以"):
        options = merge_choices(messages, result_id)
        if choice and choice[1] in options:
            return options[choice[1]]
        if options:
            return dict(action="choose_merge", options=options)
    if _MERGE.search(t) and not re.search(r"不要|不用|不想|不能|别|暂不|无需|禁止|不合并|不打通|建议|分析|讨论|比较|评估|可行性", t):
        return _merge_parameters(text)
    room = re.search(r"R\d{1,6}", t)
    exit_id = re.search(r"E\d{2,6}", t)
    mark = re.search(r"(?:标记(?:第)?|第)(\d+)(?:号|处)?", t)
    points = [[float(x), float(y)] for x, y in _PAIR.findall(t)]
    params = {}
    if len(points) == 2:
        (x, y), (xx, yy) = points
        params["bounds"] = [min(x, xx), min(y, yy), max(x, xx), max(y, yy)]
    if mark:
        params["mark_number"] = int(mark[1])
    if re.search(r"全图|整张|整个平面|全部底图|整层", t):
        params["whole"] = True
    for label, tool in _TOOLS.items():
        if re.fullmatch(r"(?:请|帮我|给我)*(?:打开|切到|切换到|启用|进入)" + label + r"(?:模式|工具)?[。！!]*", t):
            return dict(action="tool", tool=tool)
    for label, layer in _LAYERS.items():
        if re.search(r"(?:显示|打开|隐藏|关闭)" + label + r"(?:图层)?[。！!]*$", t):
            return dict(action="layer", layer=layer, visible=bool(re.search(r"显示|打开", t)))
    for label, action in _VIEW.items():
        if re.fullmatch(r"(?:请|帮我|给我|把|将|画布|图纸|切换到?|打开|进入|看|看一下|返回|恢复|直接|到|去|房间|R\d+)*"
                        + label + r"(?:视图|模式|一下|图纸|平面|鸟瞰|看房|漫游|房间|R\d+|[!！。])*", t):
            return dict(action=action, room_id=room[0] if room else None)
    if room and re.search(r"(?:进入|进|漫游|看房|带我去|走进)R\d+", t):
        return dict(action="walk", room_id=room[0])
    if re.search(r"撤销|撤回上次编辑", t):
        return dict(action="undo")
    remove = re.search(r"抹除|抹掉|擦除|擦掉|删掉|删除|移除|去掉|清理|清除|清掉|清空|清一下|清扫", t)
    if (remove or "取消" in t) and re.search(r"(?:移除|清除|取消|删除|去掉|抹除|删掉|清空)(?:当前|选中|这个|此处|该|第\d+个?|全部|所有|这[个些]?)?(?:的)?(?:浪费)?标记(?!\d*(?:里|内|的|范围|中|区域))", t):
        if re.search(r"全部|所有", t):
            params["all_marks"] = True
        return dict(action="remove_mark", **params)
    if (remove or "取消" in t) and (exit_id or "出口" in t):
        return dict(action="remove_exit", target_id=exit_id[0] if exit_id else None)
    if remove and re.search(r"承重墙|剪力墙|结构柱|柱子|电梯|楼梯|结构墙|楼层边界|竖井", t):
        return dict(action="protected")
    if re.search(r"(?:拆除?|拆改|移除|抹除|删除|清理|清除).{0,8}(?:隔墙|墙体|墙线|墙)", t):
        return dict(action="demolish", **params)
    if re.search(r"(?:标注|标记|添加|标出|新增|标)(?:一个|此处|实际|安全|的|为|个)*出口", t):
        return dict(action="mark_exit", point=points[0] if len(points) == 1 else None)
    if re.search(r"标记浪费|标(?:记|出).{0,8}(?:浪费|空余)|(?:添加|新增)浪费标记", t) and not remove:
        return dict(action="add_mark", **params)
    kind = next((value for label, value in _KINDS.items() if label in t), None)
    if remove and room:
        return dict(action="erase_room", target_id=room[0])
    if remove and kind:
        return dict(action="erase_public", kind=kind, **params)
    if kind and re.search(r"画|绘制|划|填充|设置|设为|添加|增加|新增|改成|标为|做个", t):
        return dict(action="draw", kind=kind, **params)
    if remove:
        if re.search(r"历史|对话|聊天|缓存|任务|项目|配置|记录|清空布局|清空房间", t):
            return None
        if re.search(r"生成房|客房|房间|床位", t) and not re.search(r"文字|家具|标注|杂线|底图", t):
            return dict(action="erase_rooms", **params)
        if re.search(r"公区|公共区", t):
            return dict(action="erase_public", **params)
        entity = re.search(r"(?<![0-9A-Z])([0-9A-F]+(?::\d+)+)(?![0-9A-Z:])", t)
        if entity:
            return dict(action="clean", target_id=entity[1], categories=["opening", "furniture", "text", "frame", "annotation", "axis"], **params)
        categories = [v for k, v in _CATEGORIES.items() if k in t]
        if "尺寸" in t and "annotation" not in categories:
            categories.append("annotation")
        if re.search(r"残线|线头", t):
            params["tips_only"] = True
            categories = categories or ["opening", "remnant"]
        if re.search(r"承重|剪力|柱子?|电梯|楼梯|结构墙|边界|竖井", t):
            return dict(action="protected")
        if points or re.search(r"这里|这块|此处|选区|标记|左上|右上|左下|右下|上方|下方|中部|局部", t):
            params["local"] = True
        if re.search(r"全部标记|所有标记", t):
            params["all_marks"] = True
        return dict(action="clean", categories=categories, **params)
    return None
