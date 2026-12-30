"""在原图像素坐标上标注目标。裁剪和放大后再排字，避免文字跟着截图变糊。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps


_COLORS = ("#1A54BE", "#7C37B9", "#006E58", "#B44116", "#AC235D", "#006685", "#6A5710", "#394A69")
_Box = tuple[int, int, int, int]


def _font(size: int, labels: list[str]) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if os.environ.get("WINDIR"):
        fonts = Path(os.environ["WINDIR"]) / "Fonts"
        for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc"):
            if (fonts / name).is_file():
                return ImageFont.truetype(str(fonts / name), size)
    if all(text.isascii() for text in labels):
        return ImageFont.load_default(size=size)
    raise ValueError("未找到中文字体，请安装微软雅黑、黑体或宋体")


def _inside(box: _Box, bounds: _Box) -> bool:
    x1, y1, x2, y2 = box
    return bounds[0] <= x1 < x2 <= bounds[2] and bounds[1] <= y1 < y2 <= bounds[3]


def _overlap(a: _Box, b: _Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def annotate_image(path: str, marks: Any, region: str | None = None) -> Image.Image:
    if not isinstance(marks, list) or not 1 <= len(marks) <= len(_COLORS):
        raise ValueError("marks 需要 1–8 处标注，每处包含 box 和 label")
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
    area = (0, 0, *image.size)
    if region:
        values = str(region).replace(",", " ").split()
        if len(values) != 4 or not all(v.isdecimal() for v in values):
            raise ValueError("region 需要原图像素坐标 x1,y1,x2,y2")
        bounds = tuple(map(int, values))
        if not _inside(bounds, area):
            raise ValueError(f"region 为空或超出原图 {image.width}×{image.height}")
        area = bounds
        image = image.crop(area)
    scale = 2 if region and max(image.size) <= 1200 else 1
    boxes, labels = [], []
    for index, mark in enumerate(marks, 1):
        box = mark.get("box") if isinstance(mark, dict) else None
        if not isinstance(box, list) or len(box) != 4 or any(type(n) is not int for n in box):
            raise ValueError(f"标注 {index} 的 box 应为原图像素 [左,上,右,下] 四个整数")
        if not _inside(tuple(box), area):
            raise ValueError(f"标注 {index} 的 box 为空或超出选区 {area}，请使用原图坐标")
        label = mark.get("label")
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 24:
            raise ValueError(f"标注 {index} 的 label 需为 1–24 字说明")
        labels.append(" ".join(label.split()))
        boxes.append(tuple((n - origin) * scale for n, origin in zip(box, area[:2] * 2)))

    if scale != 1:
        image = image.resize((image.width * scale, image.height * scale), Image.Resampling.LANCZOS)
    return _draw_marks(image, boxes, labels)


_Arrow = tuple[int, int, int, int]  # 箭头尖端、标签连接点


def _ink(image: Image.Image, rect: _Box) -> float:
    # 只看候选小块，统计明显偏离底色的像素占比。亮底、暗底都可用，忽略轻微压缩噪点。
    bins = image.crop(rect).convert("L").histogram()
    background = bins.index(max(bins))
    return 1 - sum(bins[max(0, background - 12):background + 13]) / sum(bins)


def _place_label(image: Image.Image, box: _Box, w: int, h: int, gap: int, pad: int,
                 occupied: list[_Box]) -> tuple[_Box, _Arrow] | None:
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    best, best_score = None, 0.12
    # 长控件的中间可能正对另一行的下拉框，也试试偏左、偏右的落点。
    for x in dict.fromkeys((cx, x2 - (x2 - x1) // 5, x1 + (x2 - x1) // 5)):
        left = max(pad, min(x - w // 2, image.width - w - pad))
        positions = [
            (left, y2 + gap, (x, y2 + pad, x, y2 + gap)),
            (left, y1 - gap - h, (x, y1 - pad, x, y1 - gap)),
        ]
        if x == cx:
            positions.extend([
                (x2 + gap, cy - h // 2, (x2 + pad, cy, x2 + gap, cy)),
                (x1 - gap - w, cy - h // 2, (x1 - pad, cy, x1 - gap, cy)),
            ])
        for left, top, arrow in positions:
            rect = (left, top, left + w, top + h)
            padded = (left - pad, top - pad, left + w + pad, top + h + pad)
            if not _inside(padded, (0, 0, *image.size)) or any(_overlap(padded, b) for b in occupied):
                continue
            tx, ty, ex, ey = arrow
            shaft = ((tx - pad, min(ty, ey), tx + pad, max(ty, ey)) if tx == ex
                     else (min(tx, ex), ty - pad, max(tx, ex), ty + pad))
            if not _inside(shaft, (0, 0, *image.size)) or any(_overlap(shaft, b) for b in occupied):
                continue
            score = max(_ink(image, rect), _ink(image, shaft))
            if score < best_score:
                best, best_score = (rect, arrow, shaft), score
        if best_score == 0:
            break
    if best is None:
        return None
    rect, arrow, shaft = best
    occupied.extend((rect, shaft))
    return rect, arrow


def _draw_marks(image: Image.Image, boxes: list[_Box], labels: list[str]) -> Image.Image:
    shortest = min(y2 - y1 for _, y1, _, y2 in boxes)
    size = max(16, min(34, round(max(image.size) / 32), shortest // 2))
    font = _font(size, labels)
    line = max(2, size // 6)
    pad = line * 2
    widths = [round(font.getlength(text)) + 2 * size + pad for text in labels]
    width = max(image.width, max(widths) + 2 * pad)
    height = image.height
    gap = size * 2
    occupied = list(boxes)
    placements = []
    for box, w in zip(boxes, widths):
        placement = _place_label(image, box, w, size + 2 * pad, gap, pad, occupied)
        if placement is None:
            # 没有合适的空位时用图外编号说明，不让引线横穿正文。
            placement = ((pad, height + pad, pad + w, height + size + 3 * pad), None)
            height += size + 4 * pad
        placements.append(placement)

    canvas = Image.new("RGB", (width, height), "white")
    canvas.paste(image, mask=image.getchannel("A") if "A" in image.getbands() else None)
    draw = ImageDraw.Draw(canvas)
    for i, (box, (rect, arrow), label) in enumerate(zip(boxes, placements, labels)):
        color = _COLORS[i]
        x1, y1, x2, y2 = box
        frame = (max(0, x1 - line), max(0, y1 - line), min(width - 1, x2 + line), min(height - 1, y2 + line))
        draw.rounded_rectangle(frame, radius=min(size, (y2 - y1) // 2), outline=color, width=line)
        if arrow:
            tx, ty, ex, ey = arrow
            if tx == ex:
                base = (tx, ty + (2 * pad if ey > ty else -2 * pad))
                wings = [(tx - pad, base[1]), (tx + pad, base[1])]
            else:
                base = (tx + (2 * pad if ex > tx else -2 * pad), ty)
                wings = [(base[0], ty - pad), (base[0], ty + pad)]
            draw.line([(ex, ey), base], fill="white", width=line + 2)
            draw.line([(ex, ey), base], fill=color, width=line)
            draw.polygon([(tx, ty), *wings], fill=color)
        else:
            dot = (min(x1 + size, width - size), min(y1 + size, height - size))
            draw.circle(dot, size // 2 + 1, fill=color)
            draw.text(dot, str(i + 1), font=font, fill="white", anchor="mm")
        draw.rounded_rectangle(rect, radius=pad, fill="white", outline=color, width=1)
        cy = (rect[1] + rect[3]) // 2
        badge = rect[0] + pad + size // 2
        draw.circle((badge, cy), size // 2 + 1, fill=color)
        draw.text((badge, cy), str(i + 1), font=font, fill="white", anchor="mm")
        draw.text((badge + size, cy), label, font=font, fill=color, anchor="lm")
    return canvas
