"""把会话中明确确认的编号写入独立拆改场景；仅复用离线 DXF 识别适配器。"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from shapely.geometry import mapping, shape
from shapely.affinity import scale
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"server"/"src"))
from layout_core.model import Floor, parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--proposals", type=Path, required=True)
    parser.add_argument("--approved", required=True)
    parser.add_argument("--confirmation", required=True)
    parser.add_argument("--legacy", type=Path, default=ROOT.parent/"zxd-layout-ai")
    parser.add_argument("--project-output", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.project_output.exists():
        raise FileExistsError("请使用新场景文件名，不覆盖已有图纸版本")
    base = Floor.read(args.input)
    proposals = json.loads(args.proposals.read_text())
    if proposals.get("case_digest") != base.digest or proposals.get("source_sha256") != base.source["sha256"]:
        raise ValueError("核验范围与原图指纹不一致")
    approved = args.approved.split(",")
    known = {v["id"]: v for v in proposals["candidates"]}
    if not approved or len(set(approved)) != len(approved) or any(v not in known for v in approved):
        raise ValueError("确认编号无效")
    project = Path(base.provenance["project"])
    if hashlib.sha256(project.read_bytes()).hexdigest() != base.provenance["project_sha256"]:
        raise ValueError("原确认配置已经变化，不能沿用旧标注")
    code_hash = hashlib.sha256()
    for path in sorted(args.legacy.glob("layout_ai/**/*.py")):
        code_hash.update(str(path.relative_to(args.legacy)).encode())
        code_hash.update(path.read_bytes())
    if code_hash.hexdigest() != base.provenance["legacy_code_sha256"]:
        raise ValueError("离线识别适配器来源已变化，须重新核对原输入")
    raw = json.loads(project.read_text())
    masks = [shape(known[v]["mask"]) for v in approved]
    for mask in masks:
        if not mask.is_valid or mask.intersection(base.columns.union(base.public)).area > 1e-7:
            raise ValueError("确认范围无效或触及柱、公区")
        polygons = parts(mask)
        if not polygons or any(p.interiors for p in polygons):
            raise ValueError("离线识别适配器只接受无孔多边形选区")
        for polygon in polygons:
            raw["config"].setdefault("demolitionZones", []).append(
                [[x*1000/base.source["scale"], y*1000/base.source["scale"]]
                 for x,y in list(polygon.exterior.coords)[:-1]])
    args.project_output.parent.mkdir(parents=True, exist_ok=True)
    args.project_output.write_text(json.dumps(raw, ensure_ascii=False, indent=2))
    subprocess.run([sys.executable, str(ROOT/"benchmarks"/"prepare_cases.py"),
                    "--legacy", str(args.legacy.resolve()),
                    "--project", str(args.project_output.resolve()),
                    "--output", str(args.output.resolve())], check=True)
    variant = Floor.read(args.output)
    sys.path.insert(0, str(args.legacy.resolve()))
    from layout_ai.infrastructure.cad.workspace import prepare
    extracted = prepare(str(base.source["path"]), raw["config"])
    effective = scale(extracted["demolitionMask"], xfact=.001, yfact=.001, origin=(0,0))
    union = unary_union(masks)
    removed = base.fixed.difference(variant.fixed)
    if removed.difference(union.buffer(.011, join_style=2)).area > 1e-6:
        raise ValueError("识别结果改变了已确认开口以外的保护对象")
    if variant.fixed.difference(base.fixed).area > 1e-6:
        raise ValueError("拆改场景额外增加了保护几何，需单独核对")
    for name in ("boundary", "columns", "public"):
        if getattr(variant,name).symmetric_difference(getattr(base,name)).area > 1e-6:
            raise ValueError("拆改场景改变了边界、柱或公区")
    if variant.rules != base.rules:
        raise ValueError("拆改场景不允许同时放宽排房规则")
    value = variant.to_dict()
    value["name"] = base.name+"（确认局部开口）"
    scopes = [dict(known[v], status="已确认", confirmed_non_load_bearing=True,
                   can_apply=True) for v in approved]
    value["provenance"]["demolition"] = dict(
        version=1, status="confirmed", confirmed_by="当前会话用户",
        confirmation=args.confirmation, confirmed_at=datetime.now(timezone.utc).isoformat(),
        base_input=str(args.input.resolve()), base_case_digest=base.digest,
        proposals_sha256=hashlib.sha256(args.proposals.read_bytes()).hexdigest(),
        source_sha256=base.source["sha256"], approved_ids=approved,
        scopes=scopes, removed_fixed=mapping(removed), removed_fixed_area_m2=removed.area,
        effective_mask=mapping(effective),
        wall_layers=[name for name,role in raw["config"].get("roles",{}).items() if role=="wall"],
        original_source_unchanged=True,
        export_note="仅在导出副本裁切范围内的墙线；其他图层、标注和图块保留，拆改范围单独标记")
    value = Floor.from_dict(value)
    args.output.write_text(json.dumps(value.to_dict(), ensure_ascii=False, indent=2))
    print(json.dumps(dict(output=str(args.output.resolve()), case_digest=value.digest,
                          approved=approved, removed_fixed_m2=removed.area,
                          original_case_digest=base.digest),ensure_ascii=False))


if __name__ == "__main__":
    main()
