# -*- coding: utf-8 -*-
"""黑鹤 MOSS 提示词 Skill 的离线守门。

原件按字节复核并锁定指纹；转换只读仓库，不依赖网络、模型或用户下载目录。
CLI 只操作 TemporaryDirectory 的副本，不重建或改写真实 public/studio。

同一份原件同时以两种形态存在，两边都必须可用且互不漂移：
- 随包 Skill：``skills/heihe-moss-{reverse,expand}/SKILL.md``（正文 = 原件全文）；
- 提词库预设：``vs-224-heihe-moss-expand`` / ``vi-122-heihe-moss-reverse``。
"""

import hashlib
import json
from collections import Counter
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba.skills.catalog import SkillCatalog  # noqa: E402
from naiba.studio.catalog import StudioCatalog  # noqa: E402
from verify import studio_catalog_build as build  # noqa: E402

KIT = ROOT / "presets" / "heihe-prompt-kit"
SKILLS = ROOT / "skills"
PUBLIC = ROOT / "public" / "studio"
COLLECTION = "黑鹤 · MOSS-Image 提示词 Skill"
# 2 份原件按 path:sha256 排序拼接后的独立指纹；与可变 manifest 分开锁定。
ASSET_DIGEST = "4530d40cdb75179c1405c915d69ded39fa162a32b1130508ade7fa86c98854e0"
FILE_COUNT = 2
TOTAL_BYTES = 20572
EXPECTED = {
    "vs-224-heihe-moss-expand": ("vs", "黑鹤 · MOSS 提示词扩写（五段式·中文直出）",
                                 "heihe-moss-expand", "originals/黑鹤001-通用-提示词-扩写.md"),
    "vi-122-heihe-moss-reverse": ("vi", "黑鹤 · MOSS 图像反推（可见事实为准·八段式）",
                                  "heihe-moss-reverse", "originals/黑鹤001-通用-提示词-反推.md"),
}
IDS = set(EXPECTED)


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _snapshot(directory):
    return {p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*") if p.is_file()}


def _family(source_dir=None):
    return build.heihe_family(source_dir) if source_dir is not None else build.heihe_family()


class HeiheOriginalTests(unittest.TestCase):
    def test_manifest_and_every_original_byte_is_locked(self):
        manifest = _json(KIT / "source.json")
        self.assertEqual(manifest["collection"], COLLECTION)
        self.assertIn("未附许可证", manifest["license"])
        rows = manifest["files"]
        self.assertEqual(len(rows), FILE_COUNT)
        self.assertEqual(len({row["path"] for row in rows}), FILE_COUNT)
        self.assertEqual(sum(int(row["bytes"]) for row in rows), TOTAL_BYTES)
        digest_rows = []
        for row in sorted(rows, key=lambda r: r["path"]):
            path = KIT / row["path"]
            self.assertTrue(path.is_file(), row["path"])
            data = path.read_bytes()
            self.assertEqual(len(data), row["bytes"], row["path"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), row["sha256"], row["path"])
            digest_rows.append(f'{row["path"]}:{row["sha256"]}')
        self.assertEqual(hashlib.sha256("\n".join(digest_rows).encode("utf-8")).hexdigest(), ASSET_DIGEST)
        actual = {p.relative_to(KIT).as_posix() for p in KIT.rglob("*") if p.is_file()} - {"source.json"}
        self.assertEqual(actual, {row["path"] for row in rows}, "目录里不能有清单外文件")
        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("presets/heihe-prompt-kit/** -text", attributes.splitlines(),
                      "原字节校验资源不能被 Windows core.autocrlf 改写")

    def test_no_absolute_paths_leak_into_sources(self):
        for path in KIT.rglob("*"):
            if not path.is_file() or path.name == "source.json":
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?i)[A-Z]:[\\/](?:Users|迅雷下载)[\\/]", path.name)

    def test_every_original_is_also_shipped_as_a_bundled_skill(self):
        # 同一份原文：Skill 只多一行 frontmatter，正文必须逐字相同（末尾空行归一）。
        for item_id, (_, _, skill, relative) in EXPECTED.items():
            with self.subTest(item_id=item_id):
                original = (KIT / relative).read_text(encoding="utf-8").strip()
                skill_file = SKILLS / skill / "SKILL.md"
                self.assertTrue(skill_file.is_file(), f"随包 Skill 缺失：{skill}")
                text = skill_file.read_text(encoding="utf-8")
                front = re.match(r"\A---\n(.*?)\n---\n\n", text, re.S)
                self.assertIsNotNone(front, skill)
                self.assertIn(f"name: {skill}\n", front[1])
                self.assertIn("description: ", front[1])
                self.assertEqual(text[front.end():].strip(), original, "Skill 正文必须与原件一致")

    def test_bundled_skills_are_discoverable_without_collisions(self):
        rows = SkillCatalog([SKILLS.resolve()], base_dir=SKILLS.resolve(), package_dir=SKILLS.resolve()).scan()
        by_ref = {row["ref"]: row for row in rows}
        for item_id, (_, _, skill, _) in EXPECTED.items():
            with self.subTest(item_id=item_id):
                self.assertIn(skill, by_ref, "新 Skill 必须能被目录扫描发现")
                row = by_ref[skill]
                self.assertEqual(row["source"], "builtin")
                self.assertTrue(row["description"].strip())
                self.assertNotEqual(row["description"], "未提供描述")
                self.assertEqual(Path(row["path"]).resolve(), (SKILLS / skill / "SKILL.md").resolve())
        refs = [row["ref"].casefold() for row in rows]
        names = [row["name"].casefold() for row in rows]
        self.assertEqual(len(refs), len(set(refs)), "Skill 引用别名不能重复")
        self.assertEqual(len(names), len(set(names)), "Skill 显示名不能重复")

    def test_presets_land_in_the_library_tabs(self):
        # 反推进「反推」、扩写进「文生图」：与现有 MOSS 条目的分页口径一致。
        self.assertEqual({row["module"] for row in _family()[0]}, {"vs", "vi"})


