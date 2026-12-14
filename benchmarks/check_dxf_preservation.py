"""核验 DXF 副本：确认墙线之外的原实体保留，且无整图图块展开。"""

import argparse
import hashlib
import json
from pathlib import Path

import ezdxf
from ezdxf.lldxf.tagwriter import TagCollector


def semantic_tags(entity):
    # 只忽略本机 ezdxf 实体定义明确列出的默认值省略，其他标签逐项比较。
    defaults = {("LWPOLYLINE","AcDbPolyline",43):0,
                ("MTEXT","AcDbMText",73):1, ("MTEXT","AcDbMText",44):1.0,
                ("INSERT","AcDbAttribute",280):0}
    result, subclass = [], ""
    for tag in TagCollector.dxftags(entity):
        if tag.code==100:
            subclass=tag.value
        key=(entity.dxftype(),subclass,tag.code)
        if key in defaults and tag.value==defaults[key]:
            continue
        result.append(tag)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    floor = json.loads(args.input.read_text())
    report = json.loads(args.result.read_text())
    export = report.get("dxf_roundtrip", report)
    source = Path(floor["source"]["path"])
    if hashlib.sha256(source.read_bytes()).hexdigest()!=floor["source"]["sha256"]:
        raise ValueError("源图哈希不一致")
    before, after = ezdxf.readfile(source), ezdxf.readfile(export["path"])
    changes = export.get("demolition",{}).get("changed_entities",[])
    changed = {v["original_handle"] for v in changes}
    retained = {h for v in changes for h in v["retained_handles"]}
    checked, default_width_omissions, errors = 0, 0, []
    original_handles = {e.dxf.handle for e in before.modelspace()}
    for entity in before.modelspace():
        handle = entity.dxf.handle
        if handle in changed:
            if after.entitydb.get(handle) is not None:
                errors.append(f"已裁切的原实体仍保留：{handle}")
            continue
        other = after.entitydb.get(handle)
        if other is None or semantic_tags(entity)!=semantic_tags(other):
            errors.append(f"范围外原实体变化：{handle}")
        elif TagCollector.dxftags(entity)!=TagCollector.dxftags(other):
            default_width_omissions += 1
        checked += 1
    unexpected = [e.dxf.handle for e in after.modelspace()
                  if e.dxf.handle not in original_handles and e.dxf.handle not in retained
                  and not e.dxf.layer.startswith("独立排房_")]
    errors.extend(f"未记录的新增底图实体：{h}" for h in unexpected)
    result = dict(passed=not errors, original_source_sha256=floor["source"]["sha256"],
                  unchanged_source_entities_checked=checked,
                  changed_source_entities=len(changed),
                  normalized_default_tag_entities=default_width_omissions,
                  normalization="仅忽略默认零常宽、默认文字行距、默认属性锁定标志的省略；其他标签完整对比",
                  source_insert_count=len(before.modelspace().query("INSERT")),
                  output_insert_count=len(after.modelspace().query("INSERT")),
                  errors=errors, result_dxf=export["path"])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False))
    if errors:
        raise SystemExit(2)


if __name__=="__main__":
    main()
