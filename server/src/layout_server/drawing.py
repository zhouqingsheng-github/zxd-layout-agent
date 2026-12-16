"""独立 DXF 读取与场景合同；原实体保持只读，歧义通过 findings 返回。"""

from collections import Counter, defaultdict
import hashlib
import math
from pathlib import Path
import re

import ezdxf
from ezdxf import disassemble, units
from ezdxf.path import make_path
from shapely import get_parts, union_all
from shapely.errors import GEOSException
from shapely.geometry import LineString, Polygon, mapping, shape
from shapely.ops import polygonize, unary_union

from layout_core.model import Floor, Rules, parts


def layer_role(name):
    if re.search(r"COLUMN|柱",name,re.I):
        return "column"
    if re.search(r"STAIR|楼梯|电梯|剪力|承重|竖井|SHAFT",name,re.I):
        return "fixed"
    if re.search(r"BOUNDARY|OUTLINE|边界|轮廓|可布|可排",name,re.I):
        return "boundary"
    if re.search(r"WALL|WLL|墙|WINDOW|窗|DOOR|门",name,re.I):
        return "wall"
    return "ignore"


def auxiliary(name):
    return layer_role(name)=="ignore" and bool(re.search(
        r"TUKUAN|FURN|AXIS|DIM|ANNO|TEXT|TITLE|图框|家具|标注|文字|轴网",name,re.I))


def entity_obstacle(entity, *, strict=False):
    """导入、确认边界、抹除统一使用同一份底图占用几何，单位为米。"""
    role=entity["role"]
    points=entity.get("points")
    if role not in ("wall","fixed","column") or not points:
        return None
    solid=role in ("fixed","column") and entity.get("closed")
    if "footprint" in entity:
        obstacle=shape(entity["footprint"])
        if solid:
            return unary_union([Polygon(p.exterior) for p in parts(obstacle)])
        return obstacle
    if solid:
        polygon=Polygon(points)
        if polygon.is_valid:
            return polygon
        if strict:
            raise ValueError("保护对象轮廓无效，请先在 CAD 中修复")
    return LineString(points).buffer(.01,cap_style=2,join_style=2)


def _wall_gaps(network):
    """仅连接同一直线上相向的悬空墙端。补线只用于识别，门洞仍可通行。"""
    ends=defaultdict(list)
    for segment in get_parts(network):
        coords=segment.coords
        if len(coords)<2:
            continue
        ends[coords[0]].append(coords[1])
        ends[coords[-1]].append(coords[-2])
    rows=defaultdict(list)
    for point,neighbors in ends.items():
        if len(neighbors)!=1:
            continue
        for axis in (0,1):
            if abs(point[1-axis]-neighbors[0][1-axis])<1e-6:
                rows[axis,point[1-axis]].append((point[axis],point,point[axis]-neighbors[0][axis]))
    for row in rows.values():
        row.sort()
        for (x,a,dx),(y,b,dy) in zip(row,row[1:]):
            if dx>0 and dy<0 and 0<y-x<=1.6:
                yield LineString([a,b])


def _infer_boundary(entities, candidates):
    """优先使用专用图层，分段墙线按实际连接关系拼面，保留外墙的凹口。"""
    explicit = [c for c in candidates if c["explicit"]]
    if explicit:
        return explicit

    role = "boundary" if any(e["role"] == "boundary" and e.get("points") for e in entities) else "wall"
    edges = [LineString(e["points"]) for e in entities if e["role"] == role and e.get("points")]
    if not edges or any(edge.is_closed and not edge.is_simple for edge in edges):
        return []
    # 仅对构面副本消除 CAD 坐标换算的浮点尾差。
    grid = 1e-6
    try:
        network = union_all(edges, grid_size=grid)
        for attempt in range(2):
            if attempt:
                gaps=list(_wall_gaps(network))
                if not gaps:
                    break
                network=union_all([network,*gaps],grid_size=grid)
            shells=union_all(list(polygonize(network)),grid_size=grid)
            # 单个房间也可能闭合，不能忽略外围尚未闭合的墙线。
            if shells.is_empty or not shells.buffer(grid*2).covers(network):
                continue
            usable=[p for p in parts(shells) if p.is_valid and p.area>=4 and not p.buffer(-.5).is_empty]
            return [dict(id=f"outline:{i}",layer="边界线" if role=="boundary" else "墙线轮廓",
                         area_m2=p.area,explicit=False,geometry=mapping(p))
                    for i,p in enumerate(sorted(usable,key=lambda p:-p.area))]
    except GEOSException:
        return []
    return []


