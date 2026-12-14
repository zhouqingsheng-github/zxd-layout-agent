"""客户端明确确认的非承重隔墙拆改；预检副本，保留范围和撤销版本。"""

from copy import deepcopy
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

import ezdxf
from ezdxf import bbox
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Polygon, box, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from layout_core.demolition import entity_line, trim_copy
from layout_core.erasure import apply_erasure
from layout_core.model import Floor, parts
from layout_core.validation import lines
from .drawing import layer_role
from .storage import atomic_json, now


@dataclass
class Recognition:
    document: ezdxf.document.Drawing
    mask: BaseGeometry
    wall_layers: set[str]
    preview: dict


def _wall_layer(layer):
    return (layer_role(layer) == "wall" and re.search(r"WALL|WLL|墙", layer, re.I)
            and not re.search(r"WINDOW|DOOR|窗|门", layer, re.I))


def _straight_wall(entity):
    if entity.dxftype() == "LINE":
        return abs(entity.dxf.start.z-entity.dxf.end.z) <= 1e-6
    if entity.dxftype() == "LWPOLYLINE":
        return (tuple(entity.dxf.extrusion) == (0, 0, 1)
                and not any(p[2] or p[3] or p[4] for p in entity.get_points()))
    return False


def _protected(scene, area, eligible_handles):
    for entity in scene["entities"]:
        role, points = entity["role"], entity.get("points")
        if not points or role not in ("boundary", "fixed", "column", "wall"):
            continue
        if role == "wall" and entity.get("source_handle") in eligible_handles:
            continue
        contour = LineString(points + points[:1] if entity.get("closed") else points)
        if role == "boundary":
            # 闭合边界仅保护轮廓，不能把整个楼层都视为实心障碍。
            geometry = contour.buffer(.02)
        elif entity.get("footprint"):
            geometry = shape(entity["footprint"])
        elif role in ("fixed", "column") and contour.is_ring:
            geometry = Polygon(contour)
        else:
            geometry = contour.buffer(.01)
        if geometry.intersects(area):
            yield geometry


def recognize(floor, scene, selection):
    """框只限定查找范围。预览和保存都从原图重算，永不由框推断承重属性。"""
    if selection is None or not selection.is_valid or selection.area <= 0:
        raise ValueError("请按住鼠标拖过要拆改的隔墙")
    if floor.available.is_empty:
        raise ValueError("当前可排边界内没有可用空间，请核对整层边界")
    area = selection.intersection(floor.boundary.buffer(-.02, join_style=2))
    if area.area <= 0:
        raise ValueError("没有框到可排边界内部，请拖过图内的隔墙")
    protected = [floor.columns, floor.public,
                 floor.fixed.buffer(-.06, join_style=2).buffer(.06, join_style=2)]
    previous = floor.demolition
    if previous:
        area = area.difference(previous["effective_geometry"])
    source = Path(floor.source["path"])
    if hashlib.sha256(source.read_bytes()).hexdigest() != floor.source["sha256"]:
        raise ValueError("源图已经变化，请重新导入核实")
    document = ezdxf.readfile(source)
    apply_erasure(floor, document)
    factor = 1000 / floor.source["scale"]
    ox, oy = floor.source["origin"]
    transform = [1/factor, 0, 0, 1/factor, -ox/factor, -oy/factor]
    candidates, handles = [], set()
    for entity in document.modelspace():
        layer = entity.dxf.layer
        if not _wall_layer(layer) or (previous and layer not in previous["wall_layers"]):
            continue
        geometry = entity_line(entity)
        if geometry is None or not _straight_wall(entity):
            # 图块、弧线等只作为保护范围使用，避免在导出时按直线截断。
            bounds = bbox.extents([entity], fast=True)
            if bounds.has_data:
                envelope = box(bounds.extmin.x, bounds.extmin.y, bounds.extmax.x, bounds.extmax.y)
                protected.append(affine_transform(envelope, transform).buffer(.01))
            if geometry is not None:
                protected.append(affine_transform(geometry, transform).buffer(.01))
            continue
        local = affine_transform(geometry, transform)
        if local.intersects(area):
            candidates.append((layer, local))
            handles.add(entity.dxf.handle)

    protected.extend(_protected(scene, area, handles))
    safe = area.difference(unary_union(protected).buffer(.001))
    segments = []
    for _, line in candidates:
        segments.extend(part for part in lines(line.intersection(safe).intersection(floor.fixed))
                        if part.length > 1e-5)
    if not segments:
        raise ValueError("框内没有可选墙线，已跳过保护区域、已拆部分和无法精确裁切的对象")

    # 只在命中的墙线附近裁切，保留框内其余几何和框外的同一条墙。
    band = unary_union(segments).buffer(.03, cap_style=2)
    mask = unary_union(parts(band.intersection(safe)))
    removed = floor.fixed.intersection(mask)
    if removed.area < 1e-9 or not mask.is_valid:
        raise ValueError("未识别到可拆改的墙线，请拖过隔墙再试")
    wall_layers, paths = set(), []
    for layer, line in candidates:
        for part in lines(line.intersection(mask)):
            if part.length > 1e-5:
                paths.append(list(part.coords))
                wall_layers.add(layer)
    if not paths:
        raise ValueError("没有框到有效墙线，请重新框选")
    fingerprint = hashlib.sha256(floor.digest.encode() + mask.normalize().wkb).hexdigest()
    return Recognition(document, mask, wall_layers, dict(preview_id=fingerprint, lines=paths))


