// ============================================================
// main.js —— 阶段 5.2 原生 ES modules 入口（index.html type=module 加载）
// 导入启动链：15-bind-events 模块求值末尾含 bindEvents/initialize 启动调用。
// 21-aux-chat 在 15-bind-events 里接线（组合根，见计划-辅助对话 §3.5）。
// ============================================================

import "./15-bind-events.js";
import { state } from "./01-core.js";
window.naibaStartup.ready(() => state.pendingFiles.length > 0);