def analyze(path, floor=None, millimeters_per_unit=None, origin=None, *, infer_boundary=True):
    source = Path(path)
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    try:
        document = ezdxf.readfile(source)
    except (OSError, ezdxf.DXFError, UnicodeError) as error:
        raise ValueError("无法读取 DXF，请导出为有效的二维 DXF 后重试") from error
    detected = None
    try:
        header_unit = int(document.header.get("$INSUNITS",0))
        if header_unit:
            detected = units.conversion_factor(header_unit,units.MM)
    except (ValueError,TypeError,OverflowError):
        pass
    scale = floor.source["scale"] if floor else millimeters_per_unit or detected
    unit_source = "dxf" if detected else "default"
    if floor or millimeters_per_unit:
        unit_source = "floor" if floor else "manual"
    confirmed_unit = scale is not None
    scale = scale or 1.0
    if not math.isfinite(scale) or scale<=0:
        raise ValueError("图纸单位无效")
    paths, texts, unsupported = [], [], Counter()
    serial, unclosed_structure = 0, 0

    def visit(entity, inherited=None, owner=None, depth=0, annotation=False):
        nonlocal serial
        if depth>24 or serial>100000:
            raise ValueError("图纸图块层级或实体数量超过当前解析范围")
        kind = entity.dxftype()
        layer = entity.dxf.get("layer","0")
        if layer=="0" and inherited:
            layer=inherited
        handle = owner or entity.dxf.get("handle") or "virtual"
        if kind in ("INSERT","DIMENSION","LEADER","MLEADER","MLINE"):
            try:
                for child in entity.virtual_entities():
                    visit(child,layer,handle,depth+1,annotation or kind!="INSERT")
            except (AttributeError,ezdxf.DXFError,NotImplementedError):
                unsupported[kind]+=1
            return
        serial+=1
        ident=f"{handle}:{serial}"
        role = "ignore" if annotation else layer_role(layer)
        if kind in ("TEXT","MTEXT","ATTRIB","ATTDEF"):
            position=entity.dxf.get("insert")
            if position is None:
                return
            text=entity.plain_text() if hasattr(entity,"plain_text") else entity.dxf.get("text","")
            texts.append(dict(id=ident,source_handle=handle,type=kind,layer=layer,role="ignore",
                              text=str(text)[:4000],position=[position.x,position.y],
                              height=entity.dxf.get("char_height" if kind=="MTEXT" else "height",100)))
            return
        if kind in ("POINT","VIEWPORT","IMAGE","WIPEOUT"):
            return
        try:
            primitive=disassemble.make_primitive(entity,max_flattening_distance=2/scale)
            if primitive.path is None:
                mesh=primitive.mesh
                if mesh is None:
                    unsupported[kind]+=1
                    return
                vertices=list(mesh.vertices)
                if vertices and max(v.z for v in vertices)-min(v.z for v in vertices)>1e-5:
                    unsupported["非平面"+kind]+=1
                    return
                faces=[[[float(vertices[i].x),float(vertices[i].y)] for i in face]
                       for face in mesh.faces if len(face)>=3]
                if not faces:
                    return
                try:
                    coordinates=[[v.x,v.y] for v in make_path(entity).flattening(2/scale)]
                except (TypeError,ValueError):
                    coordinates=faces[0]+faces[0][:1]
                paths.append(dict(id=ident,source_handle=handle,type=kind,layer=layer,role=role,
                                  points=coordinates,faces=faces,
                                  closed=math.dist(coordinates[0],coordinates[-1])<1e-6))
                return
            for sub in primitive.path.sub_paths():
                coordinates=[[float(v.x),float(v.y)] for v in sub.flattening(2/scale)]
                if len(coordinates)<2 or any(not math.isfinite(c) for xy in coordinates for c in xy):
                    continue
                closed=math.dist(coordinates[0],coordinates[-1])<1e-6
                paths.append(dict(id=f"{ident}:{len(paths)}",source_handle=handle,type=kind,
                                  layer=layer,role=role,points=coordinates,closed=closed))
        except (ValueError,ezdxf.DXFError,NotImplementedError):
            unsupported[kind]+=1

    for entity in document.modelspace():
        visit(entity)
    if not paths:
        raise ValueError("图纸没有可显示的二维几何")
    structural=[p for p in paths if p["role"]!="ignore" and not auxiliary(p["layer"])]
    bounds_source=[xy for p in structural or paths for xy in p["points"]]
    if floor:
        origin=floor.source["origin"]
    elif origin is None:
        origin=[min(xy[0] for xy in bounds_source),min(xy[1] for xy in bounds_source)]
    factor=scale/1000
    def convert(xy):
        return [(xy[0]-origin[0])*factor,(xy[1]-origin[1])*factor]
    entities=[]
    for value in paths:
        data=dict(value,points=[convert(p) for p in value["points"]])
        if "faces" in data:
            faces=[Polygon([convert(p) for p in face]) for face in data.pop("faces")]
            data["footprint"]=mapping(unary_union([p for p in faces if p.is_valid and p.area>1e-12]))
        entities.append(data)
    for value in texts:
        entities.append(dict(value,position=convert(value["position"]),height=float(value["height"])*factor))
    candidates=[]
    fixed, columns = [], []
    for entity in entities:
        if "points" not in entity:
            continue
        points=entity["points"]
        polygon=Polygon(points) if entity["closed"] and len(points)>3 else None
        role=entity["role"]
        # 剪力墙、楼梯等保护对象的闭合填充不能作为整层排房边界。
        if polygon is not None and polygon.is_valid and polygon.area>=4 and role in ("boundary","wall"):
            candidates.append(dict(id=entity["id"],source_handle=entity["source_handle"],
                                   layer=entity["layer"],area_m2=polygon.area,
                                   explicit=role=="boundary",geometry=mapping(polygon)))
        obstacle=entity_obstacle(entity)
        if obstacle is None:
            continue
        if role in ("fixed","column") and "footprint" not in entity and (polygon is None or not polygon.is_valid):
            unclosed_structure+=1
        (columns if role=="column" else fixed).append(obstacle)
    candidates.sort(key=lambda v:(not v["explicit"],-v["area_m2"],v["id"]))
    if floor is None and infer_boundary:
        candidates=_infer_boundary(entities,candidates)
    auto_boundary=candidates[0] if floor is None and infer_boundary and len(candidates)==1 else None
    candidates=candidates[:12]
    findings=[]
    if unsupported:
        findings.append("存在未解析实体类型："+"、".join(f"{k}({v})" for k,v in unsupported.items()))
    if unclosed_structure:
        findings.append(f"{unclosed_structure} 个结构图层轮廓未闭合，请确认其保护范围")
    if floor is None and infer_boundary and auto_boundary is None:
        findings.append("图中有多个独立轮廓，请选择要排房的楼层。" if candidates else
                        "未识别到完整的楼层轮廓，请检查图纸单位和外墙图层。")
    if floor is None and auto_boundary is not None:
        boundary=shape(auto_boundary["geometry"])
        masks=[]
        for objects in (fixed,columns):
            mask=unary_union(objects).intersection(boundary)
            masks.append(unary_union(parts(mask)))
            if mask.geom_type not in ("Polygon","MultiPolygon") and not mask.is_empty:
                findings.append("与边界相交得到的零面积点线已显式排除，结构面积不变")
        floor=Floor(source.stem,boundary,*masks,Polygon(),Rules(),
                    source=dict(path=str(source.resolve()),sha256=source_hash,scale=scale,origin=list(origin)),
                    provenance=dict(extraction="DXF 边界图层" if auto_boundary["explicit"] else "DXF 闭合线网自动识别",
                                    unit_source=unit_source,
                                    unverified=["实际安全出口及疏散距离","适用消防规则","公共配套需求"]))
    layers=[]
    for name,count in sorted(Counter(v["layer"] for v in entities).items()):
        layers.append(dict(name=name,count=count,role=layer_role(name),visible=not auxiliary(name)))
    if floor:
        bounds=list(floor.boundary.bounds)
    else:
        converted=[convert(v) for v in bounds_source]
        bounds=[min(v[0] for v in converted),min(v[1] for v in converted),
                max(v[0] for v in converted),max(v[1] for v in converted)]
    if hashlib.sha256(source.read_bytes()).hexdigest()!=source_hash:
        raise RuntimeError("读取期间源 DXF 发生变化")
    return dict(bounds=bounds,frame=dict(origin=list(origin),millimeters_per_unit=scale,unit_source=unit_source,
                                        unit_confirmed=confirmed_unit,axis="x_right_y_up",unit="m"),
                layers=layers,entities=entities,boundary_candidates=candidates,
                findings=findings,auto_confirmed=floor is not None,
                recognized_floor=floor)


def display_floor(floor):
    value={name:mapping(getattr(floor,name)) for name in ("boundary","fixed","columns","public")}
    value["rules"]=floor.to_dict()["rules"]
    value["available_m2"]=floor.available.area
    value["exits"]=floor.exits
    value["exit_markers"]=floor.exit_markers
    value["public_areas"]=floor.provenance.get("public_areas",[])
    value["erased_source_count"]=len(floor.provenance.get("source_erasure",{}).get("handles",[]))
    value["case_digest"]=floor.digest
    value["demolition"]=(dict(approved_ids=floor.demolition["approved_ids"],
                              scopes=[dict(id=s["id"],mask=s["mask"]) for s in floor.demolition["scopes"]])
                         if floor.demolition else None)
    return value
