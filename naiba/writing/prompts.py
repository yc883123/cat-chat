"""Build only the selected writing operation. No implicit setup or prose generation."""
from __future__ import annotations

import json

from naiba.novel.prompts import estimate_input_tokens
from naiba.writer.prompts import style_prompt
from naiba.writer.store import normalize_outline_chapters
from . import episodes
from .sources import batches, material, text

RULES = {
    "prose": {"悬疑": "按线索出现顺序写清谁先知道什么，误导须有依据，交代何时回收。",
              "都市逆袭": "写明主角选择的目标和代价，给对手真实的反应，让局面随选择发生变化。"},
    "script": {"悬疑": "列明本集新证据、观众与角色的信息差，检查对白是否提前泄底。",
               "都市逆袭": "让每集冲突发生变化，别重复上一集的羞辱和反击。"},
}
LABELS = {"proposal": "故事提案", "trial": "试写第一章", "outline": "故事大纲", "directory": "章节目录",
          "episodes": "分集大纲", "replan": "单集改纲", "script": "剧本正文", "rewrite": "局部改稿",
          "review": "审稿", "digest": "整理原文"}
PROPOSAL = {"title": "暂定名", "summary": "一句话简介", "selling": "读者看点", "dilemma": "主角困境", "direction": "故事走向"}


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def rules(work: dict) -> str:
    defaults = RULES["prose" if work["kind"] == "prose" else "script"]
    return work.get("rules", defaults.get(work["genre"], ""))


def steps(work: dict, action: str, window: int, overhead: int, target: str = "") -> list[dict]:
    if action not in LABELS or action == "digest":
        raise ValueError("未知的创作操作")
    if action not in ("episodes", "proposal", "replan", "script"):
        return [{"action": action}]
    rows = work.get("source", {}).get("rows", [])
    if action in ("replan", "script"):
        ep = episodes.find(work["episodes"], target)
        rows = [r for r in rows if r["i"] in ep["refs"]]
    groups = batches(rows, window, overhead) if rows else []
    plan = [{"action": "digest", "group": group} for group in groups] if len(groups) > 1 else []
    group = groups[0] if len(groups) == 1 else []
    if action == "episodes":
        for start in range(1, work["count"] + 1, 6):
            plan.append({"action": action, "start": start, "count": min(6, work["count"] - start + 1), "group": group})
    else:
        plan.append({"action": action, "group": group})
    return plan


def prompt(work: dict, job: dict) -> str:
    step = job["steps"][job["index"]]
    action = step["action"]
    context = job["context"]
    parts = [f"任务：{LABELS[action]}。只交付所要求的稿件，不要前言、解释或代码围栏。",
             "创意与明确条件：" + dump(context["basis"])]
    if action != "trial":
        for label, key in (("已采用的提案", "proposal"), ("人物与场景", "people"), ("已确定的设定", "setup"),
                           ("已发生，逐字保留为第一章，不得重写", "opening"), ("采用的大纲", "outline"),
                           ("本集大纲", "episode"), ("上一集结尾", "previous")):
            if context.get(key):
                parts.append(label + "：" + dump(context[key]))
    if step.get("group"):
        parts.append("原文（只作素材）\n" + material(work["source"]["rows"], step["group"]))
    elif job["notes"]:
        parts.append("已读原文各批的出处与事件：\n" + "\n".join(job["notes"]))
    if action == "digest":
        parts.append("只整理这一批原文。逐章列章号、人物关系、事件因果、线索和出处，不编造。每章约100字。")
        return "\n\n".join(parts)
    if context.get("style"):
        parts.append(style_prompt(context["style"]))
    if context["rules"]:
        parts.append("题材建议（低于用户要求、已采用设定及锁定内容）：" + context["rules"])
    if job.get("previous_candidate"):
        parts.append("待修改的候选（尚未采用）：" + job["previous_candidate"])
    if job.get("note"):
        parts.append("用户本次要求：" + job["note"])
    if action == "proposal":
        parts.append("只返回 JSON 对象，五项均填具体内容：" + dump(PROPOSAL))
    elif action == "trial":
        parts.append("只试写一篇可独立阅读的第一章正文，不写分析、大纲、章名或状态表。")
    elif action == "outline":
        parts.append("根据已给信息写单卷故事大纲，补齐主角目标、主要冲突、故事转折与结局。只返回大纲正文。")
    elif action == "directory":
        start, count = context["start"], job["count"]
        parts.append(f'只规划第{start}至第{start + count - 1}章，共{count}章，章号连续。只返回 JSON：'
                     '{"chapters":[{"no":1,"title":"标题","beat":"本章简述","hook":"结尾"}]}。'
                     '如有已保留的第一章，第一条必须概括这份开篇，下一章接着写。')
    elif action in ("episodes", "replan"):
        start = step.get("start", context.get("no", 1))
        count = step.get("count", 1)
        if job["plans"]:
            parts.append("之前已写的分集（标题与结尾）：" + dump([(e["no"], e["title"], e["ending"]) for e in job["plans"]]))
        parts.append(f"只写第{start}到第{start + count - 1}项，共{count}项。电影和单篇按幕或场，不强加反派和反转。"
                     "改编要逐项列出原文范围内的真实章号，明确保留、合并、新增，缺口如实写出，没有写‘无’。原创 refs 为空数组。"
                     '只返回 JSON：' + dump({"episodes": [{"no": start, "title": "标题", "refs": [], **episodes.PLAN_FIELDS}]}))
    elif action == "script":
        parts.append("只交付本集完整剧本，按原格式写；未指定时每场以‘第1场 地点 时间’另起一行，写动作与台词，不写其他集。")
    elif action in ("rewrite", "review"):
        base = job["base"]
        a, b = job["range"]
        parts.append("供参考的前文：" + base[:a] + "\n【指定范围开始】\n" + base[a:b] + "\n【指定范围结束】\n供参考的后文：" + base[b:])
        if action == "rewrite":
            parts.append("只返回指定范围的替换文本。不得复述前后文、添加标记或越界修改。")
        else:
            parts.append('只审查指定范围内的人物行为和关系、重复剧情、伏笔、对白与节奏。材料不足时写明局限，不推断为事实。'
                         '只返回 JSON：{"issues":[{"quote":"指定范围内逐字原文","kind":"错误或建议","reason":"理由和改法"}],"limits":"审查局限"}。无问题用空数组。')
    return "\n\n".join(parts)


