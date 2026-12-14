"""串行实图对照；统一预算，隔离进程，记录超时，不把失败记成零床。"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server" / "src"))

from layout_core.cli import source_hash
from layout_core.model import Floor, Layout
from layout_core.validation import metrics, validate


def python_hash(directory):
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*.py")):
        digest.update(str(path.relative_to(directory)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def run_process(command, output, seconds, grace=15):
    started = time.monotonic()
    log = output.with_name(output.stem+"运行日志.log")
    timed_out = False
    with log.open("w") as stream:
        process = subprocess.Popen(command, cwd=ROOT,
                                   env=dict(os.environ, PYTHONPATH=str(ROOT/"server"/"src")),
                                   stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        try:
            process.wait(timeout=seconds+grace)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    result = dict(status="timeout" if timed_out else "failed",
                  process_elapsed_seconds=time.monotonic()-started,
                  watchdog_grace_seconds=grace, returncode=process.returncode,
                  result_path=str(output.resolve()), log_path=str(log.resolve()))
    if not timed_out and process.returncode == 0 and output.exists():
        try:
            result["report"] = json.loads(output.read_text())
            result["status"] = result["report"].get("status", "failed")
        except (ValueError, OSError) as error:
            result["error"] = f"结果读取失败：{error}"
    elif timed_out:
        result["error"] = "进程超过求解预算及显式宽限，已停止；没有可比较的完成结果"
    else:
        result["error"] = "进程失败或没有输出完整结果，见运行日志"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--legacy", type=Path, default=ROOT.parent/"zxd-layout-ai")
    parser.add_argument("--seconds", type=float, default=120)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--engines", default="legacy_native,legacy_beds,core,joint")
    parser.add_argument("--grace", type=float, default=15)
    args = parser.parse_args()
    kinds = {"legacy_native": "旧算法原目标", "legacy_beds": "旧算法床位目标",
             "core": "新核心", "joint": "联合重排"}
    engines = args.engines.split(",")
    if not engines or any(v not in kinds for v in engines):
        parser.error("引擎必须为 legacy_native,legacy_beds,core,joint 中的选项")
    if args.seconds < 20 or args.grace < 0:
        parser.error("预算至少20秒，宽限不能为负数")
    # 使用新目录，禁止把上一轮结果覆盖成这一轮的证据。
    args.output_dir.mkdir(parents=True, exist_ok=False)
    legacy_hash = python_hash(args.legacy/"layout_ai") if any(v.startswith("legacy") for v in engines) else None
    summary = dict(core_source_sha256=source_hash(), legacy_source_sha256=legacy_hash,
                   budget_seconds_per_engine=args.seconds, seed=args.seed,
                   cache=False, sequential=True, cases=[])
    for index, path in enumerate(args.input, 1):
        floor = Floor.read(path)
        name = re.sub(r"[^\w\-\u4e00-\u9fff]", "_", floor.name)
        folder = args.output_dir/f"{index:02d}_{name}"
        folder.mkdir()
        case = dict(input_path=str(path.resolve()), case_digest=floor.digest,
                    name=floor.name, comparisons=[])
        summary["cases"].append(case)
        for engine in engines:
            out = folder/(kinds[engine]+"结果.json")
            if engine.startswith("legacy"):
                command = [sys.executable, str(ROOT/"benchmarks"/"run_legacy.py"),
                           "--legacy", str(args.legacy.resolve()), "--input", str(path.resolve()),
                           "--output", str(out.resolve()), "--seconds", str(args.seconds)]
                if engine == "legacy_beds":
                    command.append("--align-objective")
            else:
                command = [sys.executable, "-m", "layout_core.cli", "solve", "--input", str(path.resolve()),
                           "--output", str(out.resolve()), "--seconds", str(args.seconds),
                           "--seed", str(args.seed), "--strategy", engine, "--export-dxf"]
            print(json.dumps(dict(stage="开始实图对比", case=floor.name, engine=kinds[engine],
                                  seconds=args.seconds), ensure_ascii=False), flush=True)
            entry = run_process(command, out, args.seconds, args.grace)
            report = entry.pop("report", None)
            entry.update(engine=kinds[engine], configured_budget_seconds=args.seconds,
                         core_source_sha256=source_hash())
            if report is not None:
                entry.update(reported_elapsed_seconds=report.get("elapsed_seconds"),
                             reported_code_sha256=report.get("core_source_sha256"),
                             error=report.get("error"),
                             native_validation_errors=report.get("native_validation_errors"))
                if report.get("case_digest") != floor.digest:
                    entry.update(status="invalid", error="输入指纹不一致")
                elif report.get("status") == "completed" and "layout" in report:
                    layout = Layout.from_dict(report["layout"])
                    entry.update(validation=validate(floor, layout), metrics=metrics(floor, layout))
                    if not entry["validation"]["passed"]:
                        entry["status"] = "invalid"
            # 未完成的方案没有 beds=0，防止错误地计算增床比例。
            case["comparisons"].append(entry)
            summary["core_changed_during_run"] = source_hash() != summary["core_source_sha256"]
            target = args.output_dir/"实图算法对比汇总.json"
            target.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
            print(json.dumps(entry, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
