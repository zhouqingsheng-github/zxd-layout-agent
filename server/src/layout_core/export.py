"""可审阅的 SVG 和可回读核验的 DXF；源图始终只读。"""

import hashlib
from html import escape
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment
from shapely.geometry import shape

from .model import parts
from .demolition import trim_copy, verify_trim
from .validation import metrics, validate
from .symbols import room_symbols
from .erasure import apply_erasure


def svg(floor, layout, path, title="独立排房算法结果"):
    m = metrics(floor, layout)
    x, y, xx, yy = floor.boundary.bounds
    scale = min(1460/(xx-x), 940/(yy-y))
    width, height = 1600, 1120
    def xy(a, b):
        return 70+(a-x)*scale, 105+(yy-b)*scale
    def path_data(geometry):
        commands = []
        for polygon in parts(geometry):
            for ring in (polygon.exterior, *polygon.interiors):
                points = [xy(a, b) for a, b in ring.coords]
                commands.append("M"+" L".join(f"{a:.3f},{b:.3f}" for a, b in points)+" Z")
        return " ".join(commands)
    output = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
              '<rect width="100%" height="100%" fill="white"/>',
              '<g font-family="PingFang SC,Microsoft YaHei,sans-serif" fill="#172c3c">',
              f'<text x="50" y="38" font-size="25" font-weight="600">{escape(floor.name)} · {escape(title)}</text>',
              f'<text x="50" y="70" font-size="17">{m["rooms"]} 间 / {m["beds"]} 床　客房净面积 {m["net_room_m2"]:.1f} ㎡　净空间利用率 {m["net_utilization"]:.1%}　剩余 {m["leftover_m2"]:.1f} ㎡</text>']
    def draw(g, fill, stroke="none", sw=.6):
        output.append(f'<path d="{path_data(g)}" fill="{fill}" fill-rule="evenodd" stroke="{stroke}" stroke-width="{sw}"/>')
    draw(floor.boundary, "#e7edf1", "#546777", 1)
    draw(layout.corridor, "#ffe0a0", "#cb9e46", .4)
    draw(floor.fixed, "#344552")
    draw(floor.columns, "#172c3c")
    draw(floor.public, "#d8caf0")
    for area in floor.provenance.get("public_areas",[]):
        geometry=shape(area["geometry"])
        color={"lobby":"#e7d6bf","reception":"#f7e6c4","toilet":"#dce5f2","forbidden":"#f7dada"}[area["kind"]]
        draw(geometry,color,"#d47575" if area["kind"]=="forbidden" else "#8695a4",.6)
        center=geometry.representative_point()
        sx,sy=xy(center.x,center.y)
        output.append(f'<text x="{sx:.2f}" y="{sy:.2f}" font-size="12" text-anchor="middle">{escape(area["name"])} {geometry.area:.1f}㎡</text>')
    for room in layout.rooms:
        draw(room.envelope, "#ffffff", "#788a92", .5)
        draw(room.net, {1: "#d1e9f6", 2: "#cfe9d6", 3: "#e5d6f1"}.get(room.count, "#eee"), "#5b8f7b", .35)
        draw(room.door, "#f8b96c")
        symbols, at = room_symbols(room, floor.rules.bed_access)
        for bed, symbol in zip(room.beds, symbols):
            if symbol.get("pod", {}).get("level") == 2:
                continue
            draw(bed, "#fcfdfe", "#526e82", .85)
            draw(symbol["cover"],"#edf2f6","#93a6b4",.55)
            draw(symbol["pillow"],"#fffdf8","#71899c",.65)
            for line in symbol["folds"]:
                coordinates=[xy(a,b) for a,b in line.coords]
                data="M"+" L".join(f"{a:.3f},{b:.3f}" for a,b in coordinates)
                output.append(f'<path d="{data}" fill="none" stroke="#8b9fae" stroke-width=".55"/>')
            if pod := symbol.get("pod"):
                for line in [pod["outline"], *pod["curtains"]]:
                    points = " ".join(f"{a:.3f},{b:.3f}" for a, b in (xy(*pt) for pt in line))
                    color = "#795739" if line is pod["outline"] else "#157b78"
                    output.append(f'<polyline points="{points}" stroke="{color}" stroke-width="1.3" fill="none"/>')
                if pod["ladder"]:
                    points = " ".join(f"{a:.3f},{b:.3f}" for a, b in (xy(*p) for p in pod["ladder"]))
                    output.append(f'<polyline points="{points}" stroke="#895936" stroke-width="1" fill="none"/>')
        for symbol in symbols:
            if desk := symbol.get("desk"):
                top = shape(desk["top"])
                draw(shape(desk["chair"]), "#689796", "#426569", .5)
                draw(top, "#f4ce9c", "#875430", .7)
                cx, cy = xy(top.centroid.x,top.centroid.y)
                label = ("床下" if desk["loft"] else "桌") + desk["number"]
                angle = 0 if desk["side"] in ("N", "S") else -90
                size = min(7, scale * (.16 if desk["loft"] else .2))
                output.append(f'<text transform="translate({cx} {cy}) rotate({angle})" text-anchor="middle" y="{size*.35}" font-size="{size}" fill="#6c421e">{label}</text>')
            if pod := symbol.get("pod"):
                if pod["loft"]:
                    continue
                cx, cy = xy(*pod["center"])
                size = min(8, scale * (.30 if pod["stacked"] else .38))
                label = pod["number"] + (("上" if pod["level"] == 2 else "下") if pod["stacked"] else "")
                output.append(f'<text x="{cx:.2f}" y="{cy+size*.35:.2f}" font-size="{size:.2f}" text-anchor="middle" fill="#13545c">{label}</text>')
        sx, sy = xy(at.x, at.y)
        output.append(f'<text x="{sx:.2f}" y="{sy:.2f}" font-size="8" text-anchor="middle">{escape(room.id)}</text>')
    for marker in floor.exit_markers:
        sx,sy=xy(*marker["point"])
        output.append(f'<circle cx="{sx:.3f}" cy="{sy:.3f}" r="6" fill="white" stroke="#16856a" stroke-width="2"/>')
        output.append(f'<text x="{sx+9:.3f}" y="{sy-7:.3f}" font-size="12" fill="#16856a">{escape(marker["id"])}</text>')
    if floor.demolition:
        for scope in floor.demolition["scopes"]:
            mask = shape(scope["mask"])
            draw(mask, "none", "#d32f3f", 2)
            label = mask.representative_point()
            sx, sy = xy(label.x, label.y)
            output.append(f'<text x="{sx:.2f}" y="{sy:.2f}" font-size="12" fill="#b51f32">{escape(scope["id"])}</text>')
        output.append('<text x="50" y="94" font-size="13" fill="#b51f32">红框：用户已确认的非承重隔墙开口范围；原始 DXF 未修改。</text>')
    exit_legend="　绿色圆圈：已录入出口位置" if floor.exit_markers else ""
    output.extend([f'<text x="50" y="1070" font-size="16">蓝 / 绿 / 紫：单 / 双 / 三人房　黄色：走廊　深灰：保护对象　浅灰：未利用空间{exit_legend}</text>',
                   '<text x="50" y="1100" font-size="15" fill="#8c4b24">几何研究方案；实际安全出口、完整疏散条件和公共配套尚未验证。</text>', '</g></svg>'])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(output), encoding="utf-8")


