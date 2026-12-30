"""在原图像素坐标上标注目标。裁剪和放大后再排字，避免文字跟着截图变糊。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps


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
_DETAIL_LIMIT = 8  # RGB 单通道相对局部均值的偏差，容忍渐变和轻微压缩噪点


def _detail(image: Image.Image, rect: _Box) -> int:
    # 只检查候选小块；按最明显的局部笔画判断，避免细边框、小图标被大块底色稀释。
    patch = image.crop(rect).convert("RGB")
    diff = ImageChops.difference(patch, patch.filter(ImageFilter.BoxBlur(2)))
    return max(high for _, high in diff.getextrema())


def _free(image: Image.Image, rect: _Box, occupied: list[_Box]) -> bool:
    return _inside(rect, (0, 0, *image.size)) and not any(_overlap(rect, b) for b in occupied)


def _place_label(image: Image.Image, box: _Box, w: int, h: int, gap: int, pad: int,
                 occupied: list[_Box]) -> tuple[_Box, _Arrow] | None:
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    best, best_score = None, _DETAIL_LIMIT
    # 箭尖与框之间多留一条线宽，避开紧挨按钮的工具栏边框。
    tip = pad + pad // 2
    # 长控件的中间可能正对另一行的下拉框，也试试偏左、偏右的落点。
    for x in dict.fromkeys((cx, x2 - (x2 - x1) // 5, x1 + (x2 - x1) // 5)):
        positions = [
            (x - w // 2, y2 + gap, (x, y2 + tip, x, y2 + gap)),
            (x - w // 2, y1 - gap - h, (x, y1 - tip, x, y1 - gap)),
        ]
        if x == cx:
            positions.extend([
                (x2 + gap, cy - h // 2, (x2 + tip, cy, x2 + gap, cy)),
                (x1 - gap - w, cy - h // 2, (x1 - tip, cy, x1 - gap, cy)),
            ])
        for left, top, arrow in positions:
            tx, ty, ex, ey = arrow
            # Pillow 绘制包含右、下端点，裁剪和碰撞检测则是半开区间。
            shaft = ((tx - pad, min(ty, ey), tx + pad + 1, max(ty, ey) + 1) if tx == ex
                     else (min(tx, ex), ty - pad, max(tx, ex) + 1, ty + pad + 1))
            if not _free(image, shaft, occupied):
                continue
            shaft_detail = _detail(image, shaft)
            if shaft_detail >= best_score:
                continue
            # 箭头仍指向按钮，只横移说明，让开标题、图标或旁边的另一条标注。
            starts = (left, x - h // 2, x - w + h // 2) if tx == ex else (left,)
            for start in starts:
                if tx == ex:
                    start = max(pad, min(start, image.width - w - pad - 1))
                    if not start + pad <= tx <= start + w - pad:
                        continue
                rect = (start, top, start + w + 1, top + h + 1)
                padded = (start - pad, top - pad, rect[2] + pad, rect[3] + pad)
                if not _free(image, padded, occupied):
                    continue
                score = max(_detail(image, rect), shaft_detail)
                if score < best_score:
                    best, best_score = (rect, arrow, shaft), score
                if best_score == 0:
                    break
        if best_score == 0:
            break
    if best is None:
        return None
    rect, arrow, shaft = best
    occupied.extend((rect, shaft))
    return (rect[0], rect[1], rect[2] - 1, rect[3] - 1), arrow


def _place_number(image: Image.Image, box: _Box, radius: int, pad: int,
                  occupied: list[_Box]) -> tuple[int, int] | None:
    # 图外说明只配贴近框外的编号；四周都拥挤时保留框和图例，不在控件上强画。
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    offset = radius + pad
    for x, y in ((cx, y1 - offset), (cx, y2 + offset), (x2 + offset, cy), (x1 - offset, cy)):
        rect = (x - radius, y - radius, x + radius + 1, y + radius + 1)
        if _free(image, rect, occupied) and _detail(image, rect) < _DETAIL_LIMIT:
            occupied.append(rect)
            return x, y
    return None


def _draw_marks(image: Image.Image, boxes: list[_Box], labels: list[str]) -> Image.Image:
    shortest = min(y2 - y1 for _, y1, _, y2 in boxes)
    size = max(16, min(34, round(max(image.size) / 32), shortest // 2))
    font = _font(size, labels)
    line = max(2, size // 6)
    pad = line * 2
    # 贴边裁剪时，向外补足画框的几像素，不把线移进按钮里。
    left = max(0, line - min(b[0] for b in boxes))
    top = max(0, line - min(b[1] for b in boxes))
    right = max(0, max(b[2] for b in boxes) + line - image.width)
    bottom = max(0, max(b[3] for b in boxes) + line - image.height)
    if left or top or right or bottom:
        image = ImageOps.expand(image, (left, top, right, bottom), fill="white")
        boxes = [(x1 + left, y1 + top, x2 + left, y2 + top) for x1, y1, x2, y2 in boxes]
    widths = [round(font.getlength(text)) + 2 * size + pad for text in labels]
    width = max(image.width, max(widths) + 2 * pad)
    height = image.height
    frames = [(x1 - line, y1 - line, x2 + line, y2 + line) for x1, y1, x2, y2 in boxes]
    occupied = frames.copy()
    placements = []
    for box, w in zip(boxes, widths):
        placement = _place_label(image, box, w, size + 2 * pad, size * 2, pad, occupied)
        if placement is None:
            # 工具栏上下常只有一行留白；缩短引线，仍为箭头和框线留足距离。
            placement = _place_label(image, box, w, size + 2 * pad, 4 * pad, pad, occupied)
        if placement is None:
            # 没有合适的空位时用图外编号说明，不让引线横穿正文。
            placement = ((pad, height + pad, pad + w, height + size + 3 * pad), None)
            height += size + 4 * pad
        placements.append(placement)

    if "A" in image.getbands():
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        image = background
    canvas = Image.new("RGB", (width, height), "white")
    canvas.paste(image)
    draw = ImageDraw.Draw(canvas)
    for i, ((x1, y1, x2, y2), (rect, arrow), label) in enumerate(zip(frames, placements, labels)):
        color = _COLORS[i]
        draw.rounded_rectangle((x1, y1, x2 - 1, y2 - 1), radius=line, outline=color, width=line)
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
            radius = size // 2 + 1
            dot = _place_number(image, boxes[i], radius, pad, occupied)
            if dot is not None:
                draw.circle(dot, radius, fill=color)
                draw.text(dot, str(i + 1), font=font, fill="white", anchor="mm")
        draw.rounded_rectangle(rect, radius=pad, fill="white", outline=color, width=1)
        cy = (rect[1] + rect[3]) // 2
        badge = rect[0] + pad + size // 2
        draw.circle((badge, cy), size // 2 + 1, fill=color)
        draw.text((badge, cy), str(i + 1), font=font, fill="white", anchor="mm")
        draw.text((badge + size, cy), label, font=font, fill=color, anchor="lm")
    # 相邻按钮可能共边。只还原外框侵入其他目标的交叠区域，不依赖标注顺序。
    for i, frame in enumerate(frames):
        for j, box in enumerate(boxes):
            if i != j and _overlap(frame, box):
                overlap = (max(frame[0], box[0]), max(frame[1], box[1]),
                           min(frame[2], box[2]), min(frame[3], box[3]))
                canvas.paste(image.crop(overlap), overlap)
    return canvas
