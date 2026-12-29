# -*- coding: utf-8 -*-
"""发布工作流 `release.yml` 的结构与版本串守门。

**为什么要有这条护栏（2026-09-23 的真事故）**：本次发版把更新说明**逐行文本替换**写进
`release.yml` 的 `body: |` 块标量，其中一行把 12 空格缩进写丢了（落到第 0 列）。
YAML 的块标量遇到缩进更小的行就**提前结束**，于是那行 `- 边界与安全…` 被当作文档级的序列项，
整份工作流变成**非法 YAML**——GitHub 不会为它创建任何运行，也就永远打不出 tag、发不出 Release。
表现是「`git push` 成功、远端 master 也更新了，但十分钟过去什么都没发生」，而**本地没有任何东西会报警**：
单测全绿、两份 JSON 都合法、`git diff` 看着也对——**因为这些检查都不解析那份 YAML**。

所以这里钉住三组判据（都不依赖额外三方库，pyyaml 在则由它做完整解析）：

1. **根级只能是映射键**：这些工作流的根是映射（name/on/permissions/env/concurrency/jobs），
   根级出现 `- `（序列项）必然非法。这是「缩进丢到第 0 列」的直接签名。
2. **`|` 块标量的边界必须落在合法缩进**：块内容一律比键行深；块的结束行（下一条非空行）
   缩进只能是 `键行缩进`（兄弟键）或 `键行缩进 - 2`（同级列表项），否则就是被误缩进截断了。
   块内非空行的缩进还必须 >= 首行内容缩进（YAML 的一致缩进规则）。
3. **版本串各处一致**：`env.RELEASE_VERSION` 是唯一源头，tag、两个包名、Release 标题、
   步骤名、README 标题、清单 version、更新说明头条都必须由它派生。

反方向同样钉住：把缩进改坏、把任一处版本串改岔，这里必须变红（变异核对见维护说明 §六）。
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
MANIFEST = ROOT / "naiba-chat-update.json"
RELEASE_NOTES = ROOT / "release_notes.json"
README = ROOT / "README.md"

# `key: |` / `key: |-` / `key: |+`（字面块标量）
_BLOCK_SCALAR = re.compile(r"^(\s*)([^\s#][^:]*):[ \t]*\|[-+]?[ \t]*$")
# 根级合法行：顶层映射键 / 注释 / 文档标记
_ROOT_KEY = re.compile(r"^[A-Za-z_][\w.\- ]*:(\s|$)")
_ROOT_MARKER = re.compile(r"^(#|---|\.\.\.|%)")
# 更新说明的切句符：中文标点 + 空白。用于「body 是否照抄上一版」的判据。
_CLAUSE_SPLIT = re.compile(r"[，。；：、（）()「」【】《》,;:()\[\]{}\s]+")
# 判「照抄」的最短子句长度：太短（如「本次重点」）会在两版之间天然重合，属噪声。
_COPY_MIN_CLAUSE = 12
# 判「照抄」所需的最少命中条数：**一两句共享措辞是正常的**——新版说明旧功能时本来就会用到
# 相同说法（如「被消息、快照、聊天背景引用的文件一律保留」在 2.9.0 与 2.9.1 都出现）。
# 而「整段漏换」的签名是**成片**重合：实测 2.9.0 那次漏换命中了 5 句。取 3 作阈值。
_COPY_MIN_HITS = 3


class ReleaseTestExecutionPolicyTests(unittest.TestCase):
    """测试步骤的执行策略：分片并行、每条用例只跑一次、失败即停、UTF-8 输出。"""

    def test_packaged_ui_gate_precedes_manifest_and_cannot_ignore_failure(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        packaged = workflow.index("      - name: Smoke test packaged executable")
        ui = workflow.index("      - name: Smoke test packaged UI")
        manifest = workflow.index("      - name: Create update manifest")
        publish = workflow.index("      - name: Publish ")
        self.assertLess(packaged, ui)
        self.assertLess(ui, manifest)
        self.assertLess(manifest, publish)
        step = workflow[ui:manifest].split("      - name:", 2)[1]
        self.assertIn("--exe dist/naiba-chat.exe", step)
        self.assertIn("verify/release_ui_smoke.py", step)
        self.assertIn("exit $LASTEXITCODE", step)
        self.assertNotIn("continue-on-error", step)
        self.assertNotIn("if: always()", step)
        self.assertIn("playwright@1.63.0", workflow)

    def test_ui_failure_artifact_excludes_runtime_configuration_and_database(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        upload = workflow.split("      - name: Upload packaged UI failure evidence", 1)[1].split("      - name:", 1)[0]
        self.assertIn("if: failure()", upload)
        self.assertIn("actions/upload-artifact@v4", upload)
        paths = [line.strip() for line in block_scalar_text(upload, "path").splitlines()]
        self.assertEqual(paths, ["verify/release-ui-artifacts/*.log", "verify/release-ui-artifacts/*.png"])

    def _test_step(self) -> str:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        return workflow.split("name: Run tests (shard", 1)[1].split("- name:", 1)[0]

    def test_each_test_runs_once_in_a_shard_with_explicit_deadline_and_utf8(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        step = self._test_step()
        self.assertIn("timeout-minutes: 20", workflow)
        self.assertIn('PYTHONUTF8: "1"', step)
        self.assertIn("PYTHONIOENCODING: utf-8", step)
        # 分片清单是唯一真源：不再用 discover（会让每片都跑全量），也不留注释掉的旧命令。
        self.assertNotIn("unittest discover", step)
        self.assertIn('.github/test-shards.json', step)
        self.assertIn("tests.$_", step)
        self.assertIn("Compare-Object", step)
        self.assertIn("exit $LASTEXITCODE", step)
        self.assertIn("refusing to publish without unit tests", step)
        self.assertNotIn("$attempts", step)
        self.assertNotIn("retrying once", step)
        self.assertIn("    needs: test", workflow, "构建/发布必须等测试分片全绿")

    def test_shard_thread_dumps_are_opt_in_and_do_not_abort_tests(self):
        self.assertIn('NAIBA_CI_THREAD_DUMP: "1"', self._test_step())
        for enabled in (False, True):
            with self.subTest(enabled=enabled), mock.patch.dict(
                "os.environ", {"NAIBA_CI_THREAD_DUMP": "1" if enabled else ""}
            ), mock.patch("faulthandler.dump_traceback_later") as dump:
                runpy.run_path(str(ROOT / "tests" / "__init__.py"))
                if enabled:
                    dump.assert_called_once_with(60, repeat=True, exit=False, file=sys.stderr)
                else:
                    dump.assert_not_called()

    def test_shard_list_covers_every_test_module_exactly_once(self):
        """清单漏一个模块，CI 就会静默跳过它；与 workflow 里的 Compare-Object 互为正反。

        只比对**已入库**的模块：CI 检出里只有入库文件，本地未 add 的 WIP 测试文件不该让这条
        红（同一工作树可能还有别的会话在写新用例）。
        """
        import json
        import subprocess

        shards = json.loads((WORKFLOW.parents[1] / "test-shards.json").read_text(encoding="utf-8"))
        flat = [stem for shard in shards for stem in shard]
        self.assertEqual(len(flat), len(set(flat)), "同一模块出现在多个分片里")
        try:
            listed = subprocess.run(["git", "ls-files", "tests/test_*.py"], cwd=ROOT,
                                    capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", check=True).stdout
        except (OSError, subprocess.CalledProcessError) as exc:
            self.skipTest(f"不是 git 仓库或 git 不可用：{exc}")
        modules = sorted(Path(line).stem for line in listed.splitlines() if line.strip())
        self.assertEqual(modules, sorted(flat))
        self.assertEqual(6, len(shards))


def release_display(version: str) -> str:
    """版本串决定显示后缀；正式版不加 Beta。"""
    return version.removesuffix("-beta") + (" Beta" if version.endswith("-beta") else "")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def scan_structure(text: str) -> list[str]:
    """返回结构性问题的中文说明列表；空列表 = 通过。"""
    # CI（Windows runner，autocrlf=true）checkout 出来是 CRLF：先归一化，
    # 否则块标量正则的 `[ \t]*$` 不认 `\r`，判据 2 在 CI 上整个静默失效（2026-09-23）。
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    problems: list[str] = []

    # 判据 1：根级不得出现序列项。
    for number, line in enumerate(lines, 1):
        if not line.strip() or _indent(line) != 0:
            continue
        if line.startswith("- ") or line.strip() == "-":
            problems.append(
                f"第 {number} 行在根级写了序列项（根是映射，非法；多半是块标量里的缩进丢了）："
                f"{line[:60]!r}"
            )
        elif not (_ROOT_KEY.match(line) or _ROOT_MARKER.match(line)):
            problems.append(f"第 {number} 行在根级既不是映射键也不是注释：{line[:60]!r}")

    # 判据 2：块标量的边界与内部缩进。
    for index, line in enumerate(lines):
        match = _BLOCK_SCALAR.match(line)
        if match is None:
            continue
        base = len(match.group(1))
        content_indent: int | None = None
        cursor = index + 1
        while cursor < len(lines):
            candidate = lines[cursor]
            if not candidate.strip():
                cursor += 1
                continue
            depth = _indent(candidate)
            if depth <= base:
                break
            if content_indent is None:
                content_indent = depth
            elif depth < content_indent:
                problems.append(
                    f"第 {index + 1} 行的 `|` 块里，第 {cursor + 1} 行缩进 {depth} "
                    f"浅于块首行的 {content_indent}（YAML 要求一致缩进）：{candidate[:60]!r}"
                )
            cursor += 1
        if cursor >= len(lines):
            continue  # 块一直延伸到文件末尾，没有结束行需要检查
        terminator = lines[cursor]
        depth = _indent(terminator)
        allowed = (base, base - 2)
        # 多作业工作流里，一个作业的最后一步常以 `run: |` 结尾，紧接的下一行是同级作业键
        # （缩进 2，形如 `release:`）。那不是"块内丢缩进"，只有丢缩进的内容行（句子）在
        # 缩进 2 上才算问题，映射键按 YAML 本就该在这里。
        job_key = depth == 2 and terminator.rstrip().endswith(":")
        if depth not in allowed and not job_key:
            problems.append(
                f"第 {index + 1} 行的 `|` 块被第 {cursor + 1} 行（缩进 {depth}）截断——"
                f"结束行只能是兄弟键（缩进 {base}）或同级列表项（缩进 {base - 2}）；"
                f"多半是块内某行缩进写丢了：{terminator[:60]!r}"
            )
    return problems


def workflow_facts() -> tuple[str, dict]:
    """返回 (原始文本, 解析后的判据来源)。不依赖 pyyaml，用正则取需要的字段。"""
    # 保留 CRLF 原始字节，同时兼容尚不支持 read_text(newline=...) 的解释器。
    text = WORKFLOW.read_bytes().decode("utf-8")
    env = {}
    for key in ("RELEASE_VERSION", "RELEASE_TAG", "PACKAGE_NAME", "LEGACY_PACKAGE_NAME"):
        # `\r?` 必须留：CI（Windows runner，autocrlf=true）checkout 出来是 CRLF，
        # MULTILINE 的 `$` 只认 `\n` 之前，不认 `\r` 之前——本地 LF 全绿、CI 红（2026-09-23）。
        found = re.search(rf"^\s*{key}:[ \t]*(\S+)[ \t]*\r?$", text, re.MULTILINE)
        env[key] = found.group(1) if found else ""
    return text, env


def block_scalar_text(text: str, key: str) -> str:
    """取出 `key: |` 字面块标量的正文（不含键行），供「正文是否漏改」类判据使用。

    不依赖 pyyaml：按缩进走，空行保留为空串（块内的空行属于正文）。取不到时返回空串。
    """
    lines = text.replace("\r\n", "\n").split("\n")
    for index, line in enumerate(lines):
        match = _BLOCK_SCALAR.match(line)
        if match is None or match.group(2).strip() != key:
            continue
        base = len(match.group(1))
        collected: list[str] = []
        cursor = index + 1
        while cursor < len(lines):
            candidate = lines[cursor]
            if not candidate.strip():
                collected.append("")
                cursor += 1
                continue
            if _indent(candidate) <= base:
                break
            collected.append(candidate)
            cursor += 1
        return "\n".join(collected)
    return ""


def long_clauses(text: str, min_length: int = _COPY_MIN_CLAUSE) -> list[str]:
    """把一段中文更新说明按标点切成子句，只保留够长的那些（用于照抄比对）。"""
    return [piece for piece in _CLAUSE_SPLIT.split(text) if len(piece) >= min_length]


class WorkflowStructureTests(unittest.TestCase):
    """工作流文件本身必须是合法 YAML——不合法则 GitHub 直接不运行（本次事故）。"""

    def test_release_yml_has_no_structural_problem(self) -> None:
        problems = scan_structure(WORKFLOW.read_bytes().decode("utf-8"))
        self.assertEqual([], problems, "release.yml 结构有问题：\n" + "\n".join(problems))

    def test_other_workflow_files_have_no_structural_problem(self) -> None:
        """同一条纪律适用于 `.github/workflows/` 下所有文件，不只 release.yml。"""
        for path in sorted(WORKFLOW.parent.glob("*.y*ml")):
            problems = scan_structure(path.read_bytes().decode("utf-8"))
            self.assertEqual([], problems, f"{path.name} 结构有问题：\n" + "\n".join(problems))

    def test_workflow_parses_with_pyyaml_when_available(self) -> None:
        """最强的一条：真解析。pyyaml 不在时由上面两条免依赖判据兜底。"""
        try:
            import yaml
        except ImportError:  # pragma: no cover - 环境相关
            self.skipTest("pyyaml 不可用，已由免依赖的结构判据覆盖")
        for path in sorted(WORKFLOW.parent.glob("*.y*ml")):
            with self.subTest(path=path.name):
                try:
                    yaml.safe_load(path.read_bytes().decode("utf-8"))
                except yaml.YAMLError as error:
                    self.fail(f"{path.name} 不是合法 YAML（GitHub 不会运行它）：{error}")


class ReleaseVersionConsistencyTests(unittest.TestCase):
    """`env.RELEASE_VERSION` 是版本串的唯一源头，其余各处必须由它派生。"""

    def setUp(self) -> None:
        self.text, self.env = workflow_facts()
        self.version = self.env["RELEASE_VERSION"]

    def test_version_is_well_formed(self) -> None:
        self.assertRegex(self.version, r"^\d+\.\d+\.\d+(-beta)?$", "版本号形状不对")

    def test_tag_and_package_names_derive_from_version(self) -> None:
        self.assertEqual(f"v{self.version}", self.env["RELEASE_TAG"])
        self.assertEqual(f"cat-chat-{self.version}-windows-x64", self.env["PACKAGE_NAME"])
        self.assertEqual(f"naiba-chat-{self.version}-windows-x64", self.env["LEGACY_PACKAGE_NAME"])
        # 发布步骤的 name / Release 标题必须同步（漏改会发出标题写着旧版本的 Release）。
        display = release_display(self.version)
        self.assertRegex(self.text, rf"(?m)^[ \t]*- name: Publish {re.escape(display)} release[ \t]*\r?$")
        self.assertRegex(self.text, rf"(?m)^[ \t]*name: Cat Chat {re.escape(display)}[ \t]*\r?$")
        # 「过时的上一版版本串」不该还留在文件里。
        self.assertNotIn("2.8.6", self.text, "release.yml 里仍残留上一版版本号")

    def test_manifest_agree_with_workflow(self) -> None:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(self.version, manifest["version"])
        # §零 协议常量：逐字不可改（已发布客户端逐字校验）。
        self.assertEqual("yc883123/naiba-chat", manifest["repository"])
        self.assertEqual("naiba-chat.exe", manifest["asset"])

    def test_readme_title_and_release_notes_head_agree(self) -> None:
        display = release_display(self.version)
        first_line = README.read_text(encoding="utf-8").split("\n", 1)[0].strip()
        self.assertEqual(f"# Cat Chat {display}", first_line)
        head = json.loads(RELEASE_NOTES.read_text(encoding="utf-8"))[0]
        self.assertTrue(
            re.match(rf"^Cat Chat {re.escape(display)}(?!\s+Beta\b)(?=[:：\s]|$)", head) is not None,
            f"更新说明头条没跟上版本：{head[:60]!r}",
        )

    def test_release_body_mentions_the_current_version(self) -> None:
        """`body` 是手写正文，最容易漏改；至少要带上本版标题。"""
        display = release_display(self.version)
        self.assertIn(f"Cat Chat {display} Windows build", self.text)

    def test_release_body_has_no_unsubstituted_placeholder(self) -> None:
        """`body` 里不得残留 `__XXX__` 形式的占位符（2026-10-01 的真事故）。

        历次发版的 `_bump_*.py` 把「全量单测 N 例」的例数替换进了两份清单的更新说明，
        **却漏了 `body`**：`_body_*.txt` 里的 `**__TESTCOUNT__**` 原样进了 `release.yml`，
        于是线上 Release 页面正文公开写着「全量单测 **__TESTCOUNT__** 通过」。
        本地无从察觉的原因和本条文件头部记录的那次事故一样——单测全绿、两份 JSON 合法、
        `git diff` 看着也对，**没有任何检查会去看那段手写正文的措辞**。
        """
        body = block_scalar_text(self.text, "body")
        self.assertTrue(body.strip(), "没取到 release.yml 的 body 正文（守门自身失效，先修它）")
        leftover = sorted(set(re.findall(r"__[A-Z][A-Z0-9_]*__", body)))
        self.assertEqual(
            [], leftover,
            "release.yml 的 body 里残留未替换的占位符（线上 Release 正文会原样显示它）："
            + ", ".join(leftover),
        )

    def test_release_body_is_not_stale_copy_of_previous_notes(self) -> None:
        """`body` 不得照抄上一版更新说明的长片段（2026-09-24 的真事故）。

        2.9.0-beta 发版时，`env` / tag / 两个包名 / Release 标题 / README / 两份清单**都**
        改成了 2.9.0，**唯独 `body: |` 那段手写正文忘了换**——线上 Release 页面因此标题写着
        「Cat Chat 2.9.0 Beta」，正文却整段在讲 2.8.8 的手机端回车，末尾还留着「1872 例通过」。
        当时的守门只要求「body 带上本版标题」（见上一条），标题一改就绿，正文照抄无人拦——
        这条就是补那个洞。

        判据：把**上一版**更新说明按标点切成 ≥12 字的子句；若其中**成片**（≥3 句）出现在
        body 里、却都不在本版说明里 ⇒ 认定整段漏换，判红并指名是哪几句。只命中一两句不算——
        新版说明旧功能时本来就会复用相同说法（2.9.1 描述 2.9.0 的清理策略时就是这样）。
        """
        notes = json.loads(MANIFEST.read_text(encoding="utf-8")).get("release_notes") or []
        self.assertGreaterEqual(len(notes), 2, "更新说明至少要两条，才能和上一版比对")
        current, previous = notes[0], notes[1]

        body = block_scalar_text(self.text, "body")
        self.assertTrue(body.strip(), "没取到 release.yml 的 body 正文（守门自身失效，先修它）")

        copied = [
            clause
            for clause in long_clauses(previous)
            if clause in body and clause not in current
        ]
        if len(copied) < _COPY_MIN_HITS:
            return
        self.fail(
            "release.yml 的 body 疑似还在照抄上一版更新说明（版本号改完却忘了换正文）——"
            "命中 %d 句：\n" % len(copied)
            + "\n".join(f"  · {clause}" for clause in copied[:6])
            + "\n本版更新说明里没有这些句子，请把 body 整段换成本版内容。"
        )


class ReleaseDisplayTests(unittest.TestCase):
    """用内存中的正式版/Beta 材料验证显示判据，不改真实发布文件。"""

    CASES = (("4.0.0", "4.0.0"), ("4.0.0-beta", "4.0.0 Beta"))

    @staticmethod
    def _workflow(version: str, display: str) -> str:
        return (
            "env:\n"
            f"  RELEASE_VERSION: {version}\n"
            f"  RELEASE_TAG: v{version}\n"
            f"  PACKAGE_NAME: cat-chat-{version}-windows-x64\n"
            f"  LEGACY_PACKAGE_NAME: naiba-chat-{version}-windows-x64\n"
            "steps:\n"
            f"  - name: Publish {display} release\n"
            "    with:\n"
            f"      name: Cat Chat {display}\n"
            "      body: |\n"
            f"        Cat Chat {display} Windows build\n"
        )

    def test_display_depends_on_beta_suffix(self) -> None:
        for version, expected in self.CASES:
            with self.subTest(version=version):
                self.assertEqual(expected, release_display(version))

    def test_workflow_guards_accept_matching_display_and_reject_wrong_channel(self) -> None:
        for version, expected in self.CASES:
            wrong = "4.0.0 Beta" if version == "4.0.0" else "4.0.0"
            for display in (expected, wrong):
                for name in (
                    "test_tag_and_package_names_derive_from_version",
                    "test_readme_title_and_release_notes_head_agree",
                    "test_release_body_mentions_the_current_version",
                ):
                    with self.subTest(version=version, display=display, guard=name):
                        text = self._workflow(version, display)
                        guard = ReleaseVersionConsistencyTests(name)
                        guard.version = version
                        guard.text = text
                        guard.env = {
                            "RELEASE_TAG": f"v{version}",
                            "PACKAGE_NAME": f"cat-chat-{version}-windows-x64",
                            "LEGACY_PACKAGE_NAME": f"naiba-chat-{version}-windows-x64",
                        }
                        with mock.patch.object(Path, "read_text", side_effect=[
                            f"# Cat Chat {display}\n",
                            json.dumps([f"Cat Chat {display}：更新"]),
                        ]):
                            if display == expected:
                                getattr(guard, name)()
                            else:
                                with self.assertRaises(AssertionError):
                                    getattr(guard, name)()

    def test_stable_guards_reject_beta_in_each_display_field(self) -> None:
        version = "4.0.0"
        text = self._workflow(version, version)
        for old, new, name in (
            ("Publish 4.0.0 release", "Publish 4.0.0 Beta release",
             "test_tag_and_package_names_derive_from_version"),
            ("name: Cat Chat 4.0.0\n", "name: Cat Chat 4.0.0 Beta\n",
             "test_tag_and_package_names_derive_from_version"),
            ("Cat Chat 4.0.0 Windows build", "Cat Chat 4.0.0 Beta Windows build",
             "test_release_body_mentions_the_current_version"),
        ):
            with self.subTest(field=old):
                guard = ReleaseVersionConsistencyTests(name)
                guard.version = version
                guard.text = text.replace(old, new)
                guard.env = {
                    "RELEASE_TAG": "v4.0.0",
                    "PACKAGE_NAME": "cat-chat-4.0.0-windows-x64",
                    "LEGACY_PACKAGE_NAME": "naiba-chat-4.0.0-windows-x64",
                }
                with self.assertRaises(AssertionError):
                    getattr(guard, name)()
        for title, head in (
            ("4.0.0 Beta", "4.0.0"),
            ("4.0.0", "4.0.0 Beta"),
            ("4.0.0", "4.0.01"),
        ):
            with self.subTest(title=title, head=head):
                guard = ReleaseVersionConsistencyTests()
                guard.version = version
                with mock.patch.object(Path, "read_text", side_effect=[
                    f"# Cat Chat {title}\n", json.dumps([f"Cat Chat {head}：更新"]),
                ]), self.assertRaises(AssertionError):
                    guard.test_readme_title_and_release_notes_head_agree()

    def test_release_check_uses_version_display(self) -> None:
        class Stdout(io.StringIO):
            def reconfigure(self, **_kwargs) -> None:
                pass

        for version, expected, material_display in (
            ("4.0.0", "4.0.0", "4.0.0"),
            ("4.0.0-beta", "4.0.0 Beta", "4.0.0 Beta"),
            ("4.0.0", "4.0.0", "4.0.0 Beta"),
            ("4.0.0-beta", "4.0.0 Beta", "4.0.0"),
        ):
            with self.subTest(version=version, display=material_display):
                notes = [f"Cat Chat {material_display}：更新"]
                files = {
                    RELEASE_NOTES: json.dumps(notes),
                    MANIFEST: json.dumps({"version": version, "release_notes": notes}),
                    README: (
                        f"# Cat Chat {material_display}\n## {material_display} 主要能力\n"
                        f"cat-chat-{version}-windows-x64.zip\n"
                        f"naiba-chat-{version}-windows-x64.zip\n"
                        f'NAIBA_BUILD_VERSION = "{version}"\n'
                    ),
                    WORKFLOW: self._workflow(version, material_display),
                }

                def read_text(path, *args, **kwargs):
                    return files[path]  # 不允许自检读取其他文件或用户数据

                output = Stdout()
                with mock.patch.object(Path, "read_text", read_text), \
                        mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                            ["git", "ls-files"], 0, stdout="", stderr="",
                        )), contextlib.redirect_stdout(output):
                    result = runpy.run_path(str(ROOT / "verify" / "_release_check.py"))
                self.assertEqual(expected, result["display"])
                printed = output.getvalue()
                matches = material_display == expected
                brand = "Cat Chat" if matches else "无"
                for marker in (
                    f"README 标题 `# <品牌> {expected}`：命中品牌 = {brand}",
                    f"README 含 '## {expected} 主要能力': {matches}",
                    f"工作流 Release 标题 `name: <品牌> {expected}`：命中品牌 = {brand}",
                    f"工作流含 'Publish {expected} release': {matches}",
                ):
                    self.assertIn(marker, printed)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
