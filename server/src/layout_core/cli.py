"""命令行入口；无需 Agent、模型密钥或旧引擎运行时。"""

import argparse
from dataclasses import asdict
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys

from .solver import compatible_layout, solve
from .export import dxf, svg
from .model import Floor, Layout
from .refinement import refine
from .marked import refine_marks
from .validation import metrics, validate


def source_hash():
    digest = hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description="独立排房核心：标准几何输入 → 布局 → 独立验收")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("solve")
    run.add_argument("--input", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--seconds", type=float, default=60)
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--strategy", choices=("core", "joint"), default="joint")
    run.add_argument("--incumbent", type=Path, help="同一合同或确认拆改原场景的已验证方案")
    run.add_argument("--export-dxf", action="store_true")
    improve = commands.add_parser("refine")
    improve.add_argument("--input", type=Path, required=True)
    improve.add_argument("--result", type=Path, required=True)
    improve.add_argument("--output", type=Path, required=True)
    improve.add_argument("--seconds", type=float, default=60)
    improve.add_argument("--seed", type=int, default=0)
    improve.add_argument("--priority-zone", help="基线方案中优先搜索的剩余区 P1 或柱位 C1 等编号")
    improve.add_argument("--marks", type=Path, help="当前方案指定的浪费标记快照")
    improve.add_argument("--export-dxf", action="store_true")
    check = commands.add_parser("verify")
    check.add_argument("--input", type=Path, required=True)
    check.add_argument("--result", type=Path, required=True)
    export = commands.add_parser("export")
    export.add_argument("--input", type=Path, required=True)
    export.add_argument("--result", type=Path, required=True)
    export.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    floor = Floor.read(args.input)
    if args.command in ("solve", "refine"):
        def progress(event):
            print(json.dumps(event, ensure_ascii=False), flush=True)
        previous = None
        baseline_path = None
        if args.command == "refine":
            previous = json.loads(args.result.read_text())
            baseline_path = args.result
            if args.output.resolve() == args.result.resolve():
                raise ValueError("重排结果必须另存，保留原方案用于比较")
            base = compatible_layout(floor, previous)
            if args.marks:
                marks = json.loads(args.marks.read_text())
                layout = refine_marks(floor, base, marks, args.seconds, progress)
            else:
                layout = refine(floor, base, args.seconds, args.seed, progress, priority_zone=args.priority_zone)
            elapsed = layout.diagnostics["refinement"]["seconds"]
            strategy = "marked" if args.marks else "refine"
        else:
            incumbent = None
            if args.incumbent is not None:
                baseline_path = args.incumbent
                if args.output.resolve() == baseline_path.resolve():
                    raise ValueError("改进结果必须另存，不能覆盖已有方案")
                previous = json.loads(baseline_path.read_text())
                incumbent = compatible_layout(floor, previous)
            layout = solve(floor, args.seconds, args.seed, progress, args.strategy, incumbent)
            elapsed = layout.diagnostics["elapsed_seconds"]
            strategy = args.strategy
        report = dict(status="completed", engine="独立算法-"+strategy, case_digest=floor.digest,
                      core_source_sha256=source_hash(), rules=asdict(floor.rules),
                      budget_seconds=args.seconds, elapsed_seconds=elapsed, strategy=strategy,
                      seed=args.seed, cache=False, validation=validate(floor, layout, enforce_shape=strategy != "marked"),
                      metrics=metrics(floor, layout), layout=layout.to_dict(),
                      environment=dict(python=platform.python_version(), platform=platform.platform(),
                         packages={n: importlib.metadata.version(n) for n in ("ezdxf", "shapely", "pyscipopt", "numpy")}))
        if previous is not None:
            report.update(baseline_result=str(baseline_path.resolve()),
                          baseline_case_digest=previous.get("case_digest"),
                          incumbent_used=True,
                          baseline_core_source_sha256=previous.get("core_source_sha256"),
                          total_solver_budget_seconds=previous.get("total_solver_budget_seconds",
                                                                previous["budget_seconds"])+args.seconds,
                          total_solver_elapsed_seconds=previous.get("total_solver_elapsed_seconds",
                                                                 previous["elapsed_seconds"])+elapsed)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        svg(floor, layout, args.output.with_suffix(".svg"))
        if args.export_dxf:
            report["dxf_roundtrip"] = dxf(floor, layout, args.output.with_suffix(".dxf"))
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        print(json.dumps(dict(output=str(args.output.resolve()), **report["metrics"],
                              elapsed_seconds=report["elapsed_seconds"]), ensure_ascii=False), flush=True)
    else:
        report = json.loads(args.result.read_text())
        if report.get("case_digest") != floor.digest:
            raise ValueError("结果指纹与当前输入不一致，禁止跨图纸或跨约束复用结果")
        layout = Layout.from_dict(report["layout"])
        if args.command == "verify":
            result = dict(validation=validate(floor, layout), metrics=metrics(floor, layout))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if not result["validation"]["passed"]:
                sys.exit(2)
        else:
            svg(floor, layout, args.output.with_suffix(".svg"))
            print(json.dumps(dxf(floor, layout, args.output.with_suffix(".dxf")), ensure_ascii=False))


if __name__ == "__main__":
    main()