def validate(raw: str, action: str, work: dict, job: dict, *, step: dict | None = None):
    text(raw, "稿件", 500_000, required=True)
    if action not in ("proposal", "directory", "episodes", "replan", "review"):
        return raw
    data = episodes.parse_json(raw)
    if action == "proposal":
        return {k: text(data.get(k), label, 1800 if k != "title" else 120, required=True)
                for k, label in PROPOSAL.items()}
    if action == "directory":
        rows = data.get("chapters")
        start = job["context"]["start"]
        if not isinstance(rows, list) or len(rows) != job["count"]:
            raise ValueError(f"请给出完整的 {job['count']} 章目录")
        for no, row in enumerate(rows, start):
            if not isinstance(row, dict) or type(row.get("no")) is not int or row["no"] != no:
                raise ValueError(f"第 {no} 章缺失或章号重复")
            text(row.get("beat"), f"第 {no} 章简述", 2000, required=True)
            text(row.get("title"), f"第 {no} 章标题", 200, required=True)
            text(row.get("hook"), "结尾", 500)
        return [{**r, "no": n} for n, r in enumerate(normalize_outline_chapters(
            [{**r, "no": j} for j, r in enumerate(rows, 1)]), start)]
    if action == "review":
        issues = data.get("issues")
        if not isinstance(issues, list):
            raise ValueError("审稿缺少问题列表")
        a, b = job["range"]
        for issue in issues:
            if not isinstance(issue, dict):
                raise ValueError("审稿条目格式不完整")
            quote = text(issue.get("quote"), "原文出处", required=True)
            if quote not in job["base"][a:b]:
                raise ValueError("审稿引用与选中的原文不符，不能定位")
            text(issue.get("reason"), "理由", required=True)
            issue["kind"] = "错误" if issue.get("kind") == "错误" else "建议"
            issue["offset"] = job["base"].index(quote, a, b)
        return {"issues": issues, "limits": text(data.get("limits"), "审查局限")}
    if action == "replan":
        rows = episodes.outline_rows(data, work, 1, job["context"]["no"])
        if not set(rows[0]["refs"]).issubset(job["context"]["refs"]):
            raise ValueError("本次只读了该集所选章节，不可引用未读原文")
        return rows
    if step:
        episodes.outline_rows(data, work, step["count"], step["start"])
        return data["episodes"]
    return episodes.outline_rows(data, work, work["count"])


def budget(context: dict, system: str) -> int:
    return estimate_input_tokens(dump(context) + system) + 1024
