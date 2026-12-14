"""离线 PNG 审阅图；只需 Pillow，不参与求解或指标计算。"""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def polygons(geometry):
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return geometry["coordinates"]
    return [p for g in geometry.get("geometries", []) for p in polygons(g)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path, default=Path("/System/Library/Fonts/STHeiti Medium.ttc"))
    parser.add_argument("--title", default="独立排房算法")
    parser.add_argument("--annotations", type=Path)
    args = parser.parse_args()
    floor, result = json.loads(args.input.read_text()), json.loads(args.result.read_text())
    digest = hashlib.sha256(json.dumps(floor,sort_keys=True).encode()).hexdigest()
    if result.get("case_digest") != digest:
        raise ValueError("标准输入与布局指纹不一致")
    layout = result["layout"]
    coordinates = [xy for p in polygons(floor["boundary"]) for ring in p for xy in ring]
    x, y = min(v[0] for v in coordinates), min(v[1] for v in coordinates)
    xx, yy = max(v[0] for v in coordinates), max(v[1] for v in coordinates)
    w, h = 2000, 1420
    scale = min((w-120)/(xx-x), (h-240)/(yy-y))
    canvas = Image.new("RGB", (w, h), "white")
    def xy(point):
        return round(60+(point[0]-x)*scale), round(140+(yy-point[1])*scale)
    def draw(geometry, color, stroke=None):
        mask = Image.new("L", canvas.size, 0)
        pen = ImageDraw.Draw(mask)
        for p in polygons(geometry):
            if not p or not p[0]:
                continue
            pen.polygon([xy(v) for v in p[0]], fill=255)
            for hole in p[1:]:
                pen.polygon([xy(v) for v in hole], fill=0)
        canvas.paste(color, mask=mask)
        if stroke:
            pen = ImageDraw.Draw(canvas)
            for p in polygons(geometry):
                for ring in p:
                    pen.line([xy(v) for v in ring], fill=stroke, width=1)
    draw(floor["boundary"], "#e7edf1", "#546777")
    draw(layout["corridor"], "#ffe0a0", "#cb9e46")
    draw(floor["fixed"], "#344552")
    draw(floor["columns"], "#172c3c")
    draw(floor["public"], "#d8caf0")
    for room in layout["rooms"]:
        draw(room["envelope"], "#ffffff", "#788a92")
        draw(room["net"], {1: "#d1e9f6", 2: "#cfe9d6", 3: "#e5d6f1"}[len(room["beds"])] , "#5b8f7b")
        draw(room["door"], "#f8b96c")
        for bed in room["beds"]:
            draw(bed, "#698ead", "#335878")
    pen = ImageDraw.Draw(canvas)
    title = ImageFont.truetype(str(args.font), 32)
    font = ImageFont.truetype(str(args.font), 23)
    annotations = None
    if args.annotations:
        annotations = json.loads(args.annotations.read_text())
        if annotations.get("case_digest") != result.get("case_digest"):
            raise ValueError("标注与布局指纹不一致")
    elif floor.get("provenance",{}).get("demolition"):
        annotations = floor["provenance"]["demolition"]
    if annotations:
        for item in annotations.get("candidates",annotations.get("scopes",[])):
            points = [v for polygon in polygons(item["mask"]) for v in polygon[0]]
            for polygon in polygons(item["mask"]):
                pen.line([xy(v) for v in polygon[0]], fill="#d32f3f", width=4)
            if points:
                px, py = xy((min(v[0] for v in points), max(v[1] for v in points)))
                px, py = px-12, py-30
                pen.rectangle((px-3, py-2, px+57, py+27), fill="white", outline="#d32f3f", width=2)
                pen.text((px, py), item["id"], font=font, fill="#b51f32")
        note = ("红框及编号：用户已确认的非承重隔墙开口范围；仅在副本裁切。"
                if annotations.get("status")=="confirmed"
                else "红框及编号：待核验开口范围；尚未确认非承重，未执行拆改。")
        pen.text((60, h-110), note, font=font, fill="#b51f32")
    beds = sum(len(r["beds"]) for r in layout["rooms"])
    pen.text((60, 30), f'{floor["name"]} · {args.title}', font=title, fill="#172c3c")
    pen.text((60, 82), f'{len(layout["rooms"])} 间 / {beds} 床', font=font, fill="#172c3c")
    pen.text((60, h-75), "蓝 / 绿 / 紫：单 / 双 / 三人房   黄色：走廊   深灰：保护对象   浅灰：未利用空间", font=font, fill="#172c3c")
    pen.text((60, h-38), "几何研究方案；安全出口、完整疏散条件和公共配套尚未验证。", font=font, fill="#8c4b24")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
