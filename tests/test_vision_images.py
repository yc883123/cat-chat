# -*- coding: utf-8 -*-
"""护栏：naiba/vision/images 图像原语行为规格（收官线 ① 第一件）。

保护对象：图像编码/尺寸/像素读取原语自 vision/runtime.py 迁出至 images.py 时的
行为等价性——统一 RGB 化、缩略上限、质量阶梯、base64 输出、路径解析与
「缺失文件/越界尺寸返回 None」契约，以及编码字节级确定性（同输入必须同输出）。
"""

import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from naiba.vision.images import (  # noqa: E402
    _encode_image_bytes,
    _image_size,
    _make_probe_jpeg_b64,
    _read_rgb,
    encode_image_file,
)


def _png_bytes(size=(64, 64), color=(200, 90, 90), mode="RGB") -> bytes:
    from PIL import Image

    image = Image.new(mode, size, color if mode == "RGB" else (*color, 128))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class VisionImagesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_probe_jpeg_is_valid_rgb_jpeg(self):
        from PIL import Image

        data = base64.b64decode(_make_probe_jpeg_b64())
        with Image.open(io.BytesIO(data)) as probe:
            self.assertEqual(probe.size, (32, 32))
            self.assertEqual(probe.mode, "RGB")
            self.assertEqual(probe.format, "JPEG")

    def test_encode_image_file_png_to_jpeg_part(self):
        target = self.root / "pic.png"
        target.write_bytes(_png_bytes())
        part = encode_image_file(str(target))
        self.assertIsNotNone(part)
        self.assertEqual(part["type"], "image")
        self.assertEqual(part["media_type"], "image/jpeg")
        self.assertEqual(part["name"], "pic.png")
        self.assertEqual(part["path"], str(target.resolve()))

    def test_encode_image_file_missing_returns_none(self):
        self.assertIsNone(encode_image_file(str(self.root / "不存在.png")))

    def test_encode_image_bytes_deterministic(self):
        raw = _png_bytes(mode="RGBA")
        first = _encode_image_bytes(raw, "image/png", "a.png")
        second = _encode_image_bytes(raw, "image/png", "a.png")
        self.assertEqual(first["data"], second["data"])
        self.assertEqual(first["media_type"], "image/jpeg")

    def test_encode_image_bytes_non_image_returns_none(self):
        self.assertIsNone(_encode_image_bytes(b"not an image", "image/png"))

    def test_image_size(self):
        target = self.root / "size.png"
        target.write_bytes(_png_bytes())
        self.assertEqual(_image_size(str(target)), (64, 64))
        self.assertIsNone(_image_size(str(self.root / "missing.png")))

    def test_read_rgb_flattens_alpha(self):
        target = self.root / "rgba.png"
        target.write_bytes(_png_bytes(mode="RGBA"))
        image = _read_rgb(str(target))
        self.assertEqual(image.mode, "RGB")
        self.assertEqual(image.size, (64, 64))

    def test_read_rgb_passthrough_rgb(self):
        target = self.root / "rgb.png"
        target.write_bytes(_png_bytes())
        image = _read_rgb(str(target))
        self.assertEqual(image.mode, "RGB")


