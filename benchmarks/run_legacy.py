"""在独立进程中运行旧引擎；只读其源码，不加载/写入历史布局缓存。"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--align-objective", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.legacy.resolve()))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server" / "src"))
    from shapely.affinity import scale
    from layout_core.model import Floor, Layout, Room
    from layout_ai.domain.room_geometry import FloorProblem, validate
    import layout_ai.domain.room_mix as mix
    import layout_ai.infrastructure.persistence.room_incumbent as cache

    # solve_problem 即使 persist=False 也会读取缓存；显式禁用，避免带入人工改图。
    cache.load = lambda *a, **kw: None
    cache.load_candidate = lambda *a, **kw: None
    if args.align_objective:
        def priority(rooms, objective="beds"):
            rooms = list(rooms)
            regular = [r for r in rooms if r["kind"] != "triple"]
            regular_beds = sum(len(r["bedPlacements"]) for r in regular)
            total = sum(len(r["bedPlacements"]) for r in rooms)
            return regular_beds, total, len(regular), -(len(rooms) - len(regular))

        def scalar(regular_rooms, regular_beds, total_rooms, total_beds,
                   triples, room_bound, objective="beds"):
            return regular_beds * (int(room_bound) * 3 + 1) + total_beds

        mix.solution_priority = priority
        mix.residual_triple_priority = scalar
        mix.priority_bound = lambda n: (int(n) * 3 + 1) ** 2
    # 必须在上述补丁之后导入，补丁仅影响当前比较进程。
    from layout_ai.infrastructure.optimization.room_solver import solve_problem

    floor = Floor.read(args.input)
    r = floor.rules
    mm = lambda g: scale(g, xfact=1000, yfact=1000, origin=(0, 0))
    metre = lambda g: scale(g, xfact=0.001, yfact=0.001, origin=(0, 0))
    params = dict(floor.provenance["legacy_params"])
    params.update(singlePercent=50, doublePercent=50, ratioTolerance=50,
                  minAreaPerPerson=r.area_per_bed, bedAccess=r.bed_access * 1000,
                  corridor=r.corridor_width * 1000, corridorWall=r.corridor_wall * 1000,
                  partition=r.partition * 1000, door=r.door_width * 1000,
                  objective="beds", requireCorridorLoop=r.require_loop,
                  roomSizing="capacity", supplementTriples=r.allow_residual_triples,
                  searchBudgetSeconds=args.seconds, autoInspectionRounds=1)
    problem = FloorProblem.from_data(dict(params=params, boundary=mm(floor.boundary),
                obstacles=mm(floor.obstacles), columns=mm(floor.columns),
                publicMask=mm(floor.public), entries=[(x*1000, y*1000) for x, y in floor.exits],
                sourceHash=floor.source["sha256"]))
    start = time.monotonic()
    log = []
    def progress(message):
        log.append(dict(seconds=time.monotonic()-start, message=message))
        print(message, flush=True)
    try:
        raw = solve_problem(problem, progress=progress,
                            persist_incumbent=False, candidate_cache=False)
    except Exception as error:
        report = dict(engine="旧算法-仅对齐床位目标" if args.align_objective else "旧算法-原目标",
                      status="failed", case_digest=floor.digest, rules=asdict(r),
                      budget_seconds=args.seconds, elapsed_seconds=time.monotonic()-start,
                      error=f"{type(error).__name__}: {error}", log=log, cache=False,
                      objective_patch=args.align_objective)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps(report, ensure_ascii=False), flush=True)
        return
    elapsed = time.monotonic() - start
    errors = validate(problem, raw["rooms"], raw["corridor"], raw["centerlines"],
                      check_ratio=True)
    rooms = [Room(metre(v["construction"]), metre(v["net"]), metre(v["door"]),
                  [metre(b) for b in v["bedPlacements"]], v["front"], f"旧-{i+1}")
             for i, v in enumerate(raw["rooms"])]
    layout = Layout(rooms, metre(raw["corridor"]), metre(raw["centerlines"]))
    report = dict(engine="旧算法-仅对齐床位目标" if args.align_objective else "旧算法-原目标",
                  case_digest=floor.digest, rules=asdict(r), budget_seconds=args.seconds,
                  status="completed", elapsed_seconds=elapsed, cache=False, native_validation_errors=errors,
                  log=log,
                  objective_patch=args.align_objective, layout=layout.to_dict())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(dict(output=str(args.output), rooms=len(rooms),
                          beds=sum(v.count for v in rooms), seconds=elapsed,
                          native_errors=errors), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
