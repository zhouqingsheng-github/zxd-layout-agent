"""已确认开口的合同与 DXF 副本裁切；不推断承重属性，不展开无关图块。"""

import json
from pathlib import Path

from ezdxf import bbox
from shapely.affinity import affine_transform
from shapely.geometry import LineString, box, shape
from shapely.ops import unary_union

from .validation import lines


def confirmed(floor):
    record = floor.provenance.get("demolition")
    if record is None:
        return None
    if record.get("version") != 1 or record.get("status") != "confirmed" or not record.get("confirmation"):
        raise ValueError("拆改范围尚未确认")
    scopes = record.get("scopes", [])
    ids = record.get("approved_ids", [])
    if not ids or len(set(ids)) != len(ids) or [s.get("id") for s in scopes] != ids:
        raise ValueError("确认编号与拆改范围不一致")
    if any(s.get("confirmed_non_load_bearing") is not True for s in scopes):
        raise ValueError("存在未确认非承重属性的拆改范围")
    masks = [shape(s["mask"]) for s in scopes]
    effective = shape(record["effective_mask"])
    if any(not m.is_valid or m.is_empty for m in masks) or not effective.is_valid:
        raise ValueError("拆改范围几何无效")
    union = unary_union(masks)
    if effective.difference(union).area > 1e-7:
        raise ValueError("实际拆改超出已确认范围")
    # 此处只读取本项目标准合同；不调用旧项目解析或排房代码。
    from .model import Floor
    raw = json.loads(Path(record["base_input"]).read_text())
    if raw.get("provenance", {}).get("demolition"):
        raise ValueError("当前拆改合同须直接关联原始保护场景")
    base = Floor.from_dict(raw)
    if base.digest != record.get("base_case_digest"):
        raise ValueError("拆改对应的原始场景已经变化")
    if floor.source != base.source or record.get("source_sha256") != floor.source.get("sha256"):
        raise ValueError("拆改范围来源图纸不一致")
    for name in ("boundary", "columns"):
        if getattr(floor,name).symmetric_difference(getattr(base,name)).area > 1e-6:
            raise ValueError("拆改不能隐式改变边界或柱")
    # 后续画大堂、卫生间只增加保留公区，不得借此移除原有公区。
    if base.public.difference(floor.public).area>1e-6:
        raise ValueError("拆改项目不能移除原有公区")
    if floor.rules != base.rules:
        raise ValueError("拆改场景不能同时放宽排房规则")
    if effective.intersection(base.columns.union(base.public)).area > 1e-7:
        raise ValueError("拆改范围侵入柱或公区")
    removed = base.fixed.difference(floor.fixed)
    if floor.fixed.difference(base.fixed).area > 1e-6:
        raise ValueError("拆改场景额外改变了保护几何")
    if removed.symmetric_difference(shape(record["removed_fixed"])).area > 1e-6:
        raise ValueError("拆改几何与确认记录不一致")
    # 线裁切后重新生成20mm碰撞带，端部差异最多10mm；边界、公区、柱不使用该容差。
    if removed.difference(effective.buffer(.011, join_style=2)).area > 1e-6:
        raise ValueError("拆改改变了确认范围之外的保护对象")
    if not record.get("wall_layers") or not all(isinstance(v,str) for v in record["wall_layers"]):
        raise ValueError("未记录允许裁切的墙线来源图层")
    return dict(record, mask_geometry=union, effective_geometry=effective)


def entity_line(entity):
    if entity.dxftype() == "LINE":
        return LineString((tuple(entity.dxf.start)[:2], tuple(entity.dxf.end)[:2]))
    if entity.dxftype() == "LWPOLYLINE":
        points = list(entity.get_points("xy"))
        if len(points) > 1:
            return LineString(points+points[:1] if entity.closed else points)
    return None


def trim_copy(floor, doc, prefix):
    approval = floor.demolition
    if approval is None:
        return None
    factor = 1000/floor.source["scale"]
    ox, oy = floor.source["origin"]
    mask = affine_transform(approval["effective_geometry"], [factor,0,0,factor,ox,oy])
    space = doc.modelspace()
    changes, expected = [], {}
    removed_lines = []
    skipped = {"TEXT", "MTEXT", "DIMENSION", "ATTRIB", "ATTDEF"}
    for entity in list(space):
        if entity.dxf.layer not in approval["wall_layers"] or entity.dxftype() in skipped:
            continue
        kind = entity.dxftype()
        geometry = entity_line(entity)
        if geometry is None:
            bounds = bbox.extents([entity], fast=True)
            if bounds.has_data and box(bounds.extmin.x,bounds.extmin.y,
                                       bounds.extmax.x,bounds.extmax.y).intersects(mask):
                raise ValueError(f"拆改范围内有尚不支持精确裁切的 {kind} 实体 {entity.dxf.handle}")
            continue
        removed = geometry.intersection(mask)
        if removed.length <= 1e-5:
            continue
        if kind == "LINE" and abs(entity.dxf.start.z-entity.dxf.end.z) > 1e-6:
            raise ValueError("拆改范围中存在非平面墙线")
        if kind == "LWPOLYLINE" and any(p[2] or p[3] or p[4] for p in entity.get_points()):
            raise ValueError("带圆弧或变宽的墙多段线尚不支持精确裁切")
        remaining = geometry.difference(mask)
        fragments = lines(remaining)
        original_handle, layer = entity.dxf.handle, entity.dxf.layer
        new_handles = []
        for part in fragments:
            clone = entity.copy()
            if kind == "LINE":
                z = entity.dxf.start.z
                clone.dxf.start = (*part.coords[0],z)
                clone.dxf.end = (*part.coords[-1],z)
            else:
                clone.set_points(list(part.coords), format="xy")
                clone.closed = part.is_ring
            space.add_entity(clone)
            expected[clone.dxf.handle] = part
            new_handles.append(clone.dxf.handle)
        changes.append(dict(original_handle=original_handle, type=kind, layer=layer,
                            retained_handles=new_handles, removed_length_m=removed.length/factor))
        removed_lines.extend(lines(removed))
        space.delete_entity(entity)
    for line in removed_lines:
        space.add_lwpolyline(list(line.coords), dxfattribs={"layer":prefix+"已拆墙线"})
    # 历史墙线留在关闭的图层，避免与新方案重叠；红框范围始终可见。
    doc.layers.get(prefix+"已拆墙线").off()
    return dict(approved_ids=approval["approved_ids"], changed_entities=changes,
                changed_source_entities=len(changes),
                removed_wall_length_m=sum(c["removed_length_m"] for c in changes),
                expected_retained=expected)


def verify_trim(reread, record, factor):
    if record is None:
        return None
    maximum = 0
    for handle, expected in record["expected_retained"].items():
        entity = reread.entitydb.get(handle)
        if entity is None:
            raise RuntimeError("DXF 回读缺少保留的原墙片段")
        actual = entity_line(entity)
        if actual is None:
            raise RuntimeError("DXF 回读原墙片段类型变化")
        maximum = max(maximum, actual.hausdorff_distance(expected)/factor)
    if maximum > 1e-6:
        raise RuntimeError("DXF 回读保留墙线误差超限")
    return dict((k,v) for k,v in record.items() if k!="expected_retained") | dict(
        max_retained_wall_error_m=maximum)
