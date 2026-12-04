// ============================================================
// 02c-handoff.js —— 协作派单 JSON 的识别与视图模型（零依赖纯函数）
// ============================================================
// 背景：群成员在普通对话里会把 assign/return/history/tool_proposal 作为**整条正文**，
// 或写成「一段说明 + 末尾 JSON」。原样展示会把 JSON 与 \n 一起糊成一坨（成员页截图）。
// 本模块只做两件事：
//   1. 从正文里认出这段 JSON（失败返回 null，调用方必须原样回退）；
//   2. 拆成卡片需要的结构化视图（标题 / 正文段 / 编号步骤 / 路径键值）。
// HTML、转义与按钮留在 03-media.js；这里是纯函数，可被 Node 直接测试。
// 识别口径与后端 naiba/crew/runtime_member.py::control 对齐，但显示层额外接受
// 「说明 + 末尾 JSON」与 ```json 围栏，并只认白名单动作。

const HANDOFF_VERBS = { assign: '派活', return: '退回修改', history: '查记录', tool_proposal: '工具提议' };
// Windows 盘符 / UNC / Unix 绝对路径：独占一行时抽进键值表，不留在正文里。
const PATH_LINE = /^(?:[a-z]:[\\/]|\\\\|\/(?!\/))/i;

function repairEscapes(raw) {
  // 模型偶尔把 JSON 字符串里的方括号写成 \[ \]（非法转义）；只在原样解析失败后尝试。
  // 合法 JSON 里 \[ 不可能出现，所以这条修复只会把无效输入变成可读输入。
  return String(raw).replace(/(?<!\\)\\[\[\]]/g, (match) => match.slice(1));
}

function actionObject(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return null;
  for (const candidate of [raw, repairEscapes(raw)]) {
    let parsed;
    try { parsed = JSON.parse(candidate); } catch (_) { continue; }
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        && typeof parsed.crew_action === 'string' && Object.hasOwn(HANDOFF_VERBS, parsed.crew_action)) {
      return parsed;
    }
  }
  return null;
}

/** 从一段正文里取出交接 JSON；返回 {action, prose, raw} 或 null。 */
export function parseHandoff(text) {
  const trimmed = String(text || '').trim();
  if (!trimmed) return null;
  const whole = actionObject(trimmed);
  if (whole) return { action: whole, prose: '', raw: trimmed };
  // ```json … ``` 收尾（模型常把 JSON 放进代码围栏）。
  const fenced = trimmed.match(/(?:^|\n)[ \t]*```[A-Za-z0-9_-]*[ \t]*\r?\n([\s\S]*?)\r?\n[ \t]*```[ \t]*$/);
  if (fenced) {
    const action = actionObject(fenced[1]);
    if (action) return { action, prose: trimmed.slice(0, fenced.index).trim(), raw: fenced[1].trim() };
  }
  // 裸 JSON 收尾：只认最后一个行首 `{` 开始、一直吃到结尾的完整对象。
  const start = trimmed.lastIndexOf('\n{');
  if (start >= 0) {
    const body = trimmed.slice(start + 1);
    const action = actionObject(body);
    if (action) return { action, prose: trimmed.slice(0, start).trim(), raw: body.trim() };
  }
  return null;
}

function pathLabel(raw) {
  const text = String(raw || '').replace(/[：:]\s*$/, '').replace(/[（(][^）)]*[）)]/g, '').trim();
  if (/产出|输出|写到|写入|保存|回给我/.test(text)) return '产出路径';
  if (/图片|输入|读取|底图|原图/.test(text)) return '输入图片';
  return text.slice(0, 20) || '路径';
}

function contentView(content) {
  const lines = String(content || '').replace(/\r\n?/g, '\n').split('\n');
  const paragraphs = [];
  const steps = [];
  const paths = [];
  let buffer = [];
  const flush = () => {
    const text = buffer.join('\n').trim();
    if (text) paragraphs.push(text);
    buffer = [];
  };
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) { flush(); continue; }
    if (PATH_LINE.test(line)) {
      const label = pathLabel(buffer.length ? buffer.pop() : '');
      flush();
      paths.push({ label, path: line });
      continue;
    }
    const step = line.match(/^(\d{1,2})\s*[.、)]\s*(.+)$/);
    if (step) { flush(); steps.push(step[2]); continue; }
    buffer.push(rawLine.replace(/\s+$/, ''));
  }
  flush();
  let title = '';
  if (paragraphs.length) {
    const first = paragraphs[0].split('\n');
    if (/^【[^】]+】$/.test(first[0])) {
      title = first[0];
      if (first.length > 1) paragraphs[0] = first.slice(1).join('\n');
      else paragraphs.shift();
    }
  }
  return { title, paragraphs, steps, paths };
}

/** 是否为内部历史查询动作：这类消息不展示在聊天流里（结果只回模型）。 */
export function isHistoryAction(text) {
  return parseHandoff(text)?.action?.crew_action === 'history';
}

/**
 * 交接卡的视图模型。memberName 由调用方从成员表解析（缺失时回落 member_id）。
 * 返回 null 表示这个动作不在白名单里，调用方应原样渲染。
 */
export function handoffView(action, { authorName = '', memberName = '' } = {}) {
  if (!action || !Object.hasOwn(HANDOFF_VERBS, action.crew_action)) return null;
  const verb = HANDOFF_VERBS[action.crew_action];
  const author = String(authorName || '').trim() || '成员';
  const target = String(memberName || action.member_id || '').trim();
  const raw = JSON.stringify(action, null, 2);
  if (action.crew_action === 'history') {
    const query = String(action.query || '').trim();
    const fields = [
      ['关键词', query || '（空）'],
      ['起始序号', String(action.after_seq ?? 0)],
      ['偏移', String(action.offset ?? 0)],
    ];
    return {
      action: action.crew_action, verb, from: author, to: '', title: '',
      paragraphs: [], steps: [], paths: [], fields, raw,
      note: query
        ? '查询协作记录；结果只回给模型，不显示在群里。'
        : '空关键词会读取全部历史；建议给关键词后再查。',
      copyText: query,
    };
  }
  if (action.crew_action === 'tool_proposal') {
    const args = action.arguments && typeof action.arguments === 'object' ? action.arguments : {};
    const fields = Object.entries(args).map(([key, value]) => [
      key, typeof value === 'string' ? value : JSON.stringify(value),
    ]);
    return {
      action: action.crew_action, verb, from: author, to: '',
      title: String(action.tool_name || '工具'), paragraphs: [], steps: [], paths: [],
      fields, raw, copyText: JSON.stringify(args, null, 2),
    };
  }
  const content = typeof action.content === 'string' ? action.content : '';
  return {
    action: action.crew_action, verb, from: author, to: target,
    ...contentView(content), fields: [], raw, copyText: content,
  };
}