def dxf(floor, layout, path):
    check = validate(floor, layout)
    if not check["passed"]:
        raise ValueError("未通过独立几何校验的布局禁止导出："+"；".join(check["errors"][:5]))
    source, target = Path(floor.source["path"]), Path(path)
    if source.resolve() == target.resolve():
        raise ValueError("不能覆盖原始 DXF")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != floor.source["sha256"]:
        raise ValueError("源 DXF 已变化，必须重新提取几何并验证")
    doc = ezdxf.readfile(source)
    space = doc.modelspace()
    prefix = "独立排房_"
    if any(layer.dxf.name.startswith(prefix) for layer in doc.layers):
        raise ValueError("源图已含独立排房结果层，请选用原始输入")
    layers = {"房界": 3, "净房": 4, "走廊": 2, "房门": 30, "床位": 5, "房号": 7,
              "床舱隔板": 32, "床舱帘": 134, "床舱编号": 136, "上铺梯位": 30,
              "书桌": 32, "桌号": 34, "座椅": 136,
              "枕头": 8, "床品": 9, "大堂": 30, "前台": 30, "卫生间": 140, "禁区": 1, "公区名称": 7}
    if floor.exit_markers:
        layers.update({"出口标记":3,"出口编号":3})
    if floor.demolition:
        layers.update({"拆改范围": 1, "拆改编号": 1, "已拆墙线": 1})
    for name, color in layers.items():
        doc.layers.new(prefix+name, dxfattribs={"color": color})
    origin = floor.source["origin"]
    factor = 1000/floor.source["scale"]
    def xy(a, b):
        return a*factor+origin[0], b*factor+origin[1]
    def draw(g, layer, color=None, elevation=0):
        for polygon in parts(g):
            for ring in (polygon.exterior, *polygon.interiors):
                attributes={"layer":prefix+layer, "elevation":elevation}
                if color:
                    attributes["true_color"]=int(color.lstrip("#"),16)
                space.add_lwpolyline([xy(a, b) for a, b in list(ring.coords)[:-1]],
                                    close=True, dxfattribs=attributes)
    erasure=apply_erasure(floor,doc)
    trimming = trim_copy(floor, doc, prefix)
    if floor.demolition:
        for scope in floor.demolition["scopes"]:
            mask = shape(scope["mask"])
            draw(mask, "拆改范围")
            point = mask.representative_point()
            space.add_text(scope["id"], dxfattribs={"layer":prefix+"拆改编号", "height":.3*factor,
                                                    "insert":xy(point.x,point.y)})
    draw(layout.corridor, "走廊")
    for marker in floor.exit_markers:
        a,b=marker["point"]
        space.add_circle(xy(a,b),radius=.18*factor,dxfattribs={"layer":prefix+"出口标记"})
        space.add_text(marker["id"],dxfattribs={"layer":prefix+"出口编号","height":.24*factor,
                                              "insert":xy(a+.25,b+.25)})
    for area in floor.provenance.get("public_areas",[]):
        geometry=shape(area["geometry"])
        draw(geometry,{"lobby":"大堂","reception":"前台","toilet":"卫生间","forbidden":"禁区"}[area["kind"]])
        center=geometry.representative_point()
        space.add_text(f'{area["name"]} {geometry.area:.1f}㎡',dxfattribs={
            "layer":prefix+"公区名称","height":.28*factor,"insert":xy(center.x,center.y)})
    expected_beds,expected_pillows = [],[]
    pod_ids, elevations = [], []
    expected_desks, desk_ids, loft_count = [], [], 0
    for index, room in enumerate(layout.rooms, 1):
        draw(room.envelope, "房界")
        draw(room.net, "净房", {1:"#d1e9f6",2:"#cfe9d6",3:"#e5d6f1"}.get(room.count,"#eeeeee"))
        draw(room.door, "房门")
        symbols, point = room_symbols(room, floor.rules.bed_access)
        for bed, symbol in zip(room.beds, symbols):
            z = symbol.get("pod", {}).get("elevation", 0) * factor
            elevations.append(z)
            draw(bed, "床位", elevation=z)
            expected_beds.append([xy(a, b) for a, b in list(bed.exterior.coords)[:-1]])
            draw(symbol["pillow"],"枕头",elevation=z)
            draw(symbol["cover"],"床品",elevation=z)
            for line in symbol["folds"]:
                space.add_lwpolyline([xy(a,b) for a,b in line.coords],
                                    dxfattribs={"layer":prefix+"床品","elevation":z})
            expected_pillows.append([xy(a,b) for a,b in list(symbol["pillow"].exterior.coords)[:-1]])
            if desk := symbol.get("desk"):
                top, chair = shape(desk["top"]), shape(desk["chair"])
                h = desk["height"]*factor
                draw(top, "书桌", elevation=h)
                draw(chair, "座椅")
                label = desk["id"] + (" 床下桌" if desk["loft"] else " 桌")
                desk_ids.append(label)
                expected_desks.append((top, chair, h))
                loft_count += int(desk["loft"])
                space.add_text(label, dxfattribs={"layer":prefix+"桌号","height":.085*factor,
                    "rotation":0 if desk["side"] in ("N","S") else 90}).set_placement(
                    (*xy(top.centroid.x,top.centroid.y),h), align=TextEntityAlignment.MIDDLE_CENTER)
            if pod := symbol.get("pod"):
                label = pod["id"] + (" 架空" if pod["loft"] else (" 上铺" if z else " 下铺") if pod["stacked"] else "")
                pod_ids.append(label)
                space.add_lwpolyline([xy(*p) for p in pod["outline"]],dxfattribs={
                    "layer":prefix+"床舱隔板","lineweight":35,"elevation":z})
                for curtain in pod["curtains"]:
                    space.add_lwpolyline([xy(*p) for p in curtain],dxfattribs={"layer":prefix+"床舱帘","elevation":z})
                if z:
                    space.add_lwpolyline([xy(*p) for p in pod["ladder"]], dxfattribs={"layer":prefix+"上铺梯位"})
                x, y, xx, yy = bed.bounds
                offset = (.14 if z else -.14) if pod["stacked"] else 0
                label_xy = xy(bed.centroid.x+offset, bed.centroid.y) if yy-y>xx-x else xy(*pod["center"])
                if pod["loft"]:
                    label_xy = xy(symbol["pillow"].centroid.x,symbol["pillow"].centroid.y)
                space.add_text(label, dxfattribs={"layer":prefix+"床舱编号","height":.13*factor,
                               "rotation":90 if yy-y>xx-x else 0}).set_placement(
                    (*label_xy,z), align=TextEntityAlignment.MIDDLE_CENTER)
        room_id = room.id or f"R{index:03d}"
        space.add_text(f"{room_id} / {room.count}B", dxfattribs={"layer": prefix+"房号", "height": .18*factor}
                       ).set_placement(xy(point.x, point.y), align=TextEntityAlignment.MIDDLE_CENTER)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(target)
    reread = ezdxf.readfile(target)
    trim_result = verify_trim(reread, trimming, factor)
    panels = reread.modelspace().query(f'LWPOLYLINE[layer=="{prefix}床舱隔板"]')
    curtains = reread.modelspace().query(f'LWPOLYLINE[layer=="{prefix}床舱帘"]')
    pod_labels = reread.modelspace().query(f'TEXT[layer=="{prefix}床舱编号"]')
    if (len(panels) != len(pod_ids) or any(line.closed for line in panels)
            or len(curtains) != 2 * len(pod_ids) or [e.dxf.text for e in pod_labels] != pod_ids):
        raise RuntimeError("DXF 回读床舱隔板、入口帘或床号与布局不一致")
    actual = list(reread.modelspace().query(f'LWPOLYLINE[layer=="{prefix}床位"]'))
    if len(actual) != len(expected_beds):
        raise RuntimeError("DXF 回读床实体数量与布局不一致")
    ladders = reread.modelspace().query(f'LWPOLYLINE[layer=="{prefix}上铺梯位"]')
    labels = reread.modelspace().query(f'TEXT[layer=="{prefix}桌号"]')
    if [e.dxf.text for e in labels] != desk_ids or len(set(desk_ids)) != len(desk_ids):
        raise RuntimeError("DXF 回读桌号与床号不一致")
    for i,layer in enumerate(("书桌", "座椅")):
        entities = reread.modelspace().query(f'LWPOLYLINE[layer=="{prefix}{layer}"]')
        if len(entities) != len(expected_desks):
            raise RuntimeError(f"DXF 回读{layer}数量不一致")
        for entity, expected in zip(entities,expected_desks):
            vertices = [xy(a,b) for a,b in list(expected[i].exterior.coords)[:-1]]
            coords = list(entity.get_points("xy"))
            if (not entity.closed or len(coords) != len(vertices)
                    or abs(entity.dxf.elevation-(expected[2] if i==0 else 0))/factor > 1e-6
                    or any(abs(a-b)/factor > 1e-6 for p,q in zip(coords,vertices) for a,b in zip(p,q))):
                raise RuntimeError(f"DXF 回读{layer}位置或标高与布局不一致")
    if len(ladders) != sum(z > 0 for z in elevations) or any(
            abs(e.dxf.elevation-z)/factor > 1e-6 for e,z in zip(actual,elevations)):
        raise RuntimeError("DXF 回读床位层高或梯位数量不一致")
    error = 0
    for entity, expected in zip(actual, expected_beds):
        coords = list(entity.get_points("xy"))
        if not entity.closed or len(coords) != len(expected):
            raise RuntimeError("DXF 回读床实体未闭合或顶点数变化")
        error = max(error, *(abs(a-b)/factor for p, q in zip(coords, expected) for a, b in zip(p, q)))
    if error > 1e-6:
        raise RuntimeError("DXF 回读坐标误差超过一微米")
    pillows=list(reread.modelspace().query(f'LWPOLYLINE[layer=="{prefix}枕头"]'))
    if len(pillows)!=len(expected_beds):
        raise RuntimeError("DXF 回读枕头数量与真实床位不一致")
    pillow_error=0
    for entity,expected in zip(pillows,expected_pillows):
        coordinates=list(entity.get_points("xy"))
        if not entity.closed or len(coordinates)!=len(expected):
            raise RuntimeError("DXF 回读枕头符号轮廓变化")
        pillow_error=max(pillow_error,*(abs(a-b)/factor for p,q in zip(coordinates,expected)
                                      for a,b in zip(p,q)))
    if pillow_error>1e-6:
        raise RuntimeError("DXF 回读枕头坐标误差超限")
    exits=list(reread.modelspace().query(f'CIRCLE[layer=="{prefix}出口标记"]'))
    labels=list(reread.modelspace().query(f'TEXT[layer=="{prefix}出口编号"]'))
    if len(exits)!=len(floor.exit_markers) or [e.dxf.text for e in labels]!=[m["id"] for m in floor.exit_markers]:
        raise RuntimeError("DXF 回读出口标记数量或编号不一致")
    exit_error=0
    for entity,marker in zip(exits,floor.exit_markers):
        expected=xy(*marker["point"])
        exit_error=max(exit_error,abs(entity.dxf.center.x-expected[0])/factor,
                       abs(entity.dxf.center.y-expected[1])/factor,
                       abs(entity.dxf.radius-.18*factor)/factor)
    if exit_error>1e-6:
        raise RuntimeError("DXF 回读出口标记坐标误差超限")
    if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
        raise RuntimeError("导出期间原始 DXF 发生变化")
    report = dict(path=str(target.resolve()), beds=len(actual), bed_pods=len(pod_ids), upper_beds=len(ladders)-loft_count,
                  desk_count=len(desk_ids), loft_beds=loft_count, max_coordinate_error_m=error,
                  pillows=len(pillows),max_pillow_error_m=pillow_error,
                  exits=len(exits),max_exit_error_m=exit_error,
                  source_unchanged=True, output_sha256=hashlib.sha256(target.read_bytes()).hexdigest())
    if trim_result is not None:
        report["demolition"] = trim_result
    if erasure is not None:
        if any(reread.entitydb.get(handle) is not None for handle in erasure["source_handles"]):
            raise RuntimeError("DXF 回读仍存在已抹除的源对象")
        report["erasure"]=erasure
    return report
