"""统一限时入口：先构造完整方案，再把剩余预算用于通路和房间联合改进。"""

import math
import time

from .engine import solve as solve_core
from .model import Layout
from .refinement import refine
from .selection import score
from .validation import validate


def compatible_layout(floor, report):
    """仅接受同一合同，或明确确认拆改所关联的原保护场景；都重新验收。"""
    if report.get("status") != "completed" or "layout" not in report:
        raise ValueError("基线没有完整布局")
    if report.get("case_digest") != floor.digest:
        approval = floor.demolition
        if not approval or report.get("case_digest") != approval["base_case_digest"]:
            raise ValueError("基线不属于当前图纸合同或已确认拆改的原场景")
    layout = Layout.from_dict(report["layout"])
    check = validate(floor, layout)
    if not check["passed"]:
        raise ValueError("基线不满足当前几何约束："+"；".join(check["errors"][:3]))
    return layout


def solve(floor, seconds=120, seed=0, progress=None, strategy="joint", incumbent=None):
    if strategy == "core":
        if incumbent is not None:
            raise ValueError("沿用基线的改进任务请使用 joint 策略")
        return solve_core(floor, seconds, seed, progress)
    if strategy != "joint":
        raise ValueError("未知排房策略")
    if not math.isfinite(seconds) or seconds < 20:
        raise ValueError("联合重排的总预算至少为20秒")
    started = time.monotonic()
    deadline = started+seconds
    events = []

    def phase_progress(phase):
        def notify(event):
            value = dict(event, phase=phase,
                         phase_elapsed_seconds=event.get("elapsed_seconds"),
                         elapsed_seconds=round(time.monotonic()-started, 3))
            events.append(value)
            if progress:
                progress(value)
        return notify

    # 初始完整方案不缩小质量约束；第二阶段使用同一图纸、规则和总截止时间。
    if incumbent is not None:
        if not validate(floor, incumbent)["passed"]:
            raise ValueError("已有方案未通过当前图纸的几何验收")
        layout = incumbent
        phase_progress("已有可行方案")({"stage":"保留已验证基线", "beds":score(layout.rooms)[0],
                                         "elapsed_seconds":0})
    else:
        layout = solve_core(floor, seconds*.5, seed, phase_progress("完整方案"))
    initial_beds = sum(r.count for r in layout.rooms)
    remaining = deadline-time.monotonic()-1
    if remaining >= 5:
        layout = refine(floor, layout, remaining, seed, phase_progress("联合重排"))
    check = validate(floor, layout, enforce_shape=True)
    if not check["passed"]:
        raise RuntimeError("联合求解未通过最终验收")
    layout.diagnostics.update(engine="完整方案与剩余空间联合重排-0.3.0",
                              budget_seconds=seconds,
                              elapsed_seconds=time.monotonic()-started,
                              initial_beds=initial_beds, strategy=strategy,
                              incumbent_used=incumbent is not None,
                              progress=events, validation=check,
                              global_optimum_proven=False, agent_enabled=False)
    return layout