def prepare(floor, scene, selection, base_path, preview_id):
    result = recognize(floor, scene, selection)
    if preview_id != result.preview["preview_id"]:
        raise ValueError("识别结果已变化，请重新框选并确认墙线")
    document, mask, wall_layers = result.document, result.mask, result.wall_layers
    removed = floor.fixed.intersection(mask)
    previous = floor.demolition
    value = deepcopy(floor.to_dict())
    if previous:
        base = Floor.read(previous["base_input"])
        scopes = deepcopy(previous["scopes"])
        effective = previous["effective_geometry"].union(mask)
        wall_layers.update(previous["wall_layers"])
    else:
        raw = floor.to_dict()
        if floor.provenance.get("original_public"):
            raw["public"] = floor.provenance["original_public"]
        base = Floor.from_dict(raw)
        scopes, effective = [], mask
    ids = {item["id"] for item in scopes}
    index = 1
    while f"D{index:02d}" in ids:
        index += 1
    ident = f"D{index:02d}"
    scopes.append(dict(id=ident, mask=mapping(mask), confirmed_non_load_bearing=True,
                       confirmation="用户在客户端勾选确认预览标红墙线为非承重隔墙", confirmed_at=now()))
    value["fixed"] = mapping(floor.fixed.difference(mask))
    value["provenance"]["demolition"] = dict(
        version=1, status="confirmed", confirmation="沿用既有确认及客户端逐范围非承重隔墙确认",
        scopes=scopes, approved_ids=[s["id"] for s in scopes],
        effective_mask=mapping(effective), removed_fixed=mapping(base.fixed.difference(shape(value["fixed"]))),
        base_input=str(base_path), base_case_digest=base.digest, source_sha256=floor.source["sha256"],
        wall_layers=sorted(wall_layers))
    atomic_json(base_path, base.to_dict())
    try:
        updated = Floor.from_dict(value)
        document.layers.new("独立排房_已拆墙线", dxfattribs={"color": 1})
        check = trim_copy(updated, document, "独立排房_")
    except Exception:
        Path(base_path).unlink(missing_ok=True)
        raise
    entities = []
    for entity in scene["entities"]:
        if entity["role"] != "wall" or entity["layer"] not in wall_layers or not entity.get("points"):
            entities.append(entity)
            continue
        coordinates = entity["points"]
        original = LineString(coordinates + coordinates[:1] if entity.get("closed") else coordinates)
        remaining = original.difference(effective)
        if original.equals(remaining):
            entities.append(entity)
        else:
            for part_index, part in enumerate(lines(remaining)):
                fragment = dict(entity, id=f'{entity["id"]}~{ident}~{part_index}',
                                points=[list(p) for p in part.coords], closed=part.is_ring)
                fragment.pop("footprint", None)
                entities.append(fragment)
    scene["entities"] = entities
    return value, dict(id=ident, removed_fixed_m2=removed.area,
                       changed_source_entities=check["changed_source_entities"],
                       confirmation="已确认非承重；原图不变，导出副本裁切墙线")
