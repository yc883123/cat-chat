// Shared by the chat composer and workbench. Each caller owns selection and persistence.
export const REASONING_LABELS = {
  auto: '自动', off: '关闭', low: '低', medium: '中', high: '高', xhigh: '极高', max: '最高',
};

export const REASONING_DESCRIPTIONS = {
  low: '轻量推理，优先响应速度',
  medium: '兼顾响应速度与思考深度',
  high: '复杂问题深度思考',
  xhigh: '投入更多思考处理复杂问题',
  max: '使用模型支持的最高思考强度',
};

export function renderReasoningStops(menu, options, selected) {
  const efforts = options.filter(key => Object.hasOwn(REASONING_DESCRIPTIONS, key));
  const wrap = menu.querySelector('.reasoning-range-wrap');
  const labels = menu.querySelector('.reasoning-range-labels');
  const dots = menu.querySelector('.reasoning-range-dots');
  if (!wrap || !labels || !dots) return [];
  wrap.hidden = !efforts.length;
  labels.replaceChildren(...efforts.map((effort, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.reasoningEffort = effort;
    button.setAttribute('role', 'radio');
    button.setAttribute('aria-checked', String(selected === effort));
    button.textContent = REASONING_LABELS[effort];
    button.setAttribute('aria-label', `思考强度：${REASONING_LABELS[effort]}`);
    button.dataset.reasoningIndex = String(index);
    return button;
  }));
  dots.replaceChildren(...efforts.map(() => {
    const dot = document.createElement('span');
    dot.className = 'reasoning-range-dot';
    return dot;
  }));
  const range = wrap.querySelector('input[type=range]');
  if (range) range.max = String(Math.max(0, efforts.length - 1));
  return efforts;
}