class HeiheStudioTests(unittest.TestCase):
    def setUp(self):
        self.items, self.bodies, self.rejects, self.stats, self.descriptive = _family()
        self.by_id = {row["id"]: row for row in self.items}

    def test_exact_family_metadata_and_reproducible_conversion(self):
        self.assertEqual(len(self.items), len(IDS))
        self.assertEqual(set(self.by_id), IDS)
        self.assertEqual(set(self.bodies), IDS)
        self.assertEqual(self.rejects, [])
        self.assertEqual((self.items, self.bodies, self.rejects, self.stats, self.descriptive), _family(KIT))
        self.assertEqual(build.cross_check(self.items, self.bodies), {})
        self.assertEqual(Counter(row["module"] for row in self.items), Counter({"vs": 1, "vi": 1}))
        for item_id, (module, title, _, relative) in EXPECTED.items():
            with self.subTest(item_id=item_id):
                row = self.by_id[item_id]
                self.assertEqual((row["module"], row["type"], row["origin"]), (module, "template", "builtin"))
                self.assertEqual(row["title"], title)
                self.assertIn(COLLECTION, row["source"])
                self.assertIn(relative, row["source"])
                self.assertIn("黑鹤", row["tags"])
                self.assertIn("MOSS", row["tags"])
                self.assertEqual(row["vars"], [])
                self.assertFalse(row["has_vars"])
                self.assertEqual(row["chars"], len(self.bodies[item_id]))
                self.assertEqual(row["source_sha1"], hashlib.sha1(self.bodies[item_id].encode("utf-8")).hexdigest())

    def test_bodies_keep_the_authors_rules_verbatim(self):
        expand = self.bodies["vs-224-heihe-moss-expand"]
        self.assertTrue(expand.startswith("# MOSS-Image 提示词扩写优化 Skill"))
        self.assertIn("五段式，顺序固定", expand)
        self.assertIn("所有文字清晰锐利、完整可见", expand, "清晰度句只属于文字段，必须保留原文")
        reverse = self.bodies["vi-122-heihe-moss-reverse"]
        self.assertTrue(reverse.startswith("# MOSS-Image 图像反推提示词 Skill"))
        self.assertIn("八段只是你内部组织信息的顺序", reverse)
        for item_id, body in self.bodies.items():
            with self.subTest(item_id=item_id):
                self.assertNotIn("\r", body)
                self.assertFalse(body.lstrip().startswith("---"), "frontmatter 必须剥掉")
                self.assertNotRegex(body, r"(?m)^(?:name|description):\s")
                hits, _handled = build.match_sensitive(body, item_id)
                self.assertEqual(hits, [], "敏感硬标记必须零命中")

    def test_committed_catalog_rows_and_bodies_match_family(self):
        catalog = StudioCatalog(PUBLIC)
        rows = [row for row in catalog.items() if row["id"] in IDS]
        self.assertEqual({row["id"] for row in rows}, IDS)
        for row in rows:
            with self.subTest(item_id=row["id"]):
                self.assertEqual({k: v for k, v in row.items() if k != "order"},
                                 {k: v for k, v in self.by_id[row["id"]].items() if k != "order"})
                self.assertEqual(catalog.get_body(row["id"]), self.bodies[row["id"]])
        report = _json(PUBLIC / "conversion_report.json")
        self.assertEqual(report["sources"][build.HEIHE_SOURCE]["output"], len(IDS))
        self.assertEqual(report["heihe_conversion"]["output"], len(IDS))