class ImageAnnotationTests(unittest.TestCase):
    def setUp(self):
        from naiba.vision.runtime import VisionRouter

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.workspace = self.root / "work"
        self.workspace.mkdir()
        self.data_dir = self.root / "data"
        self.source = self.data_dir / "uploads" / "buttons.png"
        self.source.parent.mkdir(parents=True)
        self.original = _png_bytes((480, 280), (255, 255, 255))
        self.source.write_bytes(self.original)
        self.config = SimpleNamespace(data={}, resolve_data_dir=lambda: self.data_dir)
        app = SimpleNamespace(config=self.config, confirmed_read_roots=lambda cid: [])
        self.ops = VisionRouter(app).tool_handlers()["vision_image_ops"]
        self.ctx = {"workspace_dir": str(self.workspace), "conversation_id": "demo"}
        self.args = {"op": "annotate", "image": str(self.source), "marks": [
            {"box": [130, 70, 210, 110], "label": "Provider"},
            {"box": [230, 70, 320, 110], "label": "Model"},
        ]}

    def test_zoom_uses_source_pixels_and_publishes_one_new_png(self):
        from PIL import Image
        from naiba.storage.media_collect import MediaCollector
        from naiba.tools.registry import media_declaration_for

        ok, result = self.ops({**self.args, "region": "100,40,400,210"}, [], self.ctx)
        self.assertTrue(ok, result)
        receipt = json.loads(result)
        self.assertEqual(receipt["count"], 2)
        self.assertEqual(receipt["size"], [600, 340])
        out = Path(receipt["path"])
        self.assertEqual(out.parent, self.workspace)
        self.assertEqual(self.source.read_bytes(), self.original)
        with Image.open(out) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (600, 340))
            # 框中心保留原图；两条下边框的颜色分别延续到箭头和文字区。
            self.assertEqual(image.getpixel((140, 100)), (255, 255, 255))
            colors = [image.getpixel((x, 141)) for x in (140, 350)]
            self.assertNotEqual(*colors)
            for x, color in zip((140, 350), colors):
                self.assertNotEqual(color, (255, 255, 255))
                self.assertEqual(image.getpixel((x, 150)), color)
                self.assertIn(color, [c for _, c in image.crop((x-80, 178, x+80, 229)).getcolors(10000)])
        run = {"tool": "vision_image_ops", "success": True, "result": result}
        media = MediaCollector(self.config).collect(run, media_declaration_for(run["tool"]))["media"]
        self.assertEqual(len(media), 1)
        self.assertEqual(Path(media[0]["source"]).read_bytes(), out.read_bytes())

    def test_edge_and_adjacent_targets_do_not_produce_a_page_high_connector(self):
        args = {**self.args, "marks": [
            {"box": [230, 0, 324, 38], "label": "Choose a provider"},
            {"box": [338, 0, 480, 38], "label": "Model"},
        ]}
        ok, result = self.ops(args, [], self.ctx)
        self.assertTrue(ok, result)
        from PIL import Image
        with Image.open(json.loads(result)["path"]) as image:
            self.assertEqual(image.crop((0, 130, 480, 280)).getcolors(), [(480 * 150, (255, 255, 255))])

    def test_labels_and_arrows_leave_nearby_controls_intact(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        for background, ink in (("white", "#BDCBDA"), ("#182130", "#8899AA")):
            with self.subTest(background=background):
                panel = Image.new("RGB", (1120, 720), background)
                draw = ImageDraw.Draw(panel)
                for box in [(395, 348, 653, 402), (395, 423, 877, 476), (395, 498, 652, 550)]:
                    draw.rounded_rectangle(box, radius=9, outline=ink, width=2)
                draw.line([(619, 521), (626, 528), (633, 521)], fill=ink, width=3)
                draw.line((265, 271, 1036, 271), fill=ink)
                panel.save(self.source)
                result = annotate_image(str(self.source), [
                    {"box": [395, 348, 653, 402], "label": "API"},
                    {"box": [395, 423, 877, 476], "label": "Model"},
                ])
                self.assertEqual(result.size, panel.size)
                for area in ((390, 491, 660, 555), (265, 269, 1036, 274)):
                    self.assertEqual(result.crop(area).tobytes(), panel.crop(area).tobytes())
                # 右侧留白能容纳标签，箭头水平指回模型框。
                self.assertNotEqual(result.getpixel((895, 449)), panel.getpixel((895, 449)))

    def test_short_arrow_fits_above_a_crowded_button_row(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        # 本地模型页：常规距离的说明会压住上方页签或下方输入框。
        for bg, fg in (("#1b1b1f", "white"), ("white", "#303030")):
            with self.subTest(background=bg):
                panel = Image.new("RGB", (1253, 924), bg)
                draw = ImageDraw.Draw(panel)
                draw.rectangle((0, 300, 1252, 354), fill=fg)
                draw.rectangle((334, 526, 1106, 570), outline=fg, width=2)
                for x, text in ((475, "Reset"), (539, "Start"), (603, "Stop")):
                    draw.rounded_rectangle((x, 431, x + 54, 473), radius=8, outline=fg)
                    draw.text((x + 27, 452), text, fill=fg, anchor="mm")
                panel.save(self.source)
                box = [538, 430, 598, 478]
                result = annotate_image(str(self.source), [{"box": box, "label": "Start button"}])
                self.assertEqual(result.size, panel.size)
                upper_gap = (400, 355, 740, 425)
                self.assertNotEqual(result.crop(upper_gap).tobytes(), panel.crop(upper_gap).tobytes())
                for area in (box, (475, 430, 530, 474), (603, 430, 658, 474),
                             (0, 300, 1253, 355), (334, 526, 1107, 571)):
                    self.assertEqual(result.crop(area).tobytes(), panel.crop(area).tobytes())

    def test_touching_button_frames_preserve_every_target(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        panel = Image.new("RGB", (440, 216), "white")
        draw = ImageDraw.Draw(panel)
        # 分段按钮共边，外扩的框线不能进入另一个目标；也不能盖住中间仅一像素外的按钮。
        targets = [[100, 90, 164, 130], [164, 90, 246, 130], [247, 90, 324, 130]]
        for x1, y1, x2, y2 in targets:
            draw.rectangle((x1, y1, x2 - 1, y2 - 1), fill="#F3F5F8", outline="#44566C")
        panel.save(self.source)
        marks = [{"box": box, "label": text} for box, text in zip(targets, ("Reset", "Start", "Stop"))]
        result = annotate_image(str(self.source), marks)
        for box in targets:
            self.assertEqual(result.crop(box).tobytes(), panel.crop(box).tobytes())
            self.assertNotEqual(result.getpixel((box[0] + 8, box[1] - 1)), panel.getpixel((box[0] + 8, box[1] - 1)))

    def test_tooltip_can_shift_sideways_while_arrow_stays_on_button(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        panel = Image.new("RGB", (400, 180), "white")
        draw = ImageDraw.Draw(panel)
        # 下方和两侧均为控件，上方正中排字会压线，往右挪就能保留短引线。
        draw.rectangle((0, 102, 399, 179), fill="#D0D5DA")
        draw.line((162, 8, 162, 86), fill="#435275", width=2)
        draw.rectangle((0, 99, 172, 148), outline="black", width=2)
        draw.rectangle((228, 99, 399, 148), outline="black", width=2)
        panel.save(self.source)
        result = annotate_image(str(self.source), [{"box": [180, 104, 220, 144], "label": "Start button"}])
        self.assertEqual(result.size, panel.size)
        self.assertNotEqual(result.crop((172, 30, 345, 88)).tobytes(), panel.crop((172, 30, 345, 88)).tobytes())
        for area in [(0, 0, 174, 180), (225, 96, 400, 180), (180, 104, 220, 144)]:
            self.assertEqual(result.crop(area).tobytes(), panel.crop(area).tobytes())

    def test_mobile_toolbar_edge_does_not_force_a_distant_legend(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        panel = Image.new("RGB", (375, 812), "white")
        draw = ImageDraw.Draw(panel)
        draw.rectangle((17, 401, 357, 448), outline="#ACBACD", fill="#EEF1F6")
        for x in (130, 182, 234):
            draw.rectangle((x, 408, x + 43, 442), fill="white", outline="#79859B")
        draw.rectangle((17, 484, 307, 520), outline="gray")
        panel.save(self.source)
        result = annotate_image(str(self.source), [{"box": [181, 407, 229, 446], "label": "Start"}])
        self.assertEqual(result.size, panel.size)
        for area in [(17, 401, 358, 402), (130, 408, 174, 443), (182, 408, 226, 443), (234, 408, 278, 443)]:
            self.assertEqual(result.crop(area).tobytes(), panel.crop(area).tobytes())

    def test_edge_to_edge_crop_keeps_frame_outside_all_pixels(self):
        from PIL import Image
        from naiba.vision.annotation import annotate_image

        panel = Image.new("RGB", (140, 70), "#314357")
        panel.save(self.source)
        result = annotate_image(str(self.source), [{"box": [0, 0, 140, 70], "label": "Full"}])
        border = (result.width - panel.width) // 2
        self.assertGreater(border, 0)
        self.assertEqual(result.crop((border, border, 140 + border, 70 + border)).tobytes(), panel.tobytes())
        self.assertEqual(result.getpixel((70, 0)), result.getpixel((0, 35)))
        self.assertNotEqual(result.getpixel((70, 0)), (255, 255, 255))

    def test_sparse_control_strokes_are_not_blank_space(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        panel = Image.new("RGB", (260, 140), "white")
        draw = ImageDraw.Draw(panel)
        # 两侧和上方都不够放说明。下方 1px 的边框只占候选区很小一部分。
        draw.rounded_rectangle((40, 80, 220, 120), radius=8, outline="#aabbcc")
        panel.save(self.source)
        result = annotate_image(str(self.source), [{"box": [103, 12, 157, 52], "label": "Start"}])
        control = (40, 80, 221, 121)
        self.assertEqual(result.crop(control).tobytes(), panel.crop(control).tobytes())

    def test_no_clear_space_uses_outside_legend(self):
        from PIL import Image, ImageDraw
        from naiba.vision.annotation import annotate_image

        panel = Image.new("RGB", (320, 200), "white")
        draw = ImageDraw.Draw(panel)
        for y in range(0, 200, 2):
            draw.line((0, y, 319, y), fill="black")
        panel.save(self.source)
        targets = [[98, 75, 195, 117], [201, 75, 221, 95]]
        result = annotate_image(str(self.source), [{"box": box, "label": "Test"} for box in targets])
        self.assertGreater(result.height, panel.height)
        # 图外说明也不能把编号塞回按钮内，或挪到旁边的小控件上。
        for box in targets:
            self.assertEqual(result.crop(box).tobytes(), panel.crop(box).tobytes())
        self.assertEqual(result.crop((0, 124, 320, 200)).tobytes(), panel.crop((0, 124, 320, 200)).tobytes())

    def test_invalid_annotations_never_write_partial_files(self):
        for change in (
            {"marks": []}, {"marks": self.args["marks"] * 5},
            {"marks": [{"box": [2, 2, 2, 4], "label": "empty"}]},
            {"marks": [{"box": [0, 0, 10.5, 20], "label": "float"}]},
            {"marks": [{"box": [0, 0, 11, 12], "label": " "}]},
            {"region": "1,2,3"}, {"region": "0,0,1000,2000"},
            {"region": "100,40,220,200"}, {"paths": [str(self.source)]},
        ):
            with self.subTest(change=change):
                ok, error = self.ops({**self.args, **change}, [], self.ctx)
                self.assertFalse(ok)
                self.assertIn("annotate", error)
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_wrong_directory_uses_only_recorded_source_filename(self):
        from naiba.core.attachments import media_candidates_from_messages

        dated = self.source.parent / "2026-12-30" / self.source.name
        dated.parent.mkdir()
        dated.write_bytes(_png_bytes((640, 340)))
        # uploads 根目录下另有同名文件。看图产生的副本也会沿用原图的展示名。
        copy = self.source.with_name("copy_buttons.png")
        copy.write_bytes(self.original)
        messages = [
            {"role": "user", "metadata": {"attachments": [{"path": str(dated)}] * 2}},
            {"role": "assistant", "metadata": {"tool_runs": [
                {"media": [{"source": str(copy), "name": dated.name}]},
            ]}},
        ]
        self.ctx["annotation_candidates"] = lambda: media_candidates_from_messages(messages)
        ok, result = self.ops({**self.args, "image": "/mnt/data/buttons.png"}, [], self.ctx)
        self.assertTrue(ok, result)
        self.assertEqual(json.loads(result)["size"], [640, 340])

    def test_wrong_path_cannot_guess_or_choose_between_namesakes(self):
        other = self.workspace / self.source.name
        other.write_bytes(self.original)
        outside = self.root / self.source.name
        outside.write_bytes(self.original)
        for raw, paths, error in (
            ("/mnt/data/buttons.png", [], "找不到"),
            ("/mnt/data/buttons.png", [outside], "找不到"),
            ("/mnt/data/buttons.png", [self.source, other], "同名"),
            ("/mnt/data/button.png", [self.source], "找不到"),
            (str(outside), [self.source], "获准读取"),
        ):
            with self.subTest(raw=raw, paths=paths):
                self.ctx["annotation_candidates"] = lambda: [{"source": str(p), "kind": "image"} for p in paths]
                ok, result = self.ops({**self.args, "image": raw}, [], self.ctx)
                self.assertFalse(ok)
                self.assertIn(error, result)
        self.assertEqual(list(self.workspace.iterdir()), [other])

    def test_valid_path_does_not_load_attachment_list(self):
        self.ctx["annotation_candidates"] = lambda: self.fail("原路径有效时不应查历史附件")
        ok, result = self.ops(self.args, [], self.ctx)
        self.assertTrue(ok, result)

    def test_source_must_be_in_read_scope(self):
        outside = self.root / "outside.png"
        outside.write_bytes(self.original)
        ok, message = self.ops({**self.args, "image": str(outside)}, [], self.ctx)
        self.assertFalse(ok)
        self.assertIn("获准读取", message)
        self.assertEqual(list(self.workspace.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
