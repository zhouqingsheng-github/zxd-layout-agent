"""样例测算在内存中试排，模型只接收样例要点与两版汇总指标。"""

import json
import re

from layout_core.model import Floor
from layout_core.reference import comparison
from layout_core.refinement import column_zones, refine
from layout_core.solver import compatible_layout
from .storage import read_json


def asks_for_trial(text):
    """仅显式试排对比短指令进入只读试排，一般排房和经验询问走普通对话。"""
    return bool(re.fullmatch(
        r"(?:请|帮我|请帮我)?(?:按|用|参考|参照)?(?:人工)?(?:排房)?(?:样例|参考图)"
        r"(?:做一次|进行|重新)?(?:测算|试排对比)(?:一下)?[。！!]?", re.sub(r"\s+", "", text)))


def ensure_current(repo, project):
    current = repo.project(project["id"])
    if any(current[key] != project[key] for key in ("revision_id", "latest_result_id")):
        raise ValueError("测算期间图纸或方案已更新，请基于最新方案重新测算")


def trial_metrics(repo, project, stopped):
    if project["status"] != "ready" or not project.get("latest_result_id"):
        raise ValueError("请先生成完整布局，再按样例测算")
    pid = project["id"]
    floor = Floor.read(repo.floor_path(pid, project["revision_id"]))
    report = read_json(repo.result_dir(pid, project["latest_result_id"])/"report.json")
    baseline = compatible_layout(floor, report)

    def check_stop(_):
        if stopped.is_set():
            raise ValueError("已停止本轮试排")

    # 先探索柱旁，再搜索成片余量和其他柱位。refine 内部复制基线，不生成或切换项目结果。
    trial = refine(floor, baseline, seconds=75, progress=check_stop,
                   priority_zone="C1" if column_zones(floor) else None)
    check_stop(None)
    return comparison(floor, baseline, trial)


def analysis_messages(data):
    prompt = """你是酒店排房分析师。根据人工样例提炼的做法和同图两版实测汇总，给出简明中文结论。
界面已显示床位、净利用率和余量对比，直接分析哪些做法有数据支持、哪些还只是候选。
核算单双三人间变化对增床的贡献，结合包柱、双侧共用走廊、背靠背房间或每床走廊面积的变化，指出代价和下一步试排优先项。
严格区分房间数和床位数，避免重复计数或将相关性视为因果。相近尺寸为零时不得称已采用该房型。
不可把余量直接折算成新增床位，不能假设柱体可拆，不能编造图纸位置、已执行的修改或消防结论。
只输出两至三条要点，200字以内，不输出字段名、思考过程或标题。"""
    return [dict(role="system", content=prompt),
            dict(role="user", content=json.dumps(data, ensure_ascii=False, allow_nan=False))]


def summary(data):
    a, b = data["before"], data["trial"]
    return (f"**样例试排　{a['beds']} → {b['beds']} 床**（{a['rooms']} → {b['rooms']} 间）\n"
            f"净利用率 {a['utilization_pct']:.2f}% → {b['utilization_pct']:.2f}%\n"
            f"剩余面积 {a['leftover_m2']:.2f} → {b['leftover_m2']:.2f} ㎡\n"
            "限时试排，原方案未改动。几何校验通过，消防待核验。\n\n")