class HeiheAppendCliTests(unittest.TestCase):
    def _baseline(self, out):
        shutil.copytree(PUBLIC, out)
        index = _json(out / "catalog_index.json")
        index["items"] = [row for row in index["items"] if row["id"] not in IDS]
        index["count"] = len(index["items"])
        index["chars"] = sum(row["chars"] for row in index["items"])
        index["modules"] = dict(Counter(row["module"] for row in index["items"]))
        index["types"] = dict(Counter(row["type"] for row in index["items"]))
        index["sources"] = {k: v for k, v in index.get("sources", {}).items() if k != build.HEIHE_SOURCE}
        _write_json(out / "catalog_index.json", index)
        prompt = _json(out / "bodies_prompt.json")
        _write_json(out / "bodies_prompt.json", {k: v for k, v in prompt.items() if k not in IDS})
        report = _json(out / "conversion_report.json")
        report.get("sources", {}).pop(build.HEIHE_SOURCE, None)
        report.pop("heihe_conversion", None)
        report["descriptive_mentions"] = [row for row in report.get("descriptive_mentions", [])
                                          if row.get("id") not in IDS]
        _write_json(out / "conversion_report.json", report)
        return index

    def _run(self, out, *, source=None):
        command = [sys.executable, "-I", str(ROOT / "verify" / "studio_catalog_build.py"),
                   "--append-heihe", "--out-dir", str(out)]
        if source is not None:
            command += ["--heihe-dir", str(source)]
        return subprocess.run(command, cwd=out.parent, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)

    def test_append_is_byte_idempotent_and_keeps_old_rows_and_other_shards(self):
        with tempfile.TemporaryDirectory(prefix="heihe-cli-") as tmp:
            out = Path(tmp) / "studio"
            before_index = self._baseline(out)
            before = _snapshot(out)
            old_prompt = _json(out / "bodies_prompt.json")
            first = self._run(out)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            once = _snapshot(out)
            index = _json(out / "catalog_index.json")
            self.assertEqual(index["count"], before_index["count"] + len(IDS))
            self.assertEqual([row for row in index["items"] if row["id"] not in IDS], before_index["items"])
            self.assertEqual({row["id"] for row in index["items"] if row["id"] in IDS}, IDS)
            bodies = _json(out / "bodies_prompt.json")
            self.assertEqual({k: v for k, v in bodies.items() if k not in IDS}, old_prompt)
            for name, data in before.items():
                if name not in {"catalog_index.json", "bodies_prompt.json", "conversion_report.json"}:
                    self.assertEqual(once[name], data, f"不应改动其他旧分片：{name}")
            old_report = json.loads(before["conversion_report.json"])
            report = _json(out / "conversion_report.json")
            for key, value in old_report["sources"].items():
                self.assertEqual(report["sources"][key], value)
            catalog = StudioCatalog(out)
            for row in index["items"]:
                self.assertTrue(catalog.get_body(row["id"]))
            second = self._run(out, source=KIT)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(_snapshot(out), once, "重复增补必须逐字节幂等")

    def test_bad_source_fails_closed_before_writing_any_catalog_file(self):
        for damage in ("missing_original", "changed_bytes", "missing_manifest", "wrong_collection",
                       "extra_file", "wrong_hash", "missing_row", "traversal_path", "absolute_path"):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory(prefix="heihe-invalid-") as tmp:
                tmp = Path(tmp)
                out = tmp / "studio"
                self._baseline(out)
                source = tmp / "originals"
                shutil.copytree(KIT, source)
                manifest_path = source / "source.json"
                manifest = _json(manifest_path)
                if damage == "missing_original":
                    (source / manifest["files"][0]["path"]).unlink()
                elif damage == "changed_bytes":
                    path = source / manifest["files"][0]["path"]
                    path.write_bytes(path.read_bytes() + b"\n")
                elif damage == "missing_manifest":
                    manifest_path.unlink()
                elif damage == "extra_file":
                    (source / "stray.md").write_text("stray\n", encoding="utf-8")
                elif damage == "wrong_collection":
                    manifest["collection"] = "另一个合集"
                elif damage == "wrong_hash":
                    manifest["files"][0]["sha256"] = "0" * 64
                elif damage == "missing_row":
                    manifest["files"] = manifest["files"][:-1]
                else:
                    outside = tmp / "outside.md"
                    shutil.copyfile(source / manifest["files"][0]["path"], outside)
                    manifest["files"][0]["path"] = (str(outside.resolve())
                                                    if damage == "absolute_path" else "../outside.md")
                if manifest_path.exists():
                    _write_json(manifest_path, manifest)
                before = _snapshot(out)
                result = self._run(out, source=source)
                self.assertNotEqual(result.returncode, 0, "损坏或漂移原件不能被静默接收")
                self.assertTrue((result.stdout + result.stderr).strip(), "失败必须提供诊断")
                self.assertEqual(_snapshot(out), before, "校验失败不能部分改写目录")


if __name__ == "__main__":
    unittest.main()