// ============================================================
// 09-settings.js —— 拆分自 public/app.js 第 3115-4672 行（阶段 5.1 按域拆分，跨文件引用零改动）
// ============================================================

import { $, $$, agentAvatarEmoji, agentAvatarSrc, api, applyChatBackground, CHAT_FONT_PICKS, chatBackgroundCrop, chatBackgroundCropScale, chatBackgroundCropScaleLimits, chatBackgroundImageAspect, escapeHtml, isFontInstalled, isModelSkin, localFileUrl, MODEL_SKINS, modelSkinImageUrl, notifyProvidersChanged, refreshChatBackgroundImageStatus, saveAppearance, state, toast } from "./01-core.js";
import { ensureResourceMonitor, applyConversationAgent, invalidateModelCatalogs, KVMEM_FAIL_STATES, KVMEM_POLL_INTERVAL_MS, KVMEM_POLL_LIMITS, kvmemLabel, loadModelCatalog, newConversationDefault, populateComposerModels, populateModels, renderAgents, syncComposerModelPicker, updateUnloadModelButton } from "./07-models-agents.js";
import { closeAgentPromptPresetPanel, currentAgentFixedSkillIds, renderAgentPromptPresetList } from "./08-conversations.js";
import { skillList } from "./13-skill-refs.js";
import { playDoneSound } from "./20-sound.js";
import { switchSettingsTab } from "./15-bind-events.js";

// 「指定字体」radio 的占位值：只活在 DOM 里，**永不落库**（见 appearanceFormValues）。
// 后端白名单不认它 ⇒ 若不翻译会直接保存失败（最典型的事故面）。
const CHAT_FONT_PICK_VALUE = '__pick__';
// 结构三档：除它们之外的所有字体键（含 custom）都走「指定字体」下拉表达。
const CHAT_FONT_BASE_FAMILIES = new Set(['system', 'serif', 'rounded']);

// Skill 快速引用弹窗的搜索口径（与管理页一致）：name + alias + ref + description + note。
export function skillMatchesQuery(skill, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return true;
  return `${skill.name || ''} ${skill.alias || ''} ${skill.ref || ''} ${skill.description || ''} ${skill.note || ''}`.toLowerCase().includes(q);
}

// 弹窗/管理页共用的「主显示名」：别名优先，原名列旁落（title 提示原名）。
export function skillDisplayName(skill) {
  return String(skill.alias || '').trim() || String(skill.name || '');
}

export function renderSkills(filter = '') {
  if (!state.bootstrap) return;
  const fixed = new Set(currentAgentFixedSkillIds());
  const quoted = new Set(state.quotedSkillIds || []);
  const expandedId = state.skillQuickExpandedId || '';
  const skills = state.bootstrap.skills.filter((skill) => skillMatchesQuery(skill, filter));
  $('#skillList').innerHTML = skills.map((skill) => {
    const main = skillDisplayName(skill);
    const hasAlias = main !== skill.name;
    // 「查看说明」展开态：完整说明原位替换该行的一行截断描述（列表不再跳位），
    // 点说明块任意处收起（见 #skillList 点击委托里的 data-skill-desc 分支）。
    const expanded = skill.id === expandedId;
    const desc = expanded
      ? `<p class="quick-desc quick-desc-full" data-skill-desc="${skill.id}" title="点击收起">${escapeHtml(skill.description || '未提供描述')}</p>`
      : `<p class="quick-desc">${escapeHtml(skill.description || '')}</p>`;
    return `
    <button type="button" class="skill-item skill-click${expanded ? ' desc-expanded' : ''}" data-skill-insert="${skill.id}" title="${escapeHtml(skill.name)}">
      <span>
        <b>${escapeHtml(main)}</b>${hasAlias ? `<em class="skill-alias-preview">本名 ${escapeHtml(skill.name)}</em>` : ''}${fixed.has(skill.id) ? '<em>预设</em>' : ''}${quoted.has(skill.id) ? '<em class="skill-quoted">已引用</em>' : ''}
        ${desc}
      </span>
      <span class="skill-item-side">
        <span class="skill-tag" title="点击插入到输入框">/${escapeHtml(skill.ref || skill.name)}</span>
        <span class="icon-button skills-quick-more" data-skill-more="${skill.id}" role="button" tabindex="-1" title="更多操作"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="5" r="1.4"></circle><circle cx="12" cy="12" r="1.4"></circle><circle cx="12" cy="19" r="1.4"></circle></svg></span>
      </span>
    </button>`;
  }).join('');
  updateSkillSummary();
}

export function populateAppearanceSettings() {
  // 启动时已同步服务端外观，打开面板只回显当前值。
  // 选项先建好再回显：select / 模型皮肤卡片里没有对应项时 value 会被清空。
  buildChatFontPickOptions();
  buildModelSkinCards();
  syncAppearanceControls();
  populateChatBackgroundSettings();
}

// 滑杆的「已填充部分」：纯 CSS 无法按控件当前值画轨道（轨道不知道 value），
// 于是由 JS 把百分比写进 --fill，交给 CSS 的 linear-gradient 着色。
// 纯视觉：不落库、不发请求，值本身仍由原有的预览/保存路径负责。
export function syncRangeFill(input) {
  if (!input || input.type !== 'range') return;
  const min = Number(input.min || 0);
  const max = Number(input.max || 100);
  const value = Number(input.value || 0);
  const ratio = max > min ? (value - min) / (max - min) : 0;
  input.style.setProperty('--fill', `${Math.round(Math.min(Math.max(ratio, 0), 1) * 100)}%`);
}

// 把 state.appearance 回显到外观面板的所有控件（主题 / 皮肤 / 会话字号 / 字体族）。
// 设置弹窗打开（populateAppearanceSettings）与保存/恢复默认之后都要调它，
// 否则"保存成功了但控件还显示旧值"。
// 模型皮肤卡片：依 MODEL_SKINS 现建，清单一律不进 HTML（与 CHAT_FONT_PICKS 同款约定）。
// 缩略图直接用 /skins 里的原图（浏览器自己缩放），不额外生成小图——省一条构建链路，
// 也避免小图与原图不同步。loading="lazy" 让面板打开时只加载可视区域内的几张。
export function buildModelSkinCards() {
  const grid = $('#appearanceModelSkinGrid');
  if (!grid) return;
  grid.textContent = '';
  Object.entries(MODEL_SKINS).forEach(([key, entry]) => {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'appearance-model-skin-card';
    card.dataset.skin = key;
    card.setAttribute('role', 'radio');
    card.setAttribute('aria-checked', 'false');
    const img = document.createElement('img');
    img.className = 'appearance-model-skin-thumb';
    img.loading = 'lazy';
    img.alt = '';
    img.src = modelSkinImageUrl(key);
    const name = document.createElement('span');
    name.className = 'appearance-model-skin-name';
    name.textContent = entry.label;
    // 紧凑网格里名称单行省略：完整名靠 title 给悬停/读屏。
    card.title = entry.label;
    card.append(img, name);
    grid.append(card);
  });
}

export function syncAppearanceControls() {
  const appearance = state.appearance || {};
  const theme = appearance.theme || 'system';
  const skin = appearance.skin || 'violet';
  const skinMode = appearance.skin_mode || 'auto';
  const expandStyle = appearance.composer_expand_style || 'frosted';
  const size = Number(appearance.chat_font_size) || 15;
  const family = appearance.chat_font_family || 'system';
  const custom = appearance.chat_font_family_custom || '';
  $$('input[name="appearanceTheme"]').forEach((input) => { input.checked = input.value === theme; });
  $$('input[name="appearanceSkinMode"]').forEach((input) => { input.checked = input.value === skinMode; });
  $$('input[name="appearanceComposerExpandStyle"]').forEach((input) => { input.checked = input.value === expandStyle; });
  // 皮肤选中态跨两处表达：配色皮肤用 radio，模型皮肤用卡片上的 is-active。
  // 两边都要按当前 skin 回显，且**同一次同步里互斥**——否则面板会出现两个选中项。
  $$('input[name="appearanceSkin"]').forEach((input) => { input.checked = input.value === skin; });
  $$('#appearanceModelSkinGrid .appearance-model-skin-card').forEach((card) => {
    const active = card.dataset.skin === skin;
    card.classList.toggle('is-active', active);
    card.setAttribute('aria-checked', active ? 'true' : 'false');
  });
  const skinModeHint = $('#appearanceSkinModeHint');
  if (skinModeHint) {
    skinModeHint.textContent = skinMode === 'auto'
      ? '跟随模型时，只有你主动换模型才换皮肤；识别不出家族的模型会保持当前皮肤。'
      : '手动选择时，换模型不会改变皮肤；下面点哪个就用哪个。';
  }
  // 结构三档各有自己的 radio；**任何预置字体键都落到「指定字体」那一项**（含 custom），
  // 由下面的 select 表达具体是谁——两层显隐分开：radio 管 select 行、select 管手动行。
  const usingPick = !CHAT_FONT_BASE_FAMILIES.has(family);
  const radioValue = usingPick ? CHAT_FONT_PICK_VALUE : family;
  $$('input[name="appearanceChatFont"]').forEach((input) => { input.checked = input.value === radioValue; });
  const slider = $('#chatFontSize');
  if (slider && slider.value !== String(size)) slider.value = String(size);
  syncRangeFill(slider);
  const output = $('#chatFontSizeValue');
  if (output) output.textContent = `${size}px`;
  const opacitySlider = $('#messageCardOpacity');
  if (opacitySlider) {
    const opacityVal = appearance.message_card_opacity ?? 50;
    if (opacitySlider.value !== String(opacityVal)) opacitySlider.value = String(opacityVal);
    syncRangeFill(opacitySlider);
    const opacityOutput = $('#messageCardOpacityValue');
    if (opacityOutput) opacityOutput.textContent = `${opacityVal}%`;
  }
  const customRow = $('#chatFontCustomRow');
  if (customRow) customRow.hidden = !usingPick;
  const pick = $('#chatFontPick');
  if (pick && usingPick && pick.value !== family) pick.value = family;
  const manualRow = $('#chatFontManualRow');
  if (manualRow) manualRow.hidden = !(usingPick && family === 'custom');
  // 只在内容真的不同时才写回：文本框边打边预览会调用本函数，
  // 无脑 value= 会把光标甩到行尾（改中间字符时最难受）。
  const customInput = $('#chatFontFamilyCustom');
  if (customInput && customInput.value !== custom) customInput.value = custom;
  // 完成提示音 / 托盘完成卡片开关与音量回显（旧 index.html 没有这些节点时跳过）。
  const doneSound = $('#doneSoundToggle');
  if (doneSound) doneSound.checked = appearance.done_sound !== false;
  const volume = $('#doneSoundVolume');
  if (volume) {
    const vol = Number(appearance.done_sound_volume);
    const volValue = Number.isFinite(vol) ? Math.min(100, Math.max(0, Math.round(vol))) : 60;
    if (volume.value !== String(volValue)) volume.value = String(volValue);
    syncRangeFill(volume);
    const output = $('#doneSoundVolumeValue');
    if (output) output.textContent = `${volValue}%`;
  }
  const trayToast = $('#trayDoneToastToggle');
  if (trayToast) trayToast.checked = appearance.tray_done_toast !== false;
  // 皮肤与聊天背景互斥：换皮肤时同步刷新那张卡上的说明（模型皮肤盖住背景 / 切回配色恢复）。
  // 面板还没建出背景控件时 updateChatBackgroundControls 自身会安全跳过。
  updateChatBackgroundControls();
}

// 「指定字体」下拉的选项：依 CHAT_FONT_PICKS 现建（字体清单不进 HTML），
// 用 canvas 探测给没装的字体加「（未安装）」后缀——**只标注、不禁选**：
// 设置存在服务端、跨设备共享，这台没装不代表手机没装。
export function buildChatFontPickOptions() {
  const pick = $('#chatFontPick');
  if (!pick) return;
  const previous = pick.value;
  pick.textContent = '';
  CHAT_FONT_PICKS.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.key;
    option.textContent = isFontInstalled(item.probe) ? item.label : `${item.label}（未安装）`;
    pick.appendChild(option);
  });
  if (previous) pick.value = previous;
}

// 面板控件的当前值 → 可直接交给 applyAppearance / saveAppearance 的对象。
// 控件在旧 index.html 里不存在时返回 undefined（= 这次没传，沿用当前值），
// 而不是默认值——否则打开一次设置就会把用户已存的偏好抹平。
export function appearanceFormValues() {
  const slider = $('#chatFontSize');
  const opacitySlider = $('#messageCardOpacity');
  const family = $('input[name="appearanceChatFont"]:checked');
  const customInput = $('#chatFontFamilyCustom');
  const pick = $('#chatFontPick');
  // __pick__ 只是前端占位值，**永远不许落库**（后端白名单会拒、表现为"保存失败"）：
  // 选中它时必须翻译成 select 里的真实键（预置键或 custom）。
  let fontFamily;
  if (family) {
    fontFamily = family.value === CHAT_FONT_PICK_VALUE
      ? (pick ? pick.value : undefined)
      : family.value;
  }
  return {
    theme: $('input[name="appearanceTheme"]:checked')?.value || 'system',
    // 皮肤选择有两处来源：模型皮肤卡片（data-skin 自定义属性）与配色皮肤 radio。
    // 优先读卡片上的选中态——它是模型皮肤的**唯一**表达方式（没有 radio 能装 18 个键）。
    skin: activePickerSkin() || 'violet',
    skin_mode: $('input[name="appearanceSkinMode"]:checked')?.value || undefined,
    composer_expand_style: $('input[name="appearanceComposerExpandStyle"]:checked')?.value || undefined,
    message_card_opacity: opacitySlider ? Number(opacitySlider.value) : undefined,
    chat_font_size: slider ? Number(slider.value) : undefined,
    chat_font_family: fontFamily || undefined,
    // 只有「手动填写」时才带上用户串：选了预置字体就不去动它，
    // 用户上次打过的串因此原样留在库里，切回来还在。
    chat_font_family_custom: fontFamily === 'custom' && customInput ? customInput.value : undefined,
  };
}

// 当前面板里「选中的那个皮肤键」：配色皮肤读 radio，模型皮肤读卡片的 is-active。
// 两者互斥：点任一侧时另一侧会被清掉，所以这里能安全地「先看卡片、再看 radio」。
function activePickerSkin() {
  const card = $('#appearanceModelSkinGrid .appearance-model-skin-card.is-active');
  if (card?.dataset.skin) return card.dataset.skin;
  return $('input[name="appearanceSkin"]:checked')?.value || '';
}

// ---- 聊天背景（外观页） ----
// 控件是可选增强：旧 index.html 没有这些节点时其它设置照常工作（与外观控件同款约定）。
export function populateChatBackgroundSettings() {
  const configured = state.bootstrap?.settings?.chat_background || {};
  const previous = state.chatBackground || {};
  // 取景字段必须一起带过去：漏传的表现是"面板一开，用户调好的取景被回填成默认"。
  // crop 用键存在与否判断（它的"未设置"是 null，?? 会把 null 吞掉）。
  applyChatBackground({
    image: configured.image ?? previous.image ?? '',
    opacity: configured.opacity ?? previous.opacity,
    crop: 'crop' in configured ? configured.crop : (previous.crop ?? null),
    position_x: configured.position_x ?? previous.position_x,
    position_y: configured.position_y ?? previous.position_y,
    zoom: configured.zoom ?? previous.zoom,
  });
  updateChatBackgroundControls();
  setChatBackgroundStatus('');
  // 打开设置页顺手重探一次当前背景图：文件被清理/补回后不必重启就能看到准确状态
  // （启动探针只跑一次；探针失败**不会**改设置，只刷新「文件暂不可用」提示）。
  void refreshChatBackgroundImageStatus();
}

// 面板回显的唯一写入点：滑杆值/百分比/缩略图显隐/清除与调整按钮可用性都随当前背景状态走。
export function updateChatBackgroundControls() {
  const background = state.chatBackground || { image: '', opacity: 0.35 };
  const slider = $('#chatBackgroundOpacity');
  // 用户正在拖滑杆时不要用回填值抢走手柄（input 事件会重绘周边文案）。
  if (slider && document.activeElement !== slider) slider.value = String(background.opacity);
  syncRangeFill(slider);
  const output = $('#chatBackgroundOpacityValue');
  if (output) output.textContent = `${Math.round(Number(background.opacity) * 100)}%`;
  const preview = $('#chatBackgroundPreview');
  if (preview) preview.hidden = !background.image;
  // 「文件暂不可用」提示：设置**原样保留**（探针失败只标记、不清空），但必须让用户看得见——
  // 背景一片空却没有任何说明就是静默失效；这里给出原因与出路（重新选择图片）。
  const imageMissing = Boolean(state.chatBackgroundImageMissing) && Boolean(background.image);
  const missingHint = $('#chatBackgroundMissingHint');
  if (missingHint) {
    missingHint.hidden = !imageMissing;
    missingHint.textContent = imageMissing
      ? '背景图文件暂不可用（设置已保留）：图片可能已被缓存清理或数据目录迁移移除，点「更换图片」重新选择即可。'
      : '';
  }
  const previewLabel = preview?.querySelector('.chat-background-preview-label');
  if (previewLabel) previewLabel.textContent = imageMissing ? '文件暂不可用' : '点击调整';
  // 「当前用的是模型皮肤」提示：模型皮肤与聊天背景互斥（两者都铺对话区整块背景），
  // 模型皮肤生效时背景图不渲染。设置与图片都保留着，切回配色皮肤立刻恢复——
  // 不说清楚的话，用户会以为背景图丢了或设置没保存。
  const skinHint = $('#chatBackgroundSkinHint');
  if (skinHint) {
    const modelSkinActive = isModelSkin(state.appearance?.skin);
    skinHint.hidden = !modelSkinActive;
    skinHint.textContent = modelSkinActive
      ? '当前使用的是模型皮肤，它会盖住聊天背景，所以背景图暂时不显示（设置和图片都还在）。在这里选一张背景图或点一个内置背景，会自动切回你用过的配色皮肤并显示背景（同时改成手动选择，之后换模型也不会再盖回来）；也可以在上面「界面皮肤」里手选一个配色皮肤。'
      : '';
  }
  const clear = $('#clearChatBackground');
  if (clear) clear.disabled = !background.image;
  const pick = $('#pickChatBackground');
  if (pick) pick.textContent = background.image ? '更换图片' : '选择图片';
  const edit = $('#editChatBackground');
  if (edit) {
    // 没图时"调整取景"没有对象；编辑器里的失效提示另有一条（这里是入口的先决条件）。
    edit.disabled = !background.image;
    edit.title = background.image ? '在白板上拖动 / 缩放，决定露出图片的哪一块' : '请先选择一张背景图';
  }
  syncChatBackgroundPresetState();
}

// ---- 内置背景图（设置卡那一排缩略图） ----
// 清单来自 /api/backgrounds（首次访问时后端幂等生成到 data/backgrounds/），点一下即应用。
export async function loadChatBackgroundPresets() {
  if (state.chatBackgroundPresets?.length) {
    renderChatBackgroundPresets(state.chatBackgroundPresets);
    return state.chatBackgroundPresets;
  }
  try {
    const result = await api('/api/backgrounds');
    state.chatBackgroundPresets = Array.isArray(result?.presets) ? result.presets : [];
  } catch (error) {
    // 拿不到内置图只是少一个便利入口，不打扰用户；控制台留一条供排查（warn 不是 error，
    // 零报错的冒烟断言不受影响）。
    state.chatBackgroundPresets = [];
    console.warn('内置背景图清单读取失败：', error.message);
  }
  renderChatBackgroundPresets(state.chatBackgroundPresets);
  return state.chatBackgroundPresets;
}

export function renderChatBackgroundPresets(presets = []) {
  const box = $('#chatBackgroundPresets');
  const row = $('#chatBackgroundPresetsRow');
  if (!box || !row) return;
  const list = Array.isArray(presets) ? presets.filter((item) => item?.path) : [];
  if (!list.length) {
    box.hidden = true;
    row.replaceChildren();
    return;
  }
  const current = String(state.chatBackground?.image || '');
  row.innerHTML = list.map((preset) => {
    const path = String(preset.path);
    const active = Boolean(current) && path === current;
    const thumb = String(preset.thumb_path || path);
    const name = escapeHtml(preset.name || '内置背景');
    return `<button type="button" class="chat-background-preset${active ? ' is-active' : ''}" role="radio" aria-checked="${active ? 'true' : 'false'}" data-chat-bg-preset="${escapeHtml(path)}" title="${escapeHtml(preset.description || preset.name || '')}"><img src="${escapeHtml(localFileUrl(thumb))}" alt="" loading="lazy"><span>${name}</span></button>`;
  }).join('');
  box.hidden = false;
}

// 只切换"当前用的是哪一张"的高亮：整排重绘会丢焦点、也会在拖滑杆时反复重建 DOM。
export function syncChatBackgroundPresetState() {
  const current = String(state.chatBackground?.image || '');
  $$('#chatBackgroundPresetsRow .chat-background-preset').forEach((button) => {
    const active = Boolean(current) && button.dataset.chatBgPreset === current;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-checked', active ? 'true' : 'false');
  });
}

// 缩略图文件缺失（生成失败/被删）时别留破图：把 img 摘掉，按钮降级成纯文字。
document.addEventListener('error', (event) => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !img.closest('.chat-background-preset')) return;
  img.remove();
}, true);

// ---- 背景图编辑器（弹层） ----
// 弹层是可选增强：旧 index.html 没有这些节点时整块跳过。

// 概览视图：整张图按 contain 铺满可用区，取景框按 crop 画在图上。
// 为什么全部用 px：比例与位置必须是准的，不能靠 aspect-ratio + max-*（Chromium 为了满足
// 上限会破坏比例 → 取景就不准了，上一轮实测踩过）。
// 取景框永远在图片内（clampChatBackgroundCrop 保证），所以"整图 ∪ 框"就是图片本身——
// 旧版那套并集求解整个不需要了，也不会再出现"框跑到图外把概览撑成奇怪比例"。
export function renderChatBackgroundCropView() {
  const stage = $('#chatBgStage');
  const overview = $('#chatBgOverview');
  const imageEl = $('#chatBgOverviewImage');
  const frameEl = $('#chatBgCropFrame');
  if (!stage || !overview || !imageEl || !frameEl) return;
  const aspect = chatBackgroundImageAspect();
  if (!(aspect > 0)) return;   // 图片比例还没探到：保持现状（失效提示另有出口）
  const crop = chatBackgroundCrop(state.chatBackground || {});
  const style = window.getComputedStyle(stage);
  const availableWidth = Math.max(
    40, stage.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
  );
  const availableHeight = Math.max(
    40, stage.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom),
  );
  const imageWidth = Math.min(availableWidth, availableHeight * aspect);
  const imageHeight = imageWidth / aspect;
  const px = (value) => `${value.toFixed(2)}px`;
  overview.style.width = px(imageWidth);
  overview.style.height = px(imageHeight);
  imageEl.style.left = '0px';
  imageEl.style.top = '0px';
  imageEl.style.width = px(imageWidth);
  imageEl.style.height = px(imageHeight);
  frameEl.style.left = px(crop.x * imageWidth);
  frameEl.style.top = px(crop.y * imageHeight);
  frameEl.style.width = px(crop.w * imageWidth);
  frameEl.style.height = px(crop.h * imageHeight);
}

// 打开编辑器时调用：概览尺寸 + 缩放滑杆的动态上下限 + 回填当前取景。
export function populateChatBackgroundEditor() {
  if (!$('#chatBackgroundBoard')) return;
  const limits = chatBackgroundCropScaleLimits();
  const slider = $('#chatBgZoom');
  if (slider) {
    slider.min = String(limits.min);
    slider.max = String(limits.max);
    slider.step = '0.01';
  }
  renderChatBackgroundCropView();
  updateChatBackgroundEditorControls();
  setChatBackgroundEditorError('');
  setChatBackgroundEditorEnabled(true);
}

// 状态 → 界面的单向回填（拖框、拖手柄、滚轮、滑杆、预置、旋转都走它）。
export function updateChatBackgroundEditorControls() {
  const scale = chatBackgroundCropScale(chatBackgroundCrop(state.chatBackground || {}));
  const limits = chatBackgroundCropScaleLimits();
  const slider = $('#chatBgZoom');
  if (slider) {
    slider.min = String(limits.min);
    slider.max = String(limits.max);
    // 不要把用户正在拖的手柄抢走（值相同则不写）。
    if (Math.abs(Number(slider.value) - scale) > 0.005) slider.value = String(scale);
  }
  const output = $('#chatBgZoomValue');
  if (output) output.textContent = `${Math.round(scale * 100)}%`;
  renderChatBackgroundCropView();
}

export function setChatBackgroundEditorEnabled(enabled) {
  ['#chatBgZoom', '#chatBgFitCover', '#chatBgFitContain', '#chatBgReset', '#chatBgRotate', '#chatBgSave']
    .forEach((selector) => {
      const element = $(selector);
      if (element) element.disabled = !enabled;
    });
}

export function setChatBackgroundEditorError(message) {
  const box = $('#chatBgEditorError');
  if (!box) return;
  box.textContent = String(message || '');
  box.hidden = !message;
}

export function setChatBackgroundStatus(message, isError = false) {
  const status = $('#chatBackgroundStatus');
  if (!status) return;
  status.textContent = String(message || '');
  // `.settings-content .hint` 是 (0,2,0)，普通类压不住它；错误色用 id 级规则。
  status.classList.toggle('is-error', Boolean(isError) && Boolean(message));
}

export function updateSkillSummary() {
  const fixedCount = currentAgentFixedSkillIds().length;
  // 只填数字：按钮自带「Skill」文字标签（此前填「Skill N」→ 顶栏显示「Skill 8 Skill」）。
  $('#skillCount').textContent = String(state.bootstrap.skills.length);
  $('#skillPolicyHint').textContent = '点某个 Skill 那一行，就会把它填进输入框；第一条消息发出后固定下来，整个会话有效，中途手输 /技能名 同样全程有效。固化 Skill 加在系统提示词里，优先级更高、更不容易丢失细节；追加 Skill 只加在会话消息末尾，容易丢失细节';
  const quoted = (state.quotedSkillIds || []).length;
  $('#skillsSummary').textContent = quoted
    ? `${state.bootstrap.skills.length} 个可用 · 本会话已引用 ${quoted} 个（Agent 预设 ${fixedCount} 个，新建会话自动预填引用）`
    : `${state.bootstrap.skills.length} 个可用，当前 Agent 预设 ${fixedCount} 个（新建会话自动预填引用）`;
}

/* ---------- API 供应商：卡片列表 + 点开才弹出的设置对话框 ---------- */

// 请求格式 → 卡片类型标签（与表单下拉同一套格式名，避免两处各写各的）。
const PROVIDER_FORMAT_LABELS = {
  openai_chat: 'OpenAI 兼容',
  codex_responses: 'Codex /responses',
  gemini: 'Gemini',
  claude: 'Claude',
  lm_studio: 'LM Studio',
  ollama: 'Ollama',
  llama_cpp: 'llama.cpp',
  unsloth: 'Unsloth',
};

function providerProfiles() {
  return state.bootstrap?.model_profiles || state.bootstrap?.providers || [];
}

/* ---------- 供应商模板（预设）：卡片网格，选中即回填连接字段 ---------- */

// 卡片首字色块：按预设下标循环取色；色块底/字都用 color-mix 与主题面、字混色，
// 亮暗主题与各皮肤都成立（不引品牌 logo 图片，离线可用、发版不缺图）。
export const PROVIDER_PRESET_ACCENTS = ['#4C6EF5', '#8B5CF6', '#0FA97F', '#E8930C', '#14A0C4', '#D0454A', '#5A67D8', '#C2557A'];
const PRESET_GUIDE_FALLBACK = '选择上方任一模板可自动填好 API URL 与请求格式，只需再粘贴 API Key；也可以直接手填下面的字段。';

export function providerPresets() {
  return Array.isArray(state.providerPresetList) ? state.providerPresetList : [];
}

export function providerPresetById(presetId) {
  const key = String(presetId || '').trim();
  return key ? providerPresets().find((preset) => preset.id === key) || null : null;
}

// 名单唯一来源是后端 /api/provider-presets：拿不到时（离线/旧服务）返回空表，
// 弹层退化成全手填路径，不抛错、不阻塞打开设置。
export async function loadProviderPresets() {
  if (providerPresets().length) return providerPresets();
  try {
    const result = await api('/api/provider-presets');
    state.providerPresetList = Array.isArray(result.presets) ? result.presets : [];
  } catch (_) {
    state.providerPresetList = [];
  }
  return providerPresets();
}

// 卡片副标题：本地后端与自定义没有推荐模型，用「免 Key / 手动填写」说明这张卡给的是什么。
export function providerPresetSubtitle(preset) {
  if (!preset.key_required) return '免 Key';
  return String(preset.model || '') || '手动填写';
}

export function providerPresetCardMarkup(preset, index, activeId = '') {
  const accent = PROVIDER_PRESET_ACCENTS[index % PROVIDER_PRESET_ACCENTS.length];
  const active = preset.id === activeId;
  const name = escapeHtml(preset.name || preset.id || '');
  const abbr = String(preset.abbr || (preset.name || '?')).slice(0, 3);
  return `
    <button type="button" class="provider-preset-card${active ? ' is-active' : ''}" data-provider-preset="${escapeHtml(preset.id)}" aria-pressed="${active ? 'true' : 'false'}" style="--preset-accent:${accent}" title="${name}">
      <span class="provider-preset-abbr" aria-hidden="true">${escapeHtml(abbr)}</span>
      <span class="provider-preset-meta">
        <span class="provider-preset-name">${name}</span>
        <span class="provider-preset-sub">${escapeHtml(providerPresetSubtitle(preset))}</span>
      </span>
    </button>`;
}

// 网格渲染：设置弹层与首启向导共用（同一个空容器 id 由调用方给，高亮各自传各自的选中项）。
export function renderProviderPresetGrid(containerId, activeId = '') {
  const container = document.getElementById(containerId);
  if (!container) return;
  container.innerHTML = providerPresets().map((preset, index) => providerPresetCardMarkup(preset, index, activeId)).join('');
}

// 只翻高亮、不重排 DOM（点卡回填表单时用，避免顺手把滚动位置弹回顶部）。
export function markProviderPresetCards(containerId, activeId = '') {
  const scope = document.getElementById(containerId);
  if (!scope) return;
  scope.querySelectorAll('[data-provider-preset]').forEach((card) => {
    const active = Boolean(activeId) && card.dataset.providerPreset === activeId;
    card.classList.toggle('is-active', active);
    card.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

// 「还有 …」提示：网格只露一部分时，把剩下没露脸的模板名字列出来（名字也来自同一份名单）。
export function providerPresetMoreText(visibleCount) {
  const presets = providerPresets();
  if (!presets.length || presets.length <= visibleCount) return '';
  const rest = presets.slice(visibleCount).map((preset) => preset.name);
  const head = rest.slice(0, 5).join('、');
  return `还有 ${head}${rest.length > 5 ? ' 等' : ''}，共 ${presets.length} 个模板（可滚动查看）。`;
}

// 引导条：选中模板后显示「这是什么站 + 怎么注册拿 Key」，附「打开注册页」按钮；
// 没选模板时给默认说明（向导里传 fallback='' 表示整条隐藏）。
export function fillProviderPresetGuide(root, preset, { fallback = PRESET_GUIDE_FALLBACK } = {}) {
  if (!root) return;
  const text = root.querySelector('.provider-preset-guide-text');
  const button = root.querySelector('.provider-preset-key');
  const hint = preset ? String(preset.hint || '') : fallback;
  root.hidden = !hint;
  if (text) text.textContent = hint;
  if (button) {
    button.hidden = !(preset && preset.key_url);
    button.dataset.presetId = preset ? String(preset.id) : '';
  }
}

// 高亮当前模板（编辑老卡片时按卡里记的 preset_id 反显；没有来源就不高亮）。
// containerId 指到哪个网格就只标哪个网格：设置弹层与首启向导各有一份卡片。
export function setProviderPresetSelection(presetId, containerId = 'providerPresetGrid') {
  const key = String(presetId || '').trim();
  // 名单还没载入时先原样记住（拉回来后再反显）；名单已到时只认表内的 id。
  state.providerPresetId = (!providerPresets().length || providerPresetById(key)) ? key : '';
  markProviderPresetCards(containerId, state.providerPresetId);
}

// 名单拉回来后补渲染（启动竞态：弹层可能先于 /api/provider-presets 打开）。
function refreshProviderPresetGrid() {
  void loadProviderPresets().then(() => {
    renderProviderPresetGrid('providerPresetGrid', state.providerPresetId);
    fillProviderPresetGuide($('#providerPresetGuide'), providerPresetById(state.providerPresetId));
  });
}

// 选中模板：把名称/地址/请求格式/推荐模型/类型填进表单，并切引导文案。
// 只写「模板默认值」，之后用户手改的字段不会再被覆盖（保存时 preset_id 只作来源标记）。
export function applyProviderPreset(presetId) {
  const preset = providerPresetById(presetId);
  if (!preset) return null;
  const local = preset.kind === 'local';
  $('#providerKind').value = local ? '1' : '0';
  state.providerKvmemEnabled = preset.id === 'kvmem';
  if ($('#providerKvmemEnabled')) $('#providerKvmemEnabled').checked = state.providerKvmemEnabled;
  if ($('#providerBasaltEnabled')) $('#providerBasaltEnabled').checked = preset.id === 'basalt';
  $('#providerName').value = preset.name || '';
  $('#providerBaseUrl').value = preset.base_url || '';
  $('#providerFormat').value = preset.request_format || 'openai_chat';
  syncProviderKindOptions();
  setProviderModelOptions([], preset.model || '');
  updateProviderFormatGuide();
  // 预设是程序赋值，不触发 checkbox 的 change 事件——KVMem 区块必须在这里显式展开。
  updateProviderKvmemFields();
  updateProviderContextField();
  updateUnloadModelButton();
  setProviderPresetSelection(preset.id);
  fillProviderPresetGuide($('#providerPresetGuide'), preset);
  return preset;
}

// 「打开注册页」：地址由服务端按预设白名单取（前端只传 preset_id），
// 用系统默认浏览器打开；失败就把原因说清楚，不做 window.open 兜底（内嵌窗口会再开一屏）。
export async function openProviderPresetKeyUrl(presetId) {
  const preset = providerPresetById(presetId);
  if (!preset?.key_url) return;
  try {
    await api('/api/provider-presets/open', { method: 'POST', body: { preset_id: preset.id } });
  } catch (error) {
    toast(`打开注册页失败：${error.message}（可手动访问 ${preset.key_url}）`);
  }
}

function providerCardMarkup(provider) {
  const id = escapeHtml(provider.id || '');
  const label = provider.name || '未命名供应商';
  const name = escapeHtml(label);
  const initial = escapeHtml((Array.from(label.trim())[0] || '?').toUpperCase());
  const format = PROVIDER_FORMAT_LABELS[provider.request_format] || escapeHtml(provider.request_format || '未指定格式');
  // 卡片压成两行：首行（首字头像 + 名称）+ 脚行（格式标签 + 当前角标）。模型名不再上卡片（在弹层里看），
  // 卡片更矮、一行能放下的信息更整齐。头像底色走 --accent-soft（原版配色，不引入新色值）。
  return `
    <div class="provider-card${provider.is_default ? ' is-default' : ''}" data-provider-card="${id}" role="button" tabindex="0" aria-label="编辑 ${name}">
      <button class="provider-card-delete" type="button" data-provider-delete="${id}" title="删除 ${name}" aria-label="删除 ${name}">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg>
      </button>
      <span class="provider-card-head">
        <span class="provider-card-avatar" aria-hidden="true">${initial}</span>
        <span class="provider-card-name" title="${name}">${name}</span>
      </span>
      <span class="provider-card-foot">
        <span class="provider-card-tag">${format}</span>
        ${provider.is_default ? '<span class="provider-card-badge" title="各功能页的默认 API 预选，不代表当前会话">默认</span>' : ''}
        <button class="provider-card-copy" type="button" data-provider-copy="${id}" title="复制 ${name}" aria-label="复制 ${name}">复制</button>
      </span>
    </div>`;
}

export function renderProviders() {
  renderNewConversationDefault();
  const providers = providerProfiles().filter((provider) => (provider.kind || 'online') === state.providerKindTab);
  $$('[data-provider-kind]').forEach((button) => {
    const active = button.dataset.providerKind === state.providerKindTab;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  const container = $('#providerCards');
  if (!container) return;
  // 「添加 API」卡片固定排在最后一张（列表为空时它就是唯一一张卡）。
  container.innerHTML = providers.map(providerCardMarkup).join('') + `
    <button type="button" class="provider-card provider-card-add" data-provider-add>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"></path></svg>
      <span>添加 API</span>
    </button>`;
}

let newDefaultGeneration = 0;
let newDefaultDirty = false;
let newDefaultSaving = false;

function renderDefaultModelOptions(preferred = '') {
  const apiSelect = $('#newConversationDefaultApi');
  const select = $('#newConversationDefaultModel');
  if (!apiSelect || !select) return;
  const models = state.providerModelCatalogs[apiSelect.value] || [];
  select.replaceChildren(new Option(apiSelect.value ? '请选择模型' : '未设置', ''));
  if (preferred && !models.some(item => item.id === preferred)) select.append(new Option(`已保存：${preferred}（需要检查）`, preferred));
  models.forEach(item => select.append(new Option(item.name || item.id, item.id)));
  select.value = preferred;
  select.disabled = newDefaultSaving || !apiSelect.value;
}

function renderDefaultStatus() {
  const status = $('#newConversationDefaultStatus');
  if (!status) return;
  const saved = newConversationDefault();
  if (!saved.configured) {
    status.textContent = '未设置默认，新对话沿用输入区的选择。';
    return;
  }
  if (saved.profile && saved.model_name && !Array.isArray(state.providerModelCatalogs[saved.model_key])) {
    status.textContent = `已保存 ${saved.profile.name || saved.model_key} / ${saved.model_name}，新对话先使用此选择，模型目录将在后台检查。`;
    return;
  }
  status.textContent = saved.valid ? `已保存 ${saved.profile.name || saved.model_key} / ${saved.model_name}`
    : '已保存的默认已失效，新对话将沿用输入区的选择。';
}

async function checkNewDefaultModels({ force = false, preferred = null } = {}) {
  const key = $('#newConversationDefaultApi')?.value || '';
  const desired = preferred === null ? ($('#newConversationDefaultModel')?.value || '') : preferred;
  const generation = ++newDefaultGeneration;
  renderDefaultModelOptions(desired);
  if (!key || !providerProfiles().some(p => p.model_key === key)) { renderDefaultStatus(); return; }
  try {
    await loadModelCatalog(key, { force });
    if (generation !== newDefaultGeneration || $('#newConversationDefaultApi')?.value !== key) return;
    // 用户在目录请求期间选了模型，就保留新选择。
    renderDefaultModelOptions($('#newConversationDefaultModel')?.value || '');
    renderDefaultStatus();
  } catch (error) {
    if (generation === newDefaultGeneration) $('#newConversationDefaultStatus').textContent = `无法检查模型：${error.message}。已保存的默认未改动。`;
  }
}

export function renderNewConversationDefault({ reset = false } = {}) {
  const panel = $('#newConversationDefault');
  const select = $('#newConversationDefaultApi');
  if (!panel || !select) return;
  if (!panel.dataset.bound) {
    panel.dataset.bound = 'true';
    select.addEventListener('change', () => { newDefaultDirty = true; void checkNewDefaultModels({ preferred: '' }); });
    $('#newConversationDefaultModel').addEventListener('change', () => { newDefaultDirty = true; });
    $('#newConversationDefaultCheck').addEventListener('click', () => { void checkNewDefaultModels({ force: true }); });
    $('#newConversationDefaultSave').addEventListener('click', () => { void saveNewConversationDefault(false); });
    $('#newConversationDefaultClear').addEventListener('click', () => { void saveNewConversationDefault(true); });
  }
  if (reset) newDefaultDirty = false;
  if (newDefaultDirty || newDefaultSaving) { renderDefaultStatus(); return; }
  const saved = newConversationDefault();
  const profiles = providerProfiles();
  select.replaceChildren(new Option('未设置', ''));
  profiles.forEach(p => select.append(new Option(p.name || p.model_key, p.model_key)));
  if (saved.model_key && !profiles.some(p => p.model_key === saved.model_key)) select.append(new Option(`已删除：${saved.model_key}`, saved.model_key));
  select.value = saved.model_key;
  renderDefaultModelOptions(saved.model_name);
  renderDefaultStatus();
  if (saved.profile && !Array.isArray(state.providerModelCatalogs[saved.model_key])) void checkNewDefaultModels({ preferred: saved.model_name });
}

export async function saveNewConversationDefault(clear = false) {
  if (newDefaultSaving) return;
  const model_key = clear ? '' : $('#newConversationDefaultApi').value;
  const model_name = clear ? '' : $('#newConversationDefaultModel').value;
  const status = $('#newConversationDefaultStatus');
  if (Boolean(model_key) !== Boolean(model_name)) { status.textContent = '请同时选择 API 和具体模型，或使用「清除默认」。'; return; }
  if (model_key && (!providerProfiles().some(p => p.model_key === model_key)
    || !(state.providerModelCatalogs[model_key] || []).some(m => m.id === model_name))) {
    status.textContent = '默认已失效，请检查模型并重新选择。'; return;
  }
  newDefaultSaving = true;
  ++newDefaultGeneration;
  const controls = [...$('#newConversationDefault').querySelectorAll('button, select')];
  controls.forEach(control => { control.disabled = true; });
  try {
    const result = await api('/api/settings', { method: 'POST', body: {
      new_conversation_model_key: model_key, new_conversation_model_name: model_name,
    } });
    Object.assign(state.bootstrap.settings, result.settings);
    state.bootstrap.default_model_key = result.default_model_key;
    for (const list of [state.bootstrap.model_profiles, state.bootstrap.providers]) {
      for (const profile of list || []) profile.is_default = profile.model_key === result.default_model_key;
    }
    newDefaultDirty = false;
    toast(clear ? '已清除新对话默认' : '新对话默认已保存');
  } catch (error) {
    newDefaultDirty = false;
    toast(`默认保存失败：${error.message}`);
  } finally {
    newDefaultSaving = false;
    controls.forEach(control => { control.disabled = false; });
    renderProviders();
  }
}

export function openProviderCard(providerId) {
  const provider = providerProfiles().find((item) => item.id === providerId);
  if (!provider) return;
  showProviderForm(provider);
}

let providerFormGeneration = 0;
let providerCopyId = '';

function nextProviderCopyName(name) {
  const original = String(name || '').trim() || '供应商';
  const match = original.match(/^(.*\D)(\d+)$/u);
  const base = match ? match[1] : original;
  let number = match ? BigInt(match[2]) + 1n : 1n;
  const used = new Set(providerProfiles().map((provider) => String(provider.name || '').trim()));
  while (used.has(`${base}${number}`)) number += 1n;
  return `${base}${number}`;
}

export function copyProvider(providerId) {
  const source = providerProfiles().find((provider) => provider.id === providerId);
  if (!source) return;
  // 只取可编辑配置：不带源身份、密钥、默认标记、价格或探测缓存。
  const copy = { name: nextProviderCopyName(source.name) };
  for (const field of [
    'kind', 'base_url', 'request_format', 'model', 'preset_id', 'local_backend',
    'service_manager', 'service_manager_url', 'max_output_tokens', 'temperature',
    'reasoning_effort', 'supports_images_explicit',
    'kvmem_install_dir', 'kvmem_launch_config',
  ]) {
    if (source[field] !== undefined) copy[field] = source[field];
  }
  if (!source.context_window_source || ['provider_config', 'local_config'].includes(source.context_window_source)) {
    copy.context_window = source.context_window || source.context_size;
  }
  if (source.model_overrides && typeof source.model_overrides === 'object') {
    copy.model_overrides = cloneModelOverrides(source.model_overrides);
  }
  showProviderForm(copy, { isNew: true });
  // 保存时使用独立身份；即使手改成同名、同 Key，也不会命中原卡的无 id 去重。
  // 远端 HTTP 没有 randomUUID 时沿用项目的时间戳 + 随机串回退。
  providerCopyId = globalThis.crypto?.randomUUID?.()
    || `provider-copy-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  $('#providerDialogSubtitle').textContent = copy.kind === 'local'
    ? '配置已复制，API Key 按需填写；保存后创建独立供应商。'
    : '配置已复制，请填写自己的 API Key；保存后创建独立供应商。';
  $('#providerApiKey').focus();
}

export function showProviderForm(provider = {}, { isNew = false } = {}) {
  ++providerFormGeneration;
  providerCopyId = '';
  ++providerModelCheckGeneration;
  clearTimeout(providerModelCheckTimer);
  $('#providerId').value = provider.id || '';
  $('#providerName').value = provider.name || '';
  $('#providerBaseUrl').value = provider.base_url || '';
  const inferredKind = provider.kind || (['ollama', 'lm_studio', 'llama_cpp', 'unsloth'].includes(provider.request_format) ? 'local' : 'online');
  $('#providerKind').value = inferredKind === 'local' ? '1' : '0';
  state.providerKvmemEnabled = provider.service_manager === 'kvmem';
  $('#providerKvmemEnabled').checked = state.providerKvmemEnabled;
  $('#providerKvmemManagerUrl').value = provider.service_manager_url || 'http://127.0.0.1:18199';
  const kvmemParams = (provider.kvmem_launch_config && provider.kvmem_launch_config.parameters) || {};
  $('#providerKvmemInstallDir').value = provider.kvmem_install_dir || '';
  $('#providerKvmemModelPath').value = kvmemParams.Model || '';
  $('#providerKvmemBackend').value = kvmemParams.Backend || '';
  $('#providerKvmemGpu').value = kvmemParams.Gpu ?? '';
  // 视觉驻留只有合法两值；旧配置/外部导入缺键或带垃圾值时一律落回 CPU 默认。
  $('#providerKvmemVisionResidency').value = kvmemParams.VisionResidency === 'resident' ? 'resident' : 'cpu';
  $('#providerKvmemConfigJson').value = provider.kvmem_launch_config
    ? JSON.stringify(provider.kvmem_launch_config, null, 2)
    : '';
  $('#providerKvmemDetails').open = false;
  $('#providerKvmemCaptureHint').textContent = '';
  // 只读取已保存的 KVMem 配置，表单中的新配置要先保存。
  void refreshProviderKvmemService();
  fillProviderBasaltForm(provider);
  $('#providerContextWindow').value = provider.context_window || provider.context_size || '';
  $('#providerMaxOutputTokens').value = provider.max_output_tokens || '';
  $('#providerTemperature').value = provider.temperature ?? '';
  $('#providerReasoningEffort').value = provider.reasoning_effort || 'auto';
  $('#providerSupportsImages').value = provider.supports_images_explicit === true
    ? 'true'
    : (provider.supports_images_explicit === false ? 'false' : 'auto');
  providerModelOverridesDraft = cloneModelOverrides(provider.model_overrides);
  renderProviderModelOverrides();
  setProviderModelOptions([], provider.model || '');
  $('#providerFormat').value = provider.request_format || 'openai_chat';
  $('#providerApiKey').value = '';
  $('#providerApiKey').type = 'password';
  $('#providerApiKey').placeholder = isNew
    ? (inferredKind === 'local' ? '本地服务不需要时可留空' : '填写新供应商的 API Key')
    : '留空则保留当前 API Key';
  $('#toggleProviderKey').textContent = '显示';
  $('#toggleProviderKey').title = '显示 API Key';
  $('#providerKeyStatus').textContent = provider.has_api_key ? '已配置' : '未配置';
  $('#providerError').textContent = '';
  $('#providerDialogTitle').textContent = isNew ? '添加 API' : (provider.name || 'API 供应商');
  $('#providerDialogSubtitle').textContent = isNew
    ? '选择供应商模板，选好后只需粘贴 API Key'
    : (inferredKind === 'local' ? '本地 API' : '在线 API');
  // 卡片点开即可编辑（不再有「只读 → 点编辑」两态）。
  setProviderEditMode(true);
  // 模板网格：新卡不高亮任何模板；老卡按卡里记的来源反显（没记来源就是全手填配置）。
  setProviderPresetSelection(provider.preset_id || '');
  renderProviderPresetGrid('providerPresetGrid', state.providerPresetId);
  fillProviderPresetGuide($('#providerPresetGuide'), providerPresetById(state.providerPresetId));
  if (!providerPresets().length) refreshProviderPresetGrid();
  syncProviderKindOptions();
  updateProviderFormatGuide();
  updateProviderContextField();
  updateProviderKvmemFields();
  updateProviderVisionHint();
  updateUnloadModelButton();
  const dialog = $('#providerDialog');
  if (dialog && !dialog.open) dialog.showModal();
  // 字段区在 showModal 之前刷新过，那时服务行还不可见，监控判定无需轮询；弹窗显示后补启动一次。
  ensureResourceMonitor();
  $('#providerName').focus();
}

export function syncProviderKindOptions(previousFormat = '') {
  const local = $('#providerKind').value === '1';
  const allowed = local ? ['lm_studio', 'ollama', 'llama_cpp', 'unsloth'] : ['openai_chat', 'codex_responses', 'gemini', 'claude'];
  const format = $('#providerFormat');
  [...format.options].forEach((option) => { option.hidden = !allowed.includes(option.value); });
  if (!allowed.includes(format.value)) {
    // A legacy llama.cpp endpoint was commonly configured as an online
    // OpenAI-compatible API. Switching its type to local must keep the
    // /v1 protocol instead of silently redirecting it to LM Studio's /api/v1.
    format.value = local && previousFormat === 'openai_chat' ? 'llama_cpp' : allowed[0];
  }
  const hint = $('#providerKindHint');
  if (hint) hint.textContent = local ? '本地 API 可使用 llama.cpp、Unsloth、Ollama 或 LM Studio 服务。' : '在线 API 使用远程模型服务。';
}

// KVMem 接管后的格式说明：线路就是 OpenAI 兼容 /v1（与 llama.cpp server 同一套），
// 固定走 llama_cpp，不再让用户手选请求格式——解绑「必须先选 llama.cpp 才出现 KVMem」。
const KVMEM_FORMAT_GUIDE = 'KVMem 固定走 OpenAI 兼容 /v1 接口，无需选择请求格式。在下方填写安装目录和模型文件路径，即可在对话顶栏启动/停止模型。';

// 设置页 KVMem 服务启停：与顶栏共用后端 API 和轮询常量，但状态独立——编辑中的卡
// 不一定是会话当前供应商。新卡未保存没有 id，按钮可用但点击提示先保存。
const providerKvmemServiceState = { busy: false, request: 0 };

function providerKvmemServiceTarget() {
  const id = $('#providerId')?.value.trim();
  const saved = providerProfiles().find((provider) => provider.id === id);
  if (saved?.kind !== 'local' || saved.service_manager !== 'kvmem'
      || $('#providerKind')?.value !== '1' || !$('#providerKvmemEnabled')?.checked) return null;
  return `/api/providers/${encodeURIComponent(id)}/kvmem`;
}

function renderProviderKvmemService(payload) {
  const dot = $('#providerKvmemServiceDot');
  if (!dot) return;
  const status = payload?.status || 'unknown';
  dot.dataset.status = status;
  $('#providerKvmemServiceText').textContent = `状态：${kvmemLabel(status)}`;
  const noTarget = !providerKvmemServiceTarget();
  $('#providerKvmemServiceHint').textContent = noTarget ? '先保存供应商，才能在这里启停本机模型。' : '';
  $('#providerKvmemServiceRefresh').disabled = providerKvmemServiceState.busy;
  $('#providerKvmemServiceStart').disabled = providerKvmemServiceState.busy || noTarget || ['ready', 'running', 'starting'].includes(status);
  $('#providerKvmemServiceStop').disabled = providerKvmemServiceState.busy || noTarget || ['stopped', 'stopping', 'unknown', 'error'].includes(status);
}

export async function refreshProviderKvmemService({ quiet = true } = {}) {
  const request = ++providerKvmemServiceState.request;
  const target = providerKvmemServiceTarget();
  if (!target) { renderProviderKvmemService({ status: 'unknown' }); return null; }
  try {
    const payload = await api(`${target}/status`);
    if (request !== providerKvmemServiceState.request) return null;
    renderProviderKvmemService(payload);
    return payload;
  } catch (error) {
    if (request !== providerKvmemServiceState.request) return null;
    renderProviderKvmemService({ status: 'error', error: error.message });
    if (!quiet) toast(`KVMem 状态读取失败：${error.message}`);
    return null;
  }
}

export async function providerKvmemServiceAction(action) {
  if (providerKvmemServiceState.busy) return;
  const target = providerKvmemServiceTarget();
  if (!target) { toast('先保存供应商，再操作本机模型启停'); return; }
  const current = await refreshProviderKvmemService();
  if (!current) return;
  // 按钮本身就是明确意图，不再弹 confirm 复核；发起前刷新是为了拿最新状态，失败即中止。
  const request = ++providerKvmemServiceState.request;
  const alive = () => providerKvmemServiceState.busy && request === providerKvmemServiceState.request;
  providerKvmemServiceState.busy = true;
  renderProviderKvmemService({ ...current, status: action === 'start' ? 'starting' : 'stopping' });
  try {
    await api(`${target}/${action}`, { method: 'POST', body: { confirm: true } });
    // 有界轮询：直到目标状态、明确失败或超时；偶发状态读取失败继续等，不提前判负。
    const targetStates = action === 'start' ? ['ready', 'running'] : ['stopped'];
    const deadline = Date.now() + KVMEM_POLL_LIMITS[action];
    let final = null;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, KVMEM_POLL_INTERVAL_MS));
      if (!alive()) return;
      const payload = await api(`${target}/status`).catch(() => null);
      if (!alive()) return;
      if (payload) renderProviderKvmemService(payload);
      if (payload && (targetStates.includes(payload.status) || KVMEM_FAIL_STATES.includes(payload.status))) { final = payload; break; }
    }
    if (!alive()) return;
    if (final && targetStates.includes(final.status)) {
      toast(action === 'start' ? 'KVMem 模型已就绪' : 'KVMem 模型已停止，显存已释放');
    } else if (final && KVMEM_FAIL_STATES.includes(final.status)) {
      toast(`KVMem ${action === 'start' ? '启动' : '停止'}未完成：${final.error || kvmemLabel(final.status)}`);
    } else {
      toast(action === 'start'
        ? 'KVMem 启动仍在进行，可稍后点「刷新」查看状态'
        : 'KVMem 停止仍未确认，可稍后点「刷新」查看状态');
    }
  } catch (error) {
    toast(`KVMem 操作失败：${error.message}`);
  } finally {
    providerKvmemServiceState.busy = false;
    if (request === providerKvmemServiceState.request) void refreshProviderKvmemService();
  }
}

export function updateProviderKvmemFields() {
  const local = $('#providerKind')?.value === '1';
  const enabled = $('#providerKvmemEnabled')?.checked;
  updateProviderBasaltFields();
  const basaltOn = Boolean(local && $('#providerBasaltEnabled')?.checked);
  const fields = $('#kvmemProviderFields');
  const active = Boolean(local && enabled);
  if (fields) fields.hidden = !active;
  if (active) {
    ensureResourceMonitor();
    // 勾选即渲染服务行基态：已存卡随后由反显的自动刷新覆盖；新卡没 id，直接提示先保存。
    renderProviderKvmemService({ status: 'unknown' });
  }
  const url = $('#providerKvmemManagerUrl');
  if (url && active && !url.value) url.value = 'http://127.0.0.1:18199';
  const format = $('#providerFormat');
  const guide = $('#providerFormatGuide');
  const formatField = $('#providerFormatField');
  if (active) {
    // KVMem 是独立预设项，不挂在 llama.cpp 名下：整个「请求格式」字段隐藏，
    // 线路在底层固定（存储值仍 llama_cpp，与已存卡片兼容），说明文案换成 KVMem 自己的。
    if (format) format.value = 'llama_cpp';
    if (formatField) formatField.hidden = true;
    if (guide) {
      guide.textContent = KVMEM_FORMAT_GUIDE;
      guide.hidden = false;
    }
  } else if (basaltOn) {
    // Basalt 同样固定走 OpenAI 兼容 /v1，隐藏请求格式字段。
    if (format) format.value = 'llama_cpp';
    if (formatField) formatField.hidden = true;
    if (guide) { guide.textContent = BASALT_FORMAT_GUIDE; guide.hidden = false; }
  } else {
    if (formatField) formatField.hidden = false;
    if (format) format.disabled = !state.providerEditing;
    updateProviderFormatGuide();
  }
}

const BASALT_FORMAT_GUIDE = 'Basalt 固定走 OpenAI 兼容 /v1 接口，无需选择请求格式。在下方填写安装目录和模型文件，即可在对话顶栏启动/停止模型。';
const BASALT_DEFAULTS = { port: 8080, max_context: 32768, kv: 'int8', vision: 'off' };

// —— Basalt 服务行：与 KVMem 同一套交互，接口走 /basalt/*。
const providerBasaltServiceState = { busy: false, request: 0 };
const BASALT_STATUS_LABELS = { stopped: '未启动', starting: '加载中', ready: '运行中', running: '运行中', failed: '启动失败', error: '读取失败', stopping: '停止中', unknown: '未知' };

function providerBasaltServiceTarget() {
  const id = $('#providerId')?.value.trim();
  const saved = providerProfiles().find((provider) => provider.id === id);
  if (saved?.kind !== 'local' || saved.service_manager !== 'basalt'
      || $('#providerKind')?.value !== '1' || !$('#providerBasaltEnabled')?.checked) return null;
  return `/api/providers/${encodeURIComponent(id)}/basalt`;
}

function renderProviderBasaltService(payload) {
  const dot = $('#providerBasaltServiceDot');
  if (!dot) return;
  const status = payload?.status || 'unknown';
  dot.dataset.status = status;
  $('#providerBasaltServiceText').textContent = `状态：${BASALT_STATUS_LABELS[status] || '未知'}`;
  const noTarget = !providerBasaltServiceTarget();
  const hint = $('#providerBasaltServiceHint');
  hint.textContent = noTarget ? '先保存供应商，才能在这里启停本机模型。'
    : (payload?.external ? '该服务不是 Cat Chat 启动的，这里只显示状态，不能停止它。' : (payload?.error || ''));
  const busy = providerBasaltServiceState.busy;
  $('#providerBasaltServiceRefresh').disabled = busy;
  $('#providerBasaltServiceStart').disabled = busy || noTarget || ['ready', 'running', 'starting'].includes(status);
  $('#providerBasaltServiceStop').disabled = busy || noTarget || Boolean(payload?.external)
    || ['stopped', 'stopping', 'unknown', 'error'].includes(status);
}

export async function refreshProviderBasaltService({ quiet = true } = {}) {
  const request = ++providerBasaltServiceState.request;
  const target = providerBasaltServiceTarget();
  if (!target) { renderProviderBasaltService({ status: 'unknown' }); return null; }
  try {
    const payload = await api(`${target}/status`);
    if (request !== providerBasaltServiceState.request) return null;
    renderProviderBasaltService(payload);
    return payload;
  } catch (error) {
    if (request !== providerBasaltServiceState.request) return null;
    renderProviderBasaltService({ status: 'error', error: error.message });
    if (!quiet) toast(`Basalt 状态读取失败：${error.message}`);
    return null;
  }
}

export async function providerBasaltServiceAction(action) {
  if (providerBasaltServiceState.busy) return;
  const target = providerBasaltServiceTarget();
  if (!target) { toast('先保存供应商，再操作本机模型启停'); return; }
  const current = await refreshProviderBasaltService();
  if (!current) return;
  const request = ++providerBasaltServiceState.request;
  const alive = () => providerBasaltServiceState.busy && request === providerBasaltServiceState.request;
  providerBasaltServiceState.busy = true;
  renderProviderBasaltService({ ...current, status: action === 'start' ? 'starting' : 'stopping' });
  try {
    await api(`${target}/${action}`, { method: 'POST', body: { confirm: true } });
    const targetStates = action === 'start' ? ['ready', 'running'] : ['stopped'];
    const deadline = Date.now() + KVMEM_POLL_LIMITS[action];
    let final = null;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, KVMEM_POLL_INTERVAL_MS));
      if (!alive()) return;
      const payload = await api(`${target}/status`).catch(() => null);
      if (!alive()) return;
      if (payload) renderProviderBasaltService(payload);
      if (payload && (targetStates.includes(payload.status) || KVMEM_FAIL_STATES.includes(payload.status))) { final = payload; break; }
    }
    if (!alive()) return;
    if (final && targetStates.includes(final.status)) {
      toast(action === 'start' ? 'Basalt 模型已就绪' : 'Basalt 模型已停止，显存已释放');
    } else if (final && KVMEM_FAIL_STATES.includes(final.status)) {
      toast(`Basalt ${action === 'start' ? '启动' : '停止'}未完成：${final.error || '请查看日志'}`);
    } else {
      toast(action === 'start' ? 'Basalt 启动仍在进行，可稍后点「刷新」查看状态' : 'Basalt 停止仍未确认，可稍后点「刷新」查看状态');
    }
  } catch (error) {
    toast(`Basalt 操作失败：${error.message}`);
  } finally {
    providerBasaltServiceState.busy = false;
    if (request === providerBasaltServiceState.request) void refreshProviderBasaltService();
  }
}

export function updateProviderBasaltFields() {
  const local = $('#providerKind')?.value === '1';
  const checkbox = $('#providerBasaltEnabled');
  // 互斥在各自的勾选事件里处理（见 15-bind-events.js）；这里只按当前勾选状态刷新显示。
  const active = Boolean(local && checkbox?.checked);
  const fields = $('#basaltProviderFields');
  if (fields) fields.hidden = !active;
  const block = $('#providerBasaltBlock');
  if (block) block.hidden = !active;
  const gpuMode = $('#providerBasaltVision')?.value === 'gpu';
  const gpuWrap = $('#providerBasaltVisionGpuWrap');
  if (gpuWrap) gpuWrap.hidden = !(active && gpuMode);
  if (!active) return;
  if (!$('#providerBasaltPort').value) $('#providerBasaltPort').value = BASALT_DEFAULTS.port;
  if (!$('#providerBasaltMaxContext').value) $('#providerBasaltMaxContext').value = BASALT_DEFAULTS.max_context;
  renderProviderBasaltService({ status: 'unknown' });
  ensureResourceMonitor();
}

export function syncProviderBasaltPort() {
  // 推理地址由端口决定，两处保持一致，避免用户改了一边忘了另一边。
  const port = Number($('#providerBasaltPort')?.value);
  if (Number.isInteger(port) && port >= 1024 && port <= 65535 && $('#providerBasaltEnabled')?.checked) {
    $('#providerBaseUrl').value = `http://127.0.0.1:${port}/v1`;
  }
}

function fillProviderBasaltForm(provider) {
  const cfg = (provider.service_manager === 'basalt' && provider.basalt_config) || {};
  $('#providerBasaltEnabled').checked = provider.service_manager === 'basalt';
  $('#providerBasaltInstallDir').value = cfg.install_dir || '';
  $('#providerBasaltModelPath').value = cfg.model || '';
  $('#providerBasaltPort').value = cfg.port || '';
  $('#providerBasaltMaxContext').value = cfg.max_context || '';
  $('#providerBasaltKv').value = cfg.kv || BASALT_DEFAULTS.kv;
  const vision = String(cfg.vision || 'off');
  const isGpu = /^\d+$/.test(vision);
  $('#providerBasaltVision').value = isGpu ? 'gpu' : (['off', 'dynamic'].includes(vision) ? vision : 'off');
  $('#providerBasaltVisionGpu').value = isGpu ? vision : '';
  $('#providerBasaltStopComfy').checked = Boolean(cfg.stop_comfyui);
  $('#providerBasaltExtraArgs').value = cfg.extra_args || '';
  $('#providerBasaltDetails').open = false;
  void refreshProviderBasaltService();
}

function collectProviderBasaltConfig() {
  const visionMode = $('#providerBasaltVision').value;
  const gpu = $('#providerBasaltVisionGpu').value.trim();
  if (visionMode === 'gpu' && !/^\d+$/.test(gpu)) throw new Error('识图选了「指定显卡」，请填写显卡编号（数字）');
  return {
    install_dir: $('#providerBasaltInstallDir').value.trim(),
    model: $('#providerBasaltModelPath').value.trim(),
    port: Number($('#providerBasaltPort').value) || BASALT_DEFAULTS.port,
    max_context: Number($('#providerBasaltMaxContext').value) || BASALT_DEFAULTS.max_context,
    kv: $('#providerBasaltKv').value,
    vision: visionMode === 'gpu' ? gpu : visionMode,
    stop_comfyui: $('#providerBasaltStopComfy').checked,
    extra_args: $('#providerBasaltExtraArgs').value.trim(),
  };
}

// 「读取当前运行配置」：把控制程序的 active_config / 默认参数回填进表单。
// 不绑定供应商（新卡也能用）；控制程序没开时先征得同意再后台拉起（不启动模型）。
// 回包异步到达时核对表单代次，避免覆盖用户已切换的另一张卡。
let kvmemCaptureInFlight = false;
export async function captureProviderKvmem() {
  const fields = $('#kvmemProviderFields');
  if (!fields || fields.hidden || kvmemCaptureInFlight) return;
  const managerUrl = $('#providerKvmemManagerUrl').value.trim() || 'http://127.0.0.1:18199';
  const installDir = $('#providerKvmemInstallDir').value.trim();
  const generation = providerFormGeneration;
  const button = $('#providerKvmemCapture');
  const hint = $('#providerKvmemCaptureHint');
  kvmemCaptureInFlight = true;
  if (button) button.disabled = true;
  if (hint) hint.textContent = '正在读取运行配置……';
  const showHint = (text) => { if (hint && generation === providerFormGeneration) hint.textContent = text; };
  try {
    let payload;
    try {
      payload = await api('/api/kvmem/capture', { method: 'POST', body: { manager_url: managerUrl, install_dir: installDir } });
    } catch (error) {
      if (error.status !== 409 || !error.payload?.needs_confirm) throw error;
      if (!confirm('KVMem 控制程序未运行。要后台拉起它读取默认参数吗？\n不会启动模型，也不会弹控制台窗口。')) {
        showHint('');
        return;
      }
      payload = await api('/api/kvmem/capture', {
        method: 'POST',
        body: { manager_url: managerUrl, install_dir: installDir, confirm: true },
      });
    }
    if (generation !== providerFormGeneration) return;
    applyKvmemCapture(payload);
    showHint(payload.source === 'active' ? '已导入当前运行配置；记得保存供应商。' : '已导入默认参数；记得填写模型路径并保存。');
  } catch (error) {
    showHint(`读取失败：${error.message}`);
  } finally {
    kvmemCaptureInFlight = false;
    if (button) button.disabled = false;
  }
}

// 本机原生选择器：安装目录选文件夹、模型选文件。
// 对话框弹在跑服务的那台电脑上，所以手机/局域网访问时这颗按钮由 hideLocalPickers() 藏掉，
// 否则点了只会以为页面卡住。文件对话框不按扩展名过滤（.gguf / .ninfer / .safetensors 都有）。
export async function pickKvmemPath(targetId, mode, service = 'KVMem') {
  const input = $('#' + targetId);
  if (!input) return;
  const prefix = service === 'Basalt' ? 'providerBasaltPick' : 'providerKvmemPick';
  const button = mode === 'file' ? $('#' + prefix + 'File') : $('#' + prefix + 'Dir');
  if (button) button.disabled = true;
  try {
    const result = await api('/api/fs/pick', {
      method: 'POST',
      body: {
        mode: mode === 'file' ? 'file' : 'dir',
        initial: input.value.trim(),
        title: mode === 'file' ? '选择模型文件' : `选择 ${service} 安装目录`,
      },
    });
    if (result.cancelled) return;
    input.value = result.path || '';
    // 手动派发 input：这条框没有 keyup 监听，但外部若按 input 事件做联动，别让它漏掉。
    input.dispatchEvent(new Event('input', { bubbles: true }));
  } catch (error) {
    toast(`选择失败：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

// 只有本机（127.0.0.1 / localhost）能用原生对话框；手机走局域网地址时把它们藏起来。
export function hideLocalPickers() {
  const host = String(location.hostname || '').toLowerCase();
  const isLocal = host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]';
  if (isLocal) return;
  $$('[data-local-picker]').forEach((button) => { button.hidden = true; });
}

function applyKvmemCapture(payload) {
  const params = (payload && payload.parameters) || {};
  $('#providerKvmemModelPath').value = params.Model || '';
  $('#providerKvmemBackend').value = params.Backend || '';
  $('#providerKvmemGpu').value = params.Gpu ?? '';
  $('#providerKvmemVisionResidency').value = params.VisionResidency === 'resident' ? 'resident' : 'cpu';
  $('#providerKvmemConfigJson').value = JSON.stringify({ schema_version: 1, parameters: params }, null, 2);
  // GPU 自动检测：候选进 datalist；只有一块卡就直接带入，不用手敲 UUID。
  const gpus = Array.isArray(payload?.gpus) ? payload.gpus : [];
  const list = $('#providerKvmemGpuList');
  if (list) {
    list.replaceChildren(...gpus.map((gpu) => {
      const option = document.createElement('option');
      option.value = gpu.uuid || '';
      option.label = gpu.name ? `${gpu.name}（${gpu.memory_mib || '?'} MiB）` : '';
      return option;
    }));
  }
  if (!$('#providerKvmemGpu').value && gpus.length === 1) {
    $('#providerKvmemGpu').value = gpus[0].uuid || '';
  }
}

export function updateProviderFormatGuide() {
  const guide = $('#providerFormatGuide');
  const format = $('#providerFormat').value;
  const guides = {
    // 在线格式：回答「URL 到底带不带 /v1」和「哪类模型用这个格式」——同一张卡里换模型时，
    // 格式和地址必须一起改（Gemini/Claude/Kimi 走 OpenAI 兼容口，GPT-5/Codex 才走 Responses）。
    openai_chat: '地址照站点文档填：OpenAI 官方与多数中转站要带 /v1；DeepSeek 官方、TE 根地址这类不带 /v1。应用只补 /chat/completions 端点路径，不会改你填的版本段。',
    codex_responses: 'GPT-5 / Codex 系模型专用：请求打到 /v1/responses，URL 末尾一般要补 /v1（如 https://中转站/v1）。Gemini、Claude、Kimi 等普通模型请改回「OpenAI 兼容」。',
    gemini: 'Gemini 官方格式：URL 填到域名（https://generativelanguage.googleapis.com），不要带 /v1beta，路径由应用补全。中转站里的 Gemini 模型多数走「OpenAI 兼容」，不是这个格式。',
    claude: 'Claude 官方格式：URL 填 https://api.anthropic.com，不要带 /v1，路径由应用补 /v1/messages。中转站里的 Claude 模型多数走「OpenAI 兼容」。',
    ollama: '先启动 Ollama。API URL 通常填写 http://127.0.0.1:11434/v1；API Key 可留空；模型名称可通过 ollama list 查看，然后点击“检查模型”。',
    lm_studio: '先在 LM Studio 的 Developer / Local Server 页面启动服务并加载模型。API URL 通常填写 http://127.0.0.1:1234/v1；API Key 可留空，然后点击“检查模型”。',
    llama_cpp: '先启动 llama.cpp server。API URL 通常填写 http://127.0.0.1:8080/v1；API Key 可留空，然后点击“检查模型”。',
    unsloth: '先启动 Unsloth（桌面版或 unsloth studio）。API URL 通常填写 http://127.0.0.1:8000 或 http://127.0.0.1:8888；API Key 在 Unsloth Settings → API 创建（sk-unsloth-…）；上下文长度由启动参数 unsloth run -c <tokens> 决定。然后点击“检查模型”。',
  };
  guide.textContent = guides[format] || '';
  guide.hidden = !guides[format];
}

export function updateProviderContextField() {
  ['#providerContextWindow', '#providerMaxOutputTokens', '#providerTemperature'].forEach((selector) => {
    const element = $(selector);
    if (element) element.disabled = !state.providerEditing;
  });
}

export function setProviderEditMode(editing) {
  state.providerEditing = editing;
  [
    '#providerName', '#providerBaseUrl', '#providerApiKey', '#providerFormat',
    '#providerKind', '#providerModel', '#providerModelTrigger', '#providerModelCustom', '#providerContextWindow',
    '#providerMaxOutputTokens', '#providerTemperature', '#providerReasoningEffort',
    '#providerSupportsImages', '#loadProviderModels', '#providerAddModelOverride',
  ].forEach((selector) => {
    const element = $(selector);
    if (element) element.disabled = !editing;
  });
  updateProviderContextField();
  updateUnloadModelButton();
}

export function setProviderModelOptions(models = [], current = '') {
  const select = $('#providerModel');
  const unique = [];
  const seen = new Set();
  models.forEach((model) => {
    const id = String(model.id || '').trim();
    if (!id || seen.has(id)) return;
    seen.add(id);
    unique.push({ id, name: String(model.name || id) });
    state.providerModelCapabilities[id] = {
      context_window: model.context_window,
      max_output_tokens: model.max_output_tokens,
      supports_images: typeof model.supports_images === 'boolean' ? model.supports_images : undefined,
    };
  });
  if (current && !seen.has(current)) unique.unshift({ id: current, name: current });
  const prompt = unique.length > 1 && !current
    ? `<option value="">请选择模型（${unique.length} 个可用）</option>`
    : '';
  select.innerHTML = unique.length
    ? prompt + unique.map((model) => `<option value="${escapeHtml(model.id)}">${escapeHtml(model.name)}</option>`).join('')
    : '<option value="">填写连接信息后自动检查</option>';
  select.insertAdjacentHTML('beforeend', '<option value="__custom__">手动输入模型名称…</option>');
  select.value = current || (unique.length === 1 ? unique[0].id : '');
  $('#providerModelCustom').hidden = true;
  $('#providerModelCustom').required = false;
  syncModelSelectTrigger('providerModel', 'providerModelTrigger');
}

export function applyProviderModelCapabilities() {
  const model = $('#providerModel').value;
  const capability = state.providerModelCapabilities[model] || {};
  const render = (value, hintId, buttonId, label) => {
    const hint = $(hintId);
    const button = $(buttonId);
    const number = Number(value);
    const hasValue = Number.isFinite(number) && number > 0;
    if (hint) {
      hint.hidden = !hasValue;
      hint.textContent = hasValue
        ? `模型目录报告：${number.toLocaleString()}；仅供参考，尚未写入设置。`
        : '';
    }
    if (button) {
      button.hidden = !hasValue;
      button.dataset.capabilityValue = hasValue ? String(number) : '';
      button.dataset.capabilityField = label;
    }
  };
  render(capability.context_window, '#providerContextCapability', '#applyProviderContextCapability', 'context_window');
  render(capability.max_output_tokens, '#providerMaxOutputCapability', '#applyProviderMaxOutputCapability', 'max_output_tokens');
  updateProviderVisionHint();
}

export function applyProviderCapability(field) {
  const model = $('#providerModel').value;
  const capability = state.providerModelCapabilities[model] || {};
  const selector = field === 'max_output_tokens' ? '#providerMaxOutputTokens' : '#providerContextWindow';
  const value = Number(capability[field]);
  if (!Number.isFinite(value) || value <= 0) return;
  $(selector).value = String(value);
  const input = $(selector);
  input.dispatchEvent(new Event('input', { bubbles: true }));
  applyProviderModelCapabilities();
}

export function updateProviderVisionHint() {
  const hint = $('#providerVisionHint');
  const choice = $('#providerSupportsImages').value;
  if (choice === 'true') {
    hint.textContent = '已强制设为支持图片；Cat Chat 会把用户图片直接交给该模型。';
    return;
  }
  if (choice === 'false') {
    hint.textContent = '已强制设为纯文本；用户原图不会发送给该模型。';
    return;
  }
  const capability = state.providerModelCapabilities[$('#providerModel').value];
  if (typeof capability?.supports_images === 'boolean') {
    hint.textContent = `模型目录报告：${capability.supports_images ? '支持图片' : '纯文本'}（仍保持自动检测，不写入强制配置）。`;
    return;
  }
  hint.textContent = '自动检测会优先读取运行端能力；上传图片时才会执行最小图片探针。';
}

export function toggleCustomModel() {
  const custom = $('#providerModel').value === '__custom__';
  $('#providerModelCustom').hidden = !custom;
  $('#providerModelCustom').required = custom;
  syncModelSelectTrigger('providerModel', 'providerModelTrigger');
  if (custom) $('#providerModelCustom').focus();
}

export function providerFormValue() {
  const selectedModel = $('#providerModel').value;
  const kind = $('#providerKind').value === '1' ? 'local' : 'online';
  const numberOrUndefined = (selector) => {
    const raw = $(selector).value.trim();
    return raw ? Number(raw) : undefined;
  };
  const imageChoice = $('#providerSupportsImages').value;
  const kvmemEnabled = kind === 'local' && Boolean($('#providerKvmemEnabled')?.checked);
  const basaltEnabled = kind === 'local' && !kvmemEnabled && Boolean($('#providerBasaltEnabled')?.checked);
  const basaltConfig = basaltEnabled ? collectProviderBasaltConfig() : undefined;
  // KVMem 启动配置：专用字段（模型路径/后端/GPU/视觉驻留）保存时覆盖 JSON 里的同名键；
  // JSON 其余键（上下文、显存预算等）原样保留。非法 JSON 直接报错，不静默丢弃。
  let kvmemInstallDir;
  let kvmemLaunchConfig;
  if (kvmemEnabled) {
    kvmemInstallDir = $('#providerKvmemInstallDir').value.trim();
    const rawJson = $('#providerKvmemConfigJson').value.trim();
    let params = {};
    if (rawJson) {
      let parsed;
      try {
        parsed = JSON.parse(rawJson);
      } catch {
        throw new Error('完整启动参数不是合法 JSON，请修正或清空后再保存');
      }
      if (!parsed || typeof parsed !== 'object' || parsed.schema_version !== 1 || typeof parsed.parameters !== 'object' || !parsed.parameters) {
        throw new Error('完整启动参数必须是 {schema_version: 1, parameters: {...}} 结构');
      }
      params = { ...parsed.parameters };
    }
    params.Model = $('#providerKvmemModelPath').value.trim();
    params.Backend = $('#providerKvmemBackend').value || params.Backend || '';
    const gpu = $('#providerKvmemGpu').value.trim();
    if (gpu) params.Gpu = gpu;
    else delete params.Gpu;
    // 视觉驻留总是显式写入（控制程序草稿默认 cpu），显式键优先于 JSON 里的同名键。
    params.VisionResidency = $('#providerKvmemVisionResidency').value === 'resident' ? 'resident' : 'cpu';
    kvmemLaunchConfig = { schema_version: 1, parameters: params };
  }
  return {
    id: $('#providerId').value,
    // 来源模板（可空）：服务端据此回填空字段，也让卡片记住自己是哪个模板来的。
    preset_id: state.providerPresetId || '',
    name: $('#providerName').value.trim(),
    base_url: $('#providerBaseUrl').value.trim(),
    model: selectedModel === '__custom__' ? $('#providerModelCustom').value.trim() : selectedModel,
    api_key: $('#providerApiKey').value.trim(),
    kind,
    local_backend: kind === 'local' ? $('#providerFormat').value : undefined,
    request_format: $('#providerFormat').value,
    service_manager: kvmemEnabled ? 'kvmem' : (basaltEnabled ? 'basalt' : ''),
    basalt_config: basaltConfig,
    service_manager_url: kvmemEnabled ? $('#providerKvmemManagerUrl').value.trim() : undefined,
    kvmem_install_dir: kvmemInstallDir,
    kvmem_launch_config: kvmemLaunchConfig,
    // 由 Basalt 管理时，上下文窗口默认等于它的最大上下文；识图选「自动」时按 Basalt 的识图开关同步。
    context_window: numberOrUndefined('#providerContextWindow') ?? basaltConfig?.max_context,
    max_output_tokens: numberOrUndefined('#providerMaxOutputTokens'),
    temperature: numberOrUndefined('#providerTemperature'),
    reasoning_effort: $('#providerReasoningEffort').value,
    supports_images: imageChoice === 'auto' ? (basaltConfig ? basaltConfig.vision !== 'off' : null) : imageChoice === 'true',
    model_overrides: cloneModelOverrides(providerModelOverridesDraft),
    // 单价**不在这里提交**：定价已迁到「用量统计 → 右上角 费用单价」（按 base_url 分组 →
    // 模型），走 POST /api/providers/pricing 单点写入。不带价格键时后端不动旧值
    // （config.upsert_model_profile 的向后兼容分支），所以这张表单既不会误清也不会覆盖价格。
  };
}

let providerModelCheckGeneration = 0;
export async function loadProviderModels({ automatic = false } = {}) {
  if (!state.providerEditing) return;
  let values;
  try {
    values = providerFormValue();
  } catch (error) {
    // KVMem JSON 参数非法时不再继续检查模型，把原因写进表单错误行。
    if (!automatic) $('#providerError').textContent = error.message;
    return;
  }
  const generation = ++providerModelCheckGeneration;
  const snapshot = JSON.stringify(values);
  const current = () => {
    if (!(state.providerEditing && generation === providerModelCheckGeneration)) return false;
    try {
      return JSON.stringify(providerFormValue()) === snapshot;
    } catch {
      return false; // 表单变为非法（如 JSON 被改坏）视为已改动，停止本次检查。
    }
  };
  const localFormat = ['lm_studio', 'ollama', 'llama_cpp', 'unsloth'].includes(values.request_format);
  if (!values.base_url || (!values.api_key && !values.id && !localFormat)) {
    if (!automatic) $('#providerError').textContent = '请先填写 API URL 和 API Key';
    return;
  }
  const button = $('#loadProviderModels');
  const providerKey = `${values.kind === 'local' ? 'local' : 'online'}:${String(values.id || '').trim()}`;
  const saved = providerProfiles().find(profile => profile.model_key === providerKey);
  const catalogUrl = value => String(value || '').trim().replace(/\/+$/, '');
  const catalogFormat = value => String(value || 'openai_chat').trim().toLowerCase();
  // 目录只取决于 URL、请求格式与密钥。空密钥表示保留已保存值；保存值已脱敏，
  // 填写密钥时无法确认是否相同。未保存的连接检查只回显表单，不能污染会话或新对话默认目录。
  const sharedCatalog = Boolean(saved && !String(values.api_key || '').trim()
    && catalogUrl(values.base_url) === catalogUrl(saved.base_url)
    && catalogFormat(values.request_format) === catalogFormat(saved.request_format));
  button.disabled = true;
  button.textContent = '检查中…';
  if (!automatic) $('#providerError').textContent = '正在获取可用模型…';
  try {
    const models = sharedCatalog ? await loadModelCatalog(providerKey, { force: true })
      : (await api('/api/providers/models', { method: 'POST', body: values })).models;
    if (!current()) return;
    if (!models?.length) throw new Error('接口没有返回可用模型，请检查供应商配置');
    const selected = $('#providerModel').value;
    setProviderModelOptions(models, selected && selected !== '__custom__' ? selected : '');
    applyProviderModelCapabilities();
    $('#providerError').textContent = '模型目录可访问；请继续点击“测试连接”验证实际推理。';
    if (sharedCatalog && $('#modelSelect')?.value === providerKey) void populateComposerModels();
    toast(`已找到 ${models.length} 个模型`);
    renderDefaultStatus();
  } catch (error) {
    if (!current()) return;
    $('#providerError').textContent = `模型检查失败：${error.message}`;
    if (!$('#providerModel').value) setProviderModelOptions([], '');
  } finally {
    if (generation === providerModelCheckGeneration) {
      button.disabled = false;
      button.textContent = '检查模型';
    }
  }
}

export let providerModelCheckTimer;
export function scheduleProviderModelCheck() {
  clearTimeout(providerModelCheckTimer);
  providerModelCheckTimer = setTimeout(() => loadProviderModels({ automatic: true }), 350);
}

// 保存成功后把服务端返回的卡片并回本地 bootstrap，并刷新模型 / 视觉下拉。
// 设置弹层与首启向导共用：两处都保存 API，刷新动作必须一致（少刷一处就会出现
// 「刚加完供应商但模型下拉里没有它」）。
export function syncSavedProvider(saved) {
  const previous = providerProfiles().find(item => item.id === saved.id);
  const providerKeys = [...new Set([previous?.model_key, saved.model_key].filter(Boolean))];
  ['providers', 'model_profiles'].forEach((key) => {
    const list = state.bootstrap[key] || (state.bootstrap[key] = []);
    const index = list.findIndex((item) => item.id === saved.id);
    if (index >= 0) list[index] = saved;
    else list.push(saved);
  });
  invalidateModelCatalogs(providerKeys);
  notifyProvidersChanged(providerKeys);
  const visionSelect = $('#visionProvider');
  if (visionSelect) delete visionSelect.dataset.populated;
  populateVisionSettings();
  populateModels();
  // 新卡片默认没有单价 ⇒ 用量页「费用单价」角标要跟着变（不用等切回设置页才发现）。
  refreshUsagePricingBadge();
  syncComposerModelPicker();
  if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
    document.dispatchEvent(new CustomEvent('cat-chat:model-overrides-updated'));
  }
}

// 保存进行中的重入闸：`#saveProvider` 禁用只能挡住"点按钮"，**挡不住在输入框里按回车**
// （disabled 的提交按钮不会派发 click，但表单仍会 submit）。两个都要。
let providerSaveInFlight = false;

export async function saveProvider(event) {
  event.preventDefault();
  if (providerSaveInFlight) return;
  const generation = providerFormGeneration;
  const copyId = providerCopyId;
  const isCurrent = () => generation === providerFormGeneration;
  const button = $('#saveProvider');
  const label = button?.textContent || '保存设置';
  providerSaveInFlight = true;
  if (button) {
    // 与首启向导 saveOnboardingProvider 同款：保存期间禁用 + 「保存中…」，
    // 两处共用 syncSavedProvider，交互态也必须一致（少刷一处就是这次的事故）。
    button.disabled = true;
    button.textContent = '保存中…';
  }
  try {
    const values = providerFormValue();
    if (!isCurrent()) return; // 表单在保存前被关闭或切换，尚未提交的草稿就此取消。
    if (!values.model) {
      $('#providerError').textContent = '请先选择或填写模型名称';
      ($('#providerModel').value === '__custom__' ? $('#providerModelCustom') : $('#providerModelTrigger'))?.focus();
      return;
    }
    if (copyId && !values.id) values.id = copyId;
    const saved = await api('/api/providers', { method: 'POST', body: values });
    // 先落"结果"，再刷新：`syncSavedProvider` 的第一步是把卡片并进本地 bootstrap
    // （必须成功，否则关窗后列表里看不到新卡片），后面的 populateModels /
    // populateVisionSettings 只是顺手刷新——旧实现里它们抛错会连 toast 与关窗一起
    // 跳过，用户看到的同样是"点了没反应"。刷新失败只写控制台，不影响保存结论。
    if (isCurrent()) $('#providerId').value = saved.id;
    try {
      syncSavedProvider(saved);
    } catch (refreshError) {
      console.error('[providers] 供应商已保存，但刷新列表失败', refreshError);
    }
    if (isCurrent()) cancelProviderEdit();
    else renderProviders();
    toast('API 供应商已保存');
  } catch (error) {
    // 弹窗可能已被"另一次并发的保存"关掉：那时把错误写进 #providerError 等于丢进
    // 看不见的地方（体感仍是"没反应"）。弹窗还在就原地提示，已关就 toast 出来。
    if (isCurrent() && $('#providerDialog')?.open) $('#providerError').textContent = error.message;
    else toast(`保存失败：${error.message}`);
  } finally {
    providerSaveInFlight = false;
    if (button) {
      button.disabled = false;
      button.textContent = label;
    }
  }
}

export function addProvider() {
  const local = state.providerKindTab === 'local';
  showProviderForm({
    kind: state.providerKindTab,
    request_format: local ? 'lm_studio' : 'openai_chat',
  }, { isNew: true });
}

// 关闭设置弹层并复位编辑态；Esc、右上角关闭按钮、取消、保存成功四条路径都走这里。
export function cancelProviderEdit() {
  ++providerFormGeneration;
  providerCopyId = '';
  ++providerModelCheckGeneration;
  clearTimeout(providerModelCheckTimer);
  state.providerEditing = false;
  providerModelOverridesDraft = {};
  if ($('#modelPickerDialog')?.open) $('#modelPickerDialog').close('cancel');
  if ($('#modelOverrideDialog')?.open) $('#modelOverrideDialog').close('cancel');
  const dialog = $('#providerDialog');
  if (dialog?.open) dialog.close();
  renderProviders();
}

// 卡片右上角 × 的删除入口：按 id 删（不再依赖「先在下拉里选中」）。
export async function deleteProvider(providerId) {
  const provider = providerProfiles().find((item) => item.id === providerId);
  if (!provider) return;
  if (!confirm(`删除供应商“${provider.name || provider.id}”？这会同时移除模型配置。`)) return;
  try {
    await api(`/api/providers/${encodeURIComponent(providerId)}`, { method: 'DELETE' });
    const data = await api('/api/bootstrap');
    state.bootstrap = { ...state.bootstrap, ...data };
    const providerKeys = [provider.model_key].filter(Boolean);
    invalidateModelCatalogs(providerKeys);
    notifyProvidersChanged(providerKeys);
    const visionSelect = $('#visionProvider');
    if (visionSelect) delete visionSelect.dataset.populated;
    if ($('#providerId').value === providerId) {
      cancelProviderEdit();
    } else {
      renderProviders();
    }
    populateModels();
    populateVisionSettings();
    toast('供应商已删除');
  } catch (error) {
    toast(`删除 API 失败：${error.message}`);
  }
}

// 连接测试结果 → 一行人话（设置弹层与首启向导共用，避免两处各写一套来源名）。
export function providerTestSummary(result) {
  const sourceLabels = {
    explicit: '手动配置',
    llama_props: 'llama.cpp /props',
    ollama_show: 'Ollama capabilities',
    lm_studio_models: 'LM Studio 模型目录',
    image_probe: '真实图片探针',
    model_name: '模型名推断（未确认）',
  };
  const vision = result.supports_images ? '支持图片' : '纯文本';
  const source = sourceLabels[result.capability_source] || result.capability_source || '未知';
  const proxyNote = result.proxy_state?.note ? `；${result.proxy_state.note}` : '';
  return `推理连接成功：${result.response}；视觉：${vision}；来源：${source}${proxyNote}`;
}

export async function testProvider() {
  const generation = providerFormGeneration;
  $('#providerError').textContent = '正在测试连接…';
  try {
    const result = await api('/api/providers/test', { method: 'POST', body: providerFormValue() });
    if (generation !== providerFormGeneration) return;
    $('#providerError').textContent = providerTestSummary(result);
  } catch (error) {
    if (generation !== providerFormGeneration) return;
    $('#providerError').textContent = `模型目录可能可访问，但推理服务不可用：${error.message}`;
  }
}

export async function toggleProviderKey() {
  const input = $('#providerApiKey');
  const button = $('#toggleProviderKey');
  const generation = providerFormGeneration;
  const providerId = $('#providerId').value;
  const isCurrent = () => generation === providerFormGeneration && $('#providerId').value === providerId;
  if (input.type === 'text') {
    input.type = 'password';
    button.textContent = '显示';
    button.title = '显示 API Key';
    return;
  }
  try {
    if (!input.value && providerId) {
      const result = await api(`/api/providers/${encodeURIComponent(providerId)}/secret`);
      if (!isCurrent() || input.value) return;
      input.value = result.api_key || '';
    }
    input.type = 'text';
    button.textContent = '隐藏';
    button.title = '隐藏 API Key';
  } catch (error) {
    if (isCurrent()) $('#providerError').textContent = error.message;
  }
}

export function populateRuntimeSettings() {
  const settings = state.bootstrap.settings;
  if ($('#commandTimeout')) $('#commandTimeout').value = settings.command_timeout;
  if ($('#contextWarningPercent')) {
    $('#contextWarningPercent').value = Number(settings.context_warning_percent ?? 80);
  }
  // 自动整理上下文：三项都要原样回显（off / 30 等都不是「空值回落」场景）。
  const compaction = settings.auto_compaction || {};
  if ($('#autoCompactionMode')) {
    $('#autoCompactionMode').value = String(compaction.mode || 'auto');
  }
  if ($('#autoCompactionThreshold')) {
    $('#autoCompactionThreshold').value = Number(compaction.threshold_percent ?? 70);
  }
  if ($('#autoCompactionRetain')) {
    $('#autoCompactionRetain').value = Number(compaction.retain_turns ?? 3);
  }
  // 本地首字节超时 / Agent 最大步数：0 有意义（分别表示「关闭本层」「不限制」），
  // 因此不能用 `|| 默认值` 回填，必须原样回显。
  if ($('#localFirstByteTimeout')) {
    $('#localFirstByteTimeout').value = Number(settings.local_first_byte_timeout_seconds ?? 120);
  }
  if ($('#agentStepLimit')) {
    $('#agentStepLimit').value = Number(settings.agent_step_limit ?? 200);
  }
  // 插话直达：布尔偏好，缺省 false = 维持「入队 → 手动引导」两段式（与旧版行为一致）。
  if ($('#interjectDirectSend')) {
    $('#interjectDirectSend').checked = Boolean(settings.interject_direct_send);
  }
  // 思考回放限长同理：0 表示「关闭限长」，不能用 `|| 默认值` 回填。
  if ($('#reasoningReplayMaxChars')) {
    $('#reasoningReplayMaxChars').value = Number(settings.reasoning_replay_max_chars ?? 4000);
  }
  if ($('#reasoningReplayTurnChars')) {
    $('#reasoningReplayTurnChars').value = Number(settings.reasoning_replay_turn_chars ?? 16000);
  }
  // 图片编码记忆同上：0 = 关闭记忆，不能用 `|| 默认值` 回填。
  if ($('#imageEncodeCacheMb')) {
    $('#imageEncodeCacheMb').value = Number(settings.image_encode_cache_mb ?? 512);
  }
  // 新会话种子模板：留空 = 前端回退到内置默认（占位符说明见设置项下方小字）。
  if ($('#contextResetSeedTemplate')) {
    $('#contextResetSeedTemplate').value = String(settings.context_reset_seed_template || '');
  }
  if ($('#workspaceDir')) $('#workspaceDir').value = settings.workspace_dir === 'workspace' ? '' : (settings.workspace_dir || '');
  if ($('#resolvedWorkspaceDir')) $('#resolvedWorkspaceDir').textContent = state.bootstrap.resolved_workspace_dir || '-';
  const imaging = settings.imaging || {};
  if ($('#imageUploadOriginal')) $('#imageUploadOriginal').checked = Boolean(imaging.image_upload_original);
  if ($('#imageMaxPixels')) $('#imageMaxPixels').value = Number(imaging.image_max_pixels || 2000000);
  if ($('#thumbnailMaxPixels')) $('#thumbnailMaxPixels').value = Number(imaging.thumbnail_max_pixels || 500000);
  if ($('#autoCleanLimitMb')) $('#autoCleanLimitMb').value = Number(imaging.auto_clean_limit_mb ?? 256);
  if ($('#generatedCleanLimitMb')) $('#generatedCleanLimitMb').value = Number(imaging.generated_clean_limit_mb ?? 512);
  renderImageCompressRow();
  renderCacheSizes(state.bootstrap || {});
  renderProxySettings();
  renderWorkspaceControl();
  snapshotRuntimeBaseline();
}

/* ---------- 运行设置（改版）：默认值高亮 / 阈值刻度 / 未保存计数 ---------- */

// 「插话直达」是即时保存的行为开关，不进「保存参数」也不参与未保存计数。
const RUNTIME_IMMEDIATE_IDS = new Set(['interjectDirectSend']);

function runtimePanel() {
  return document.querySelector('[data-settings-panel="runtime"]');
}

// 当前表单快照：只用于「有没有未保存的修改」；「是否偏离默认值」看 data-rt-default。
function runtimeValues() {
  const panel = runtimePanel();
  const values = {};
  if (!panel) return values;
  panel.querySelectorAll('.rt-num input').forEach((input) => {
    if (!RUNTIME_IMMEDIATE_IDS.has(input.id)) values[input.id] = String(input.value ?? '').trim();
  });
  panel.querySelectorAll('input[type="checkbox"]').forEach((el) => {
    if (!RUNTIME_IMMEDIATE_IDS.has(el.id)) values[el.id] = Boolean(el.checked);
  });
  // 单选按「组」记一个键：换一次选项只算一处修改（逐个 radio 记会把一次切换数成两处）。
  const radioGroups = new Map();
  panel.querySelectorAll('input[type="radio"]').forEach((el) => {
    if (!RUNTIME_IMMEDIATE_IDS.has(el.id) && el.checked) radioGroups.set(el.name, el.value);
  });
  radioGroups.forEach((value, name) => { values[`radio:${name}`] = value; });
  panel.querySelectorAll('textarea').forEach((el) => { values[el.id] = el.value; });
  return values;
}

let runtimeBaseline = null;

// 回填完（或保存成功后）调用：把「已保存状态」记成基线，未保存计数归零。
// 必须先 sync（让分段单选 / 滑杆与真实取值对齐）再取快照，否则基线里记的是还没同步的旧状态。
export function snapshotRuntimeBaseline() {
  syncRuntimeUi();
  runtimeBaseline = runtimeValues();
  syncRuntimeUi();
}

export function syncRuntimeUi() {
  const panel = runtimePanel();
  if (!panel) return;

  // 数值：偏离默认值就高亮，并给出「恢复默认」。
  panel.querySelectorAll('.rt-num').forEach((wrap) => {
    const input = wrap.querySelector('input');
    if (!input) return;
    const changed = String(input.value ?? '').trim() !== String(wrap.dataset.rtDefault);
    wrap.classList.toggle('changed', changed);
    const reset = wrap.querySelector('[data-rt-reset]');
    if (reset) reset.hidden = !changed;
  });

  // 滑杆跟随数字框（数字框 → 滑杆方向；反向在 input 事件里先写回数字框）。
  panel.querySelectorAll('.rt-range').forEach((range) => {
    const input = document.getElementById(range.dataset.rtRange);
    if (input && String(range.value) !== String(input.value)) range.value = input.value;
  });

  // 自动整理：隐藏 select 是唯一取值来源（保存逻辑与守门都读它），分段单选只做镜像。
  // 反向（用户点单选 → 写回 select）在事件绑定里显式做，避免这里把「恢复默认」刚写好的值又覆盖回去。
  const modeSelect = panel.querySelector('#autoCompactionMode');
  if (modeSelect) {
    panel.querySelectorAll('input[name="autoCompactionModeUi"]').forEach((radio) => {
      radio.checked = radio.value === modeSelect.value;
    });
  }

  // 阈值刻度：提醒线与整理线。
  const warn = panel.querySelector('#contextWarningPercent');
  const act = panel.querySelector('#autoCompactionThreshold');
  const markWarn = panel.querySelector('#rtMarkWarn');
  const markAct = panel.querySelector('#rtMarkAct');
  if (warn && markWarn) {
    markWarn.style.left = `${Math.min(100, Math.max(0, Number(warn.value) || 0))}%`;
    const legend = panel.querySelector('#rtLegendWarn');
    if (legend) legend.textContent = `${warn.value || 0}%`;
  }
  if (act && markAct) {
    markAct.style.left = `${Math.min(100, Math.max(0, Number(act.value) || 0))}%`;
    const legend = panel.querySelector('#rtLegendAct');
    if (legend) legend.textContent = `${act.value || 0}%`;
  }

  // 吸底保存条：与基线比对，给出未保存项数。
  const stateEl = panel.querySelector('#rtDirtyState');
  const saveBtn = panel.querySelector('#saveRuntime');
  const resetAll = panel.querySelector('#rtResetAll');
  if (!stateEl) return;
  const current = runtimeValues();
  let dirty = 0;
  if (runtimeBaseline) {
    Object.keys(current).forEach((key) => {
      if (current[key] !== runtimeBaseline[key]) dirty += 1;
    });
  }
  stateEl.innerHTML = dirty
    ? `已修改 <b>${dirty}</b> 项，保存后立即生效`
    : '未修改';
  if (saveBtn) saveBtn.disabled = !dirty;
  // 「全部恢复默认」不只看未保存改动：已保存成非默认值的字段同样要能一键回默认，
  // 否则用户改乱了只能先随便改一下才看得到这个按钮。
  if (resetAll) {
    // 种子模板是用户自己写的内容，不参与「是否偏离默认」的判定，也不会被恢复默认清掉。
    const nonDefault = panel.querySelectorAll('.rt-num.changed').length > 0
      || panel.querySelector('#autoCompactionMode')?.value !== 'auto'
      || !panel.querySelector('#proxySystem')?.checked
      || Boolean(panel.querySelector('#imageUploadOriginal')?.checked);
    resetAll.disabled = !(dirty || nonDefault);
  }
}

// 单个字段恢复默认值。
export function resetRuntimeField(input) {
  const wrap = input?.closest('.rt-num');
  if (!wrap) return;
  input.value = wrap.dataset.rtDefault;
  syncRuntimeUi();
}

// 全部恢复默认（不自动保存，仍需点「保存参数」）。
export function resetRuntimeDefaults() {
  const panel = runtimePanel();
  if (!panel) return;
  panel.querySelectorAll('.rt-num input').forEach((input) => {
    const wrap = input.closest('.rt-num');
    if (wrap) input.value = wrap.dataset.rtDefault;
  });
  const modeSelect = panel.querySelector('#autoCompactionMode');
  if (modeSelect) modeSelect.value = 'auto';
  const system = panel.querySelector('#proxySystem');
  if (system) system.checked = true;
  const original = panel.querySelector('#imageUploadOriginal');
  if (original) original.checked = false;
  // 种子模板不动：那是用户写的内容，「恢复默认」只回参数，不清正文。
  renderProxyRows();
  renderImageCompressRow();
  syncRuntimeUi();
}

// ---- Skill 大小上限（设置 → Skills 管理）----

// 回显「Skill 大小上限」输入框并刷新导入对话框的上限文案。
// 0 有意义（= 内置默认），不能用 `|| 默认值` 回填，必须原样回显。
export function populateSkillSizeSetting() {
  const settings = state.bootstrap?.settings || {};
  if ($('#skillMaxSize')) $('#skillMaxSize').value = Number(settings.skill_max_size_mb ?? 0);
  renderSkillSizeLimits();
}

// 导入对话框副标题与预检共用的生效上限（服务端 skill_size_limits 下发的口径，前端不推算）。
export function skillSizeLimits() {
  return state.bootstrap?.settings?.skill_size_limits || null;
}

export function renderSkillSizeLimits() {
  const limits = skillSizeLimits();
  const hint = $('#skillImportLimitHint');
  if (hint) {
    hint.textContent = limits
      ? `（当前上限：压缩包 ${limits.zip_mb} MB / 文件夹 ${limits.folder_mb} MB，可在 设置 → Skills 管理 调整）`
      : '';
  }
}

// 保存「Skill 大小上限」：POST /api/settings 单项提交，以服务端回声为准
// （回声里带 skill_size_limits 生效值时整体替换，保证文案与后端口径一致）。
export async function saveSkillMaxSize() {
  const input = $('#skillMaxSize');
  const resultEl = $('#skillMaxSizeResult');
  if (!input) return;
  const raw = String(input.value ?? '').trim();
  const value = raw === '' ? 0 : Number(raw);
  try {
    const result = await api('/api/settings', { method: 'POST', body: { skill_max_size_mb: value } });
    const saved = result?.settings?.skill_max_size_mb;
    const applied = typeof saved === 'number' ? saved : value;
    if (state.bootstrap?.settings) {
      state.bootstrap.settings.skill_max_size_mb = applied;
      if (result?.settings?.skill_size_limits) {
        state.bootstrap.settings.skill_size_limits = result.settings.skill_size_limits;
      }
    }
    if ($('#skillMaxSize')) $('#skillMaxSize').value = applied;
    renderSkillSizeLimits();
    if (resultEl) {
      resultEl.textContent = applied > 0
        ? `已保存：所有 Skill 安装链路上限 ${applied} MB`
        : '已保存：使用内置默认上限（zip 包 80 MB / 文件夹 300 MB / 解压后 500 MB / AI 帮装 50 MB）';
    }
    toast('Skill 大小上限已保存');
  } catch (error) {
    if (resultEl) resultEl.textContent = `保存失败：${error.message}`;
    toast(`保存失败：${error.message}`);
  }
}

/**
 * 「插话直达」开关：即时生效（与「侧栏分组与排序」同款——POST /api/settings 单项提交，
 * 服务端 settings 是唯一事实来源，不自造 localStorage 影子副本）。
 *
 * checkbox 已经由用户点成新值，写失败必须**回滚**：否则界面显示「已开启」而服务端仍是
 * 关闭，下一轮插话照样排队等引导，用户只会以为开关失灵（「看着开了其实没开」最难查）。
 */
export async function saveInterjectDirectSend(enabled) {
  const value = Boolean(enabled);
  try {
    const result = await api('/api/settings', { method: 'POST', body: { interject_direct_send: value } });
    // 以服务端回声为准（拿不到回声的只有一个可能：对端是不含该键的旧版，退回本次意图值）。
    const saved = result?.settings?.interject_direct_send;
    const applied = typeof saved === 'boolean' ? saved : value;
    if (state.bootstrap?.settings) state.bootstrap.settings.interject_direct_send = applied;
    if ($('#interjectDirectSend')) $('#interjectDirectSend').checked = applied;
    toast(applied ? '插话将直达 AI：下一步即生效' : '插话将先进队列，等你点「引导」');
    return applied;
  } catch (error) {
    if ($('#interjectDirectSend')) $('#interjectDirectSend').checked = !value;
    toast(`保存失败：${error.message}`);
    return !value;
  }
}

/**
 * 完成提示音 / 托盘完成卡片：即时生效（与「插话直达」同款——POST /api/settings 单项提交，
 * checkbox 已经由用户点成新值，写失败必须回滚；服务端 settings 是唯一事实来源）。
 * 通过 saveAppearance 提交该字段。失败回滚和并发合并由同一保存队列负责。
 */
export async function saveDoneSound(enabled) {
  const value = Boolean(enabled);
  try {
    await saveAppearance({ done_sound: value });
    if (state.appearance.done_sound === value) toast(value ? '完成提示音已开启' : '完成提示音已关闭');
  } catch (error) {
    toast(`保存失败：${error.message}`);
  }
  syncAppearanceControls();
  return state.appearance.done_sound;
}

export async function saveDoneSoundVolume(percent) {
  const raw = Number(percent);
  const value = Number.isFinite(raw) ? Math.min(100, Math.max(0, Math.round(raw))) : 60;
  try {
    await saveAppearance({ done_sound_volume: value });
  } catch (error) {
    toast(`保存失败：${error.message}`);
  }
  syncAppearanceControls();
  return state.appearance.done_sound_volume;
}

export async function saveTrayDoneToast(enabled) {
  const value = Boolean(enabled);
  try {
    await saveAppearance({ tray_done_toast: value });
    if (state.appearance.tray_done_toast === value) toast(value ? '托盘完成卡片已开启' : '托盘完成卡片已关闭');
  } catch (error) {
    toast(`保存失败：${error.message}`);
  }
  syncAppearanceControls();
  return state.appearance.tray_done_toast;
}

/** 「试听」：无视开关直接播一声当前音量的提示音（挑音量时不用先开开关）。 */
export function previewDoneSound() {
  playDoneSound(Number(state.appearance?.done_sound_volume) || 60, { force: true });
}

/* ---------- 网络代理（出站请求） ---------- */
export function proxyStateFromConfig(proxy) {
  if (!proxy) return { mode: 'system', url: '' };
  const url = String(proxy.url || '').trim();
  if (url) return { mode: 'manual', url };
  if (!proxy.enabled) return { mode: 'direct', url: '' };
  // 开启代理但未填地址：按 use_system_fallback 决定跟随系统代理或直连。
  return proxy.use_system_fallback === false ? { mode: 'direct', url: '' } : { mode: 'system', url: '' };
}

export function renderProxySettings() {
  const settings = state.bootstrap.settings || {};
  const st = proxyStateFromConfig(settings.proxy);
  if ($('#proxySystem')) $('#proxySystem').checked = st.mode === 'system';
  if ($('#proxyDirect')) $('#proxyDirect').checked = st.mode === 'direct';
  if ($('#proxyManual')) $('#proxyManual').checked = st.mode === 'manual';
  if ($('#proxyUrl')) $('#proxyUrl').value = st.url || '';
  renderProxyRows();
  renderProxyStateHint(null);
}

export function renderProxyRows() {
  const row = $('#proxyManualRow');
  if (row) row.hidden = !Boolean($('#proxyManual')?.checked);
}

export function renderProxyStateHint(result) {
  const hint = $('#proxyStateHint');
  if (!hint) return;
  const stateInfo = (result && result.proxy_state) || state.bootstrap?.proxy_state || null;
  if (stateInfo && stateInfo.note) {
    hint.textContent = `当前生效：${stateInfo.note}`;
    return;
  }
  const hasProxy = Boolean((state.bootstrap.settings || {}).proxy);
  hint.textContent = hasProxy
    ? ''
    : '尚未保存过代理开关：外部请求默认跟随系统代理；保存下方选择后立即生效。';
}

export function renderImageCompressRow() {
  const row = $('#imageCompressRow');
  if (row) row.hidden = Boolean($('#imageUploadOriginal')?.checked);
}

export function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (!value) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let n = value;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(n >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

/* 缓存字节数按 scope 分开显示（uploads / generated），另给一行合计。
   `payload` 来自 /api/bootstrap、/api/settings 或 /api/imaging/stats，三处字段同名；
   只有 /api/imaging/stats 会带 `cache_clean`（最近一次清理的如实回报）。 */
export function renderCacheSizes(payload) {
  const data = payload || {};
  const uploads = Number(data.uploads_cache_bytes || 0);
  const generated = Number(data.generated_cache_bytes || 0);
  const total = data.image_cache_bytes !== undefined
    ? Number(data.image_cache_bytes || 0)
    : uploads + generated;
  state.bootstrap.image_cache_bytes = total;
  if ($('#uploadsCacheSize')) $('#uploadsCacheSize').textContent = formatBytes(uploads);
  if ($('#generatedCacheSize')) $('#generatedCacheSize').textContent = formatBytes(generated);
  if ($('#imageCacheSize')) $('#imageCacheSize').textContent = formatBytes(total);
  renderCacheCleanHints(data.cache_clean);
}

/* 每个 scope 的「被引用而无法释放」提示：只在真跑过清理之后才有值
   （后端刻意不做"打开设置页就全表扫一遍"的昂贵动作）。
   按计划 F 的口径：**被引用部分 > 该目录阈值**时才提示，并给出可操作的出路
   （需删除对应会话才能腾出）——否则"点了清理却没腾出多少空间"会被当成按钮坏了。 */
export function renderCacheCleanHints(reports) {
  const map = reports || {};
  const imaging = (state.bootstrap && state.bootstrap.settings
    && state.bootstrap.settings.imaging) || {};
  const limitMb = {
    uploads: Number(imaging.auto_clean_limit_mb ?? 256),
    generated: Number(imaging.generated_clean_limit_mb ?? 512),
  };
  [['uploads', '#uploadsCacheHint'], ['generated', '#generatedCacheHint']].forEach(([scope, selector]) => {
    const el = $(selector);
    if (!el) return;
    const report = map[scope] || {};
    const parts = [];
    const referenced = Number(report.referenced_bytes || 0);
    // 被引用部分超过该目录阈值：自动清理永远到不了目标，如实说清并给出出路。
    if (referenced > 0 && referenced > Number(limitMb[scope] || 0) * 1024 * 1024) {
      parts.push(`其中 ${formatBytes(referenced)} 被历史消息引用，自动清理无法释放；需删除对应会话才能腾出`);
    }
    if (report.unreachable) parts.push('清理后仍超过阈值（可释放的都已清理）');
    if (report.error) parts.push(`上次清理失败：${report.error}`);
    el.textContent = parts.length ? `（${parts.join('；')}）` : '';
  });
}

export async function refreshImageCacheSize() {
  try {
    const result = await api('/api/imaging/stats');
    renderCacheSizes(result);
  } catch (_) { /* 打开设置页时统计失败不打扰用户 */ }
}

/* 手动清理缓存：`scope` 为 'uploads' / 'generated'（空串 = 两者都清，兼容旧调用）。
   两个按钮各自传自己的 scope，互不牵连。 */
export async function cleanImageCache(scope = '') {
  const btn = scope === 'generated' ? $('#cleanGeneratedCache') : $('#cleanUploadsCache');
  if (!btn) return;
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = '清理中…';
  try {
    const result = await api('/api/imaging/clean', { method: 'POST', body: { scope } });
    if (result.busy) {
      // 后台清理正占着进程内锁：如实说"稍后再试"，绝不显示误导性的完成提示。
      toast(result.message || '正在清理，请稍后再试');
      return;
    }
    await refreshImageCacheSize();
    // 如实报账：删了多少 / 释放多少 / **保留了多少仍在用的**。
    // 后端会保护被消息、快照、聊天背景图引用的文件，所以"点了清理却没删多少"是正常结果，
    // 必须说明原因——否则会被当成按钮坏了（用户报障：清缓存把自己设的背景图清没了）。
    const removed = Number(result.removed || 0);
    const freed = Number(result.freed || 0);
    const keptReferenced = Number(result.skipped_referenced || 0);
    const keptRecent = Number(result.skipped_recent || 0);
    if (removed === 0) {
      const reasons = [];
      if (keptReferenced) reasons.push(`${keptReferenced} 个仍在使用（背景图 / 历史消息引用）`);
      if (keptRecent) reasons.push(`${keptRecent} 个是最近刚用的`);
      toast(reasons.length
        ? `没有可清理的缓存文件：${reasons.join('、')}，已自动保留`
        : '没有可清理的缓存文件');
    } else {
      const kept = [];
      if (keptReferenced) kept.push(`${keptReferenced} 个仍在用的文件`);
      if (keptRecent) kept.push(`${keptRecent} 个最近用过的文件`);
      toast(`已清理 ${formatBytes(freed)}（删除 ${removed} 个文件）`
        + (kept.length ? `，另保留 ${kept.join('、')}` : ''));
    }
  } catch (error) {
    toast(`清理失败：${error.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
}

/* ---------- 用量统计 · 分析视图 ---------- */
// token 千分位；0 归一为 "0"。
function usageNumber(value) {
  // tokens 人类可读：K/M/B 三档英文缩写（1 位小数去尾零），<1000 原样；
  // 表格单元格用 usageNumCell() 的 title 保留千分位精确值，悬停可查。
  const n = Number(value || 0);
  const abs = Math.abs(n);
  const compact = (scaled, unit) => `${scaled.toFixed(1).replace(/\.0$/, '')}${unit}`;
  if (abs >= 1e9) return compact(n / 1e9, 'B');
  if (abs >= 1e6) return compact(n / 1e6, 'M');
  if (abs >= 1e3) return compact(n / 1e3, 'K');
  return n.toLocaleString();
}

function usageNumCell(value) {
  const n = Number(value || 0);
  return `<td title="${n.toLocaleString()}">${usageNumber(n)}</td>`;
}

// 费用展示：小金额保留更多位（百万 token 级的单价常产出 0.000x），大金额收敛到 4 位。
function usageCostLabel(cost) {
  if (!cost || typeof cost !== 'object') return '';
  const amount = Number(cost.amount || 0);
  const text = amount > 0 && amount < 0.01 ? amount.toFixed(6).replace(/0+$/, '').replace(/\.$/, '') : amount.toFixed(4).replace(/0+$/, '').replace(/\.$/, '');
  return `${cost.currency || '¥'}${text}`;
}

// 多币种合计（KPI 卡 / 明细表 / 图表 tooltip 共用）：同一数组里按币种分行，不混加。
function usageCostsLabel(costs) {
  if (!Array.isArray(costs) || !costs.length) return '';
  return costs.map((item) => usageCostLabel(item)).join(' + ');
}

// 图表画费用时的折算口径：多币种不混加，但一张图只有一个 y 轴——$ 按 7.2 折算
// 进柱高，tooltip 与明细表仍按币种分列原值。汇率是展示近似值，不参与台账。
const USAGE_USD_TO_CNY = 7.2;
// 系列色板（亮暗主题都保持可读的中饱和色）：模型维度按排名取色；供应商维度
// 优先按 provider_id 映射（老朋友固定色），陌生的 id 哈希取色兜底。
const USAGE_SERIES_COLORS = ['#12A594', '#E8930C', '#3E8FE0', '#DC4A8C', '#5AA66F', '#8A93B2', '#C77E3A', '#7C5CFF'];
const USAGE_PROVIDER_COLORS = { te: '#7C5CFF', moda: '#12A594', deepseek: '#3E8FE0', mimo: '#8A93B2', openai: '#E8930C' };
const USAGE_OTHER_COLOR = '#C3C8D9';
// 分布图 / 趋势图的系列数上限：超出折成「其他」，图例不至于爆掉。
const USAGE_TOP_SERIES = 5;
// 桑基右列（模型节点）上限：再多就挤成一团，失去分流图的意义。
const USAGE_SANKEY_MAX_MODELS = 9;

// 四项默认偏好与后端 settings.usage_dash 的枚举口径一一对应（config.py
// USAGE_DASH_PREF_*）；自定义时间窗是会话态，永不落库。
const USAGE_PREF_DEFAULTS = { range: '1', gran: 'hour', chart: 'bar', metric: 'cost' };
const USAGE_PREF_KEYS = {
  range: ['today', '1', '7', '14', '29'],
  gran: ['hour', 'day'],
  chart: ['bar', 'area'],
  metric: ['cost', 'tokens'],
};

// 消耗划分维度：'model'（一序列一模型）| 'provider'（一序列一 API 供应商）。
let usageDim = 'model';
// 四项偏好（服务端 settings.usage_dash 的镜像；usageSyncPrefs 负责覆盖）。
let usagePrefs = { ...USAGE_PREF_DEFAULTS };
// 会话态窗口：range/custom 来自工具行与筛选弹窗；custom 为 null 表示快选。
let usageCustom = null;
// 图例隐藏集：跨维度保留（旧 key 在新系列里不命中即自然失效）。
let usageHidden = new Set();
// 最近一次 /api/usage/stats 响应（窗口切换重新请求；维度/图例切换纯重绘）。
let usageStatsCache = null;
// 服务端偏好是否已同步进 usagePrefs（每次进入用量页重同步 = 回到保存的默认视图）。
let usagePrefsSynced = false;

function normalizeUsagePrefs(raw = {}) {
  const source = raw && typeof raw === 'object' ? raw : {};
  const pick = (key) => (USAGE_PREF_KEYS[key].includes(source[key]) ? source[key] : USAGE_PREF_DEFAULTS[key]);
  return { range: pick('range'), gran: pick('gran'), chart: pick('chart'), metric: pick('metric') };
}

// 进入用量页时同步服务端偏好（与「侧栏分组与排序」同款：服务端是唯一事实来源）。
function usageSyncPrefs() {
  usagePrefs = normalizeUsagePrefs(state.bootstrap?.settings?.usage_dash);
  usagePrefsSynced = true;
}

// 当前窗口的毫秒区间与标签。today / 快选 N 天走 days 参数；custom 走 since/until。
// 返回的 start 已对齐桶边界（hour 对齐整点、day 对齐当地零点）——前端桶序列以
// 它为准，服务端 since 只用来圈数据，两边差几分钟不影响归桶。
function usageWindowBounds() {
  const gran = usagePrefs.gran;
  const size = gran === 'hour' ? 3_600_000 : 86_400_000;
  const align = (ms) => {
    if (gran === 'day') {
      const d = new Date(ms);
      d.setHours(0, 0, 0, 0);
      return d.getTime();
    }
    return Math.floor(ms / size) * size;
  };
  const now = Date.now();
  if (usagePrefs.range === 'custom' && usageCustom) {
    return { start: align(usageCustom.startMs), end: usageCustom.endMs, label: '自定义' };
  }
  if (usagePrefs.range === 'today') {
    const d = new Date();
    d.setHours(0, 0, 0, 0);
    return { start: d.getTime(), end: now, label: '今天' };
  }
  const days = Number(usagePrefs.range) || 1;
  return { start: align(now - days * 86_400_000), end: now, label: `最近 ${days} 天` };
}

// 连续桶序列：分析图的时间轴必须补齐没有数据的桶（否则图形稀疏难读）。
// 返回 [{ key, short, full }]，key 与后端 strftime 桶键逐字对齐。
function usageBucketSeries(start, end) {
  const hour = usagePrefs.gran === 'hour';
  const size = hour ? 3_600_000 : 86_400_000;
  const p2 = (n) => String(n).padStart(2, '0');
  const buckets = [];
  for (let t = start; t < end; t += size) {
    const d = new Date(t);
    const day = `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
    if (hour) {
      const key = `${day} ${p2(d.getHours())}:00`;
      buckets.push({ key, short: `${p2(d.getHours())}:00`, full: `${d.getMonth() + 1}月${d.getDate()}日 ${p2(d.getHours())}:00` });
    } else {
      buckets.push({ key: day, short: `${p2(d.getMonth() + 1)}-${p2(d.getDate())}`, full: `${d.getMonth() + 1}月${d.getDate()}日` });
    }
  }
  return buckets;
}

// 把「桶×模型」行（cache.by_bucket）聚合成图表数据：
// buckets（桶→系列→cell）+ series（窗口总量 Top N + 其他）。维度切换纯前端重算。
function usageAggregate() {
  const { start, end } = usageWindowBounds();
  const buckets = usageBucketSeries(start, end);
  const byKey = new Map(buckets.map((b) => [b.key, b]));
  const byProvider = usageDim === 'provider';
  // 窗口内各系列的 token 总量（排 Top N 用）。
  const totals = new Map();
  const cells = new Map(); // 桶键 → Map(系列 key → cell)
  for (const row of Array.isArray(usageStatsCache?.by_bucket) ? usageStatsCache.by_bucket : []) {
    if (!byKey.has(row.day)) continue;
    const key = String(row.model_key || '');
    const seriesKey = byProvider ? key.split(':', 2)[1] || key || '?' : key;
    const tokens = Number(row.total_tokens || 0);
    totals.set(seriesKey, (totals.get(seriesKey) || 0) + tokens);
    if (!cells.has(row.day)) cells.set(row.day, new Map());
    const bucketCells = cells.get(row.day);
    const cell = bucketCells.get(seriesKey) || { turns: 0, requests: 0, input_tokens: 0, cached_tokens: 0, output_tokens: 0, costs: {} };
    for (const name of ('turns requests input_tokens cached_tokens output_tokens').split(' ')) {
      cell[name] += Number(row[name] || 0);
    }
    if (row.cost && typeof row.cost === 'object' && Number(row.cost.amount)) {
      const cur = row.cost.currency || '¥';
      cell.costs[cur] = (cell.costs[cur] || 0) + Number(row.cost.amount);
    }
    bucketCells.set(seriesKey, cell);
  }
  const ranked = [...totals.entries()].sort((a, b) => b[1] - a[1]);
  const topKeys = new Set(ranked.slice(0, USAGE_TOP_SERIES).map(([k]) => k));
  const nameOf = (key) => {
    if (byProvider) {
      const row = (usageStatsCache?.by_bucket || []).find((r) => String(r.model_key || '').split(':', 2)[1] === key);
      return row?.provider_name || key;
    }
    const row = (usageStatsCache?.by_bucket || []).find((r) => String(r.model_key || '') === key);
    return row?.model_name || key;
  };
  const colorOf = (key, index) => {
    if (byProvider) return USAGE_PROVIDER_COLORS[key] || USAGE_SERIES_COLORS[index % USAGE_SERIES_COLORS.length];
    return USAGE_SERIES_COLORS[index % USAGE_SERIES_COLORS.length];
  };
  const series = ranked
    .filter(([k]) => topKeys.has(k))
    .map(([k], index) => ({ key: k, name: nameOf(k), color: colorOf(k, index) }));
  if (ranked.length > USAGE_TOP_SERIES) series.push({ key: '__other__', name: '其他', color: USAGE_OTHER_COLOR });
  // hidden 集里的旧维度 key 不影响新系列；渲染时 off 态按 key 命中。
  return { buckets, cells, series, start, end };
}

function usageFoldCell(cell) {
  if (!cell) return null;
  return {
    ...cell,
    total_tokens: cell.input_tokens + cell.output_tokens,
  };
}

// 桶内折算费用（画图口径：$ 折 ¥，见 USAGE_USD_TO_CNY 注释）。
function usageCellCostValue(costs) {
  let sum = 0;
  for (const [currency, amount] of Object.entries(costs || {})) {
    sum += Number(amount || 0) * (currency === '$' ? USAGE_USD_TO_CNY : 1);
  }
  return sum;
}

// 当前主请求：today/快选走 days，自定义走 since/until（成对，服务端校验）。
export async function loadUsageStats() {
  if (!$('#usageKpiCalls')) return;
  if (!usagePrefsSynced) usageSyncPrefs();
  const { start, end } = usageWindowBounds();
  try {
    let stats;
    if (usagePrefs.range === 'custom' && usageCustom) {
      stats = await api(`/api/usage/stats?since=${encodeURIComponent(usageCustom.startMs)}&until=${encodeURIComponent(usageCustom.endMs)}&bucket=${usagePrefs.gran}`);
    } else if (usagePrefs.range === 'today') {
      // 今天 = 服务端按 days=1 圈数据，前端桶序列只收零点之后的桶。
      stats = await api(`/api/usage/stats?days=1&bucket=${usagePrefs.gran}`);
    } else {
      stats = await api(`/api/usage/stats?days=${Number(usagePrefs.range) || 1}&bucket=${usagePrefs.gran}`);
    }
    usageStatsCache = stats;
    usageRenderAll({ start, end });
  } catch (error) {
    toast(`用量统计加载失败：${error.message}`);
  }
}

/* ═══════════ 手绘 SVG 图表（零依赖；颜色消费语义变量，dark 自动适配） ═══════════ */
const USAGE_SVG_NS = 'http://www.w3.org/2000/svg';

function usageSvgEl(tag, attrs = {}) {
  const node = document.createElementNS(USAGE_SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

// Catmull-Rom → Bezier 平滑折线（预览同款算法）。
function usageSmoothPath(pts) {
  if (pts.length < 2) return '';
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(0, i - 1)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(pts.length - 1, i + 2)];
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    d += `C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${p2[0]},${p2[1]}`;
  }
  return d;
}

// tooltip 节点：必须挂在模态 dialog（top layer）内部——body 上的 fixed 浮层会被
// 设置弹窗盖住（index.html 快捷提示词面板同款教训）。惰性创建，只挂一次。
function usageTooltipEl() {
  const host = $('#settingsDialog') || document.body;
  let tip = host.querySelector('.usage-tooltip');
  if (!tip) {
    tip = document.createElement('div');
    tip.className = 'usage-tooltip';
    host.appendChild(tip);
  }
  return tip;
}

function usageShowTooltip(html, x, y) {
  const tip = usageTooltipEl();
  tip.innerHTML = html;
  tip.style.display = 'block';
  const rect = tip.getBoundingClientRect();
  // 防出屏：右缘放不下翻到指针左侧；下缘放不下翻上去。用 innerHeight/innerWidth
  // 兜底（tooltip 是短命的悬浮物，不需要按可视视口精确约束）。
  let left = x + 14;
  let top = y + 12;
  if (left + rect.width > window.innerWidth - 8) left = x - rect.width - 12;
  if (top + rect.height > window.innerHeight - 8) top = y - rect.height - 10;
  tip.style.left = `${Math.max(8, left)}px`;
  tip.style.top = `${Math.max(8, top)}px`;
}

function usageHideTooltip() {
  const tip = ($('#settingsDialog') || document.body).querySelector('.usage-tooltip');
  if (tip) tip.style.display = 'none';
}

function usageFmtTok(n) {
  n = Number(n || 0);
  if (n >= 1e8) return `${(n / 1e8).toFixed(2)} 亿`;
  if (n >= 1e4) return `${(n / 1e4).toFixed(1)} 万`;
  return usageNumber(n);
}

function usageFmtCosts(costs, { short = false } = {}) {
  const parts = Object.entries(costs || {})
    .filter(([, v]) => Number(v) > 0.0001)
    .map(([c, v]) => `${c}${v.toFixed(short ? 0 : 2)}`);
  return parts.length ? parts.join(' + ') : '—';
}

function usageRenderLegend(containerId, series) {
  const box = $(`#${containerId}`);
  if (!box) return;
  box.innerHTML = '';
  for (const s of series) {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = `usage-legend-item${usageHidden.has(s.key) ? ' off' : ''}`;
    item.title = '点击显示 / 隐藏该系列';
    item.innerHTML = `<span class="usage-legend-dot" style="background:${s.color}"></span>${escapeHtml(s.name)}`;
    item.addEventListener('click', () => {
      if (usageHidden.has(s.key)) usageHidden.delete(s.key);
      else usageHidden.add(s.key);
      usageRenderAll();
    });
    box.appendChild(item);
  }
}

// 空窗口占位：没有数据的图不画空轴，给一行居中说明。
function usageEmptySvg(width, height, text) {
  const svg = usageSvgEl('svg', { viewBox: `0 0 ${width} ${height}` });
  const t = usageSvgEl('text', { x: width / 2, y: height / 2, 'text-anchor': 'middle', 'font-size': 13, fill: 'var(--muted)' });
  t.textContent = text;
  svg.appendChild(t);
  return svg;
}

/* 消耗分布：堆叠柱状 / 半透明面积（指标可切 花费 | Token）。 */
function usageRenderDist(agg) {
  const box = $('#usageDistBox');
  if (!box) return;
  box.innerHTML = '';
  const W = 1000;
  const H = 260;
  const padL = 46;
  const padR = 10;
  const padT = 12;
  const padB = 26;
  const iw = W - padL - padR;
  const ih = H - padT - padB;
  const { buckets, cells, series } = agg;
  const metric = usagePrefs.metric;
  const visible = series.filter((s) => !usageHidden.has(s.key));
  const valueOf = (cell) => {
    if (!cell) return 0;
    if (metric === 'tokens') return cell.input_tokens + cell.output_tokens;
    return usageCellCostValue(cell.costs);
  };
  const bucketTotal = (bucket) => {
    const bucketCells = cells.get(bucket.key);
    if (!bucketCells) return 0;
    let sum = 0;
    for (const cell of bucketCells.values()) sum += valueOf(cell);
    return sum;
  };
  const maxV = Math.max(1e-9, ...buckets.map(bucketTotal));
  const svg = usageSvgEl('svg', { viewBox: `0 0 ${W} ${H}` });
  for (let i = 0; i <= 4; i++) {
    const v = (maxV * i) / 4;
    const y = padT + ih - (ih * i) / 4;
    svg.appendChild(usageSvgEl('line', { x1: padL, y1: y, x2: W - padR, y2: y, stroke: 'var(--line)', 'stroke-width': 1 }));
    const t = usageSvgEl('text', { x: padL - 7, y: y + 4, 'text-anchor': 'end', 'font-size': 10.5, fill: 'var(--muted)' });
    t.textContent = metric === 'tokens' ? usageFmtTok(v) : `¥${v.toFixed(v >= 100 ? 0 : v >= 1 ? 1 : 2)}`;
    svg.appendChild(t);
  }
  const n = buckets.length;
  const step = iw / Math.max(1, n);
  const barW = Math.max(2, Math.min(26, step * 0.62));
  const labelEvery = Math.max(1, Math.ceil(n / 12));
  buckets.forEach((bucket, i) => {
    const cx = padL + step * (i + 0.5);
    if (i % labelEvery === 0) {
      const t = usageSvgEl('text', { x: cx, y: H - 8, 'text-anchor': 'middle', 'font-size': 10, fill: 'var(--muted)' });
      t.textContent = bucket.short;
      svg.appendChild(t);
    }
    if (usagePrefs.chart === 'bar') {
      const bucketCells = cells.get(bucket.key);
      if (!bucketCells) return;
      let acc = 0;
      for (const s of visible) {
        const v = valueOf(bucketCells.get(s.key));
        if (!v) continue;
        const hVal = (v / maxV) * ih;
        svg.appendChild(usageSvgEl('rect', {
          x: cx - barW / 2, y: padT + ih - acc - hVal, width: barW, height: Math.max(hVal, 0.5),
          fill: s.color, rx: Math.min(2.5, barW / 4), opacity: 0.92,
        }));
        acc += hVal;
      }
    }
  });
  if (usagePrefs.chart === 'area') {
    // 面积图：系列间独立归一、半透明重叠（不堆叠），贴近「趋势叠加」的读法。
    for (const s of [...visible].reverse()) {
      const pts = buckets.map((bucket, i) => {
        const v = valueOf(cells.get(bucket.key)?.get(s.key)) / maxV;
        return [padL + step * (i + 0.5), padT + ih - v * ih];
      });
      const line = usageSmoothPath(pts);
      if (!line) continue;
      svg.appendChild(usageSvgEl('path', { d: `${line}L${pts[pts.length - 1][0]},${padT + ih}L${pts[0][0]},${padT + ih}Z`, fill: s.color, opacity: 0.16 }));
      svg.appendChild(usageSvgEl('path', { d: line, fill: 'none', stroke: s.color, 'stroke-width': 1.8 }));
    }
  }
  // 按桶的 hover 命中区（透明矩形；触摸设备跟随手指位置出 tooltip）。
  buckets.forEach((bucket, i) => {
    const hit = usageSvgEl('rect', { x: padL + step * i, y: padT, width: step, height: ih, fill: 'transparent' });
    hit.addEventListener('mousemove', (ev) => {
      const bucketCells = cells.get(bucket.key);
      const rows = visible.map((s) => {
        const cell = bucketCells?.get(s.key);
        if (!cell) return '';
        const val = metric === 'tokens' ? `${usageFmtTok(cell.input_tokens + cell.output_tokens)} tok` : usageFmtCosts(cell.costs);
        return `<div class="usage-tooltip-row"><span class="usage-legend-dot" style="background:${s.color}"></span><span class="usage-tt-name">${escapeHtml(s.name)}</span><span class="usage-tt-val">${val}</span></div>`;
      }).join('');
      const tot = bucketTotal(bucket);
      const totLabel = metric === 'tokens' ? `${usageFmtTok(tot)} token` : `¥${tot.toFixed(2)}`;
      usageShowTooltip(`<div class="usage-tooltip-title">${escapeHtml(bucket.full)}</div>${rows}<div class="usage-tooltip-muted">合计 ${totLabel}</div>`, ev.clientX, ev.clientY);
    });
    hit.addEventListener('mouseleave', usageHideTooltip);
    svg.appendChild(hit);
  });
  if (!visible.length || !n) {
    box.innerHTML = '';
    box.appendChild(usageEmptySvg(W, H, '暂无数据——开始对话后这里会出现图表。'));
  } else {
    box.appendChild(svg);
  }
  usageRenderLegend('usageDistLegend', series);
  const windowSum = buckets.reduce((s, b) => s + bucketTotal(b), 0);
  const sumEl = $('#usageDistSum');
  if (sumEl) sumEl.textContent = metric === 'tokens' ? `合计 ${usageFmtTok(windowSum)} token` : `合计 ¥${windowSum.toFixed(2)}（$ 按 ${USAGE_USD_TO_CNY} 折算画图，明细仍分币种）`;
}

/* 调用趋势：按系列的多序列平滑线（请求次数）。 */
function usageRenderTrend(agg) {
  const box = $('#usageTrendBox');
  if (!box) return;
  box.innerHTML = '';
  const W = 1000;
  const H = 230;
  const padL = 40;
  const padR = 10;
  const padT = 12;
  const padB = 24;
  const iw = W - padL - padR;
  const ih = H - padT - padB;
  const { buckets, cells, series } = agg;
  const visible = series.filter((s) => !usageHidden.has(s.key));
  const requestsOf = (bucket, key) => cells.get(bucket.key)?.get(key)?.requests || 0;
  const maxV = Math.max(1, ...buckets.map((b) => Math.max(0, ...visible.map((s) => requestsOf(b, s.key)))));
  const svg = usageSvgEl('svg', { viewBox: `0 0 ${W} ${H}` });
  for (let i = 0; i <= 3; i++) {
    const y = padT + ih - (ih * i) / 3;
    svg.appendChild(usageSvgEl('line', { x1: padL, y1: y, x2: W - padR, y2: y, stroke: 'var(--line)', 'stroke-width': 1 }));
    const t = usageSvgEl('text', { x: padL - 6, y: y + 4, 'text-anchor': 'end', 'font-size': 10.5, fill: 'var(--muted)' });
    t.textContent = String(Math.round((maxV * i) / 3));
    svg.appendChild(t);
  }
  const n = buckets.length;
  const step = iw / Math.max(1, n);
  const labelEvery = Math.max(1, Math.ceil(n / 12));
  buckets.forEach((b, i) => {
    if (i % labelEvery === 0) {
      const t = usageSvgEl('text', { x: padL + step * (i + 0.5), y: H - 6, 'text-anchor': 'middle', 'font-size': 10, fill: 'var(--muted)' });
      t.textContent = b.short;
      svg.appendChild(t);
    }
  });
  for (const s of visible) {
    const pts = buckets.map((b, i) => [padL + step * (i + 0.5), padT + ih - (requestsOf(b, s.key) / maxV) * ih]);
    const line = usageSmoothPath(pts);
    if (!line) continue;
    svg.appendChild(usageSvgEl('path', { d: `${line}L${pts[pts.length - 1][0]},${padT + ih}L${pts[0][0]},${padT + ih}Z`, fill: s.color, opacity: 0.08 }));
    svg.appendChild(usageSvgEl('path', { d: line, fill: 'none', stroke: s.color, 'stroke-width': 1.8 }));
  }
  buckets.forEach((bucket, i) => {
    const hit = usageSvgEl('rect', { x: padL + step * i, y: padT, width: step, height: ih, fill: 'transparent' });
    hit.addEventListener('mousemove', (ev) => {
      const rows = visible.map((s) => {
        const cell = cells.get(bucket.key)?.get(s.key);
        return `<div class="usage-tooltip-row"><span class="usage-legend-dot" style="background:${s.color}"></span><span class="usage-tt-name">${escapeHtml(s.name)}</span><span class="usage-tt-val">${usageNumber(cell?.requests || 0)} 次 · ${usageNumber(cell?.turns || 0)} 轮</span></div>`;
      }).join('');
      usageShowTooltip(`<div class="usage-tooltip-title">${escapeHtml(bucket.full)}</div>${rows}`, ev.clientX, ev.clientY);
    });
    hit.addEventListener('mouseleave', usageHideTooltip);
    svg.appendChild(hit);
  });
  if (!visible.length || !n) {
    box.innerHTML = '';
    box.appendChild(usageEmptySvg(W, H, '暂无数据。'));
  } else {
    box.appendChild(svg);
  }
  usageRenderLegend('usageTrendLegend', series);
  const calls = buckets.reduce((s, b) => s + [...(cells.get(b.key)?.values() || [])].reduce((s2, c) => s2 + c.requests, 0), 0);
  const sumEl = $('#usageTrendSum');
  if (sumEl) sumEl.textContent = `窗口内共 ${usageNumber(calls)} 次请求`;
}

/* API 供应商对比：横向条（多供应商是我们区别于单 API 后台的根本差异）。 */
function usageRenderProviders() {
  const box = $('#usageProvBox');
  if (!box) return;
  box.innerHTML = '';
  const rows = Array.isArray(usageStatsCache?.by_provider) ? usageStatsCache.by_provider : [];
  const W = 1000;
  const rowH = 40;
  const padL = 130;
  const padR = 160;
  if (!rows.length) {
    box.appendChild(usageEmptySvg(W, 80, '暂无数据。'));
    return;
  }
  const cnyOf = (row) => {
    let sum = 0;
    for (const item of row.costs || []) sum += Number(item.amount || 0) * (item.currency === '$' ? USAGE_USD_TO_CNY : 1);
    return sum;
  };
  const sorted = [...rows].sort((a, b) => cnyOf(b) - cnyOf(a));
  const maxCny = Math.max(1e-9, ...sorted.map(cnyOf));
  const H = sorted.length * rowH + 8;
  const svg = usageSvgEl('svg', { viewBox: `0 0 ${W} ${H}` });
  sorted.forEach((row, i) => {
    const y = i * rowH + 6;
    const providerId = String(row.provider_id || '');
    const color = USAGE_PROVIDER_COLORS[providerId] || USAGE_SERIES_COLORS[i % USAGE_SERIES_COLORS.length];
    const name = usageSvgEl('text', { x: padL - 10, y: y + 15, 'text-anchor': 'end', 'font-size': 12, fill: 'var(--text)' });
    name.textContent = `${row.provider_name || providerId || '未知供应商'}${row.priced ? '' : ' ·'}`;
    svg.appendChild(name);
    const bw = (W - padL - padR) * (cnyOf(row) / maxCny);
    svg.appendChild(usageSvgEl('rect', { x: padL, y: y + 4, width: Math.max(bw, 2), height: 16, rx: 4, fill: color, opacity: 0.85 }));
    const val = usageSvgEl('text', { x: padL + Math.max(bw, 2) + 8, y: y + 16, 'font-size': 11.5, fill: 'var(--text)', 'font-variant-numeric': 'tabular-nums' });
    val.textContent = `${usageCostsLabel(row.costs) || '未定价'} · ${usageFmtTok(row.total_tokens)} tok · ${usageNumber(row.requests)} 次`;
    svg.appendChild(val);
  });
  box.appendChild(svg);
  const unpriced = sorted.filter((row) => !row.priced);
  const hint = $('#usageUnpricedHint');
  if (hint) {
    hint.hidden = unpriced.length === 0;
    hint.textContent = unpriced.length
      ? `${usageNumber(Number(usageStatsCache?.totals?.unpriced_turns || 0))} 轮来自未设单价的供应商（${unpriced.map((row) => row.provider_name).join('、')}），未计入费用；点右上角「费用单价」补设后即可追溯。`
      : '';
  }
}

/* 缓存命中率：按当前维度的系列横向条（cached / input）。 */
function usageRenderCache(agg) {
  const box = $('#usageCacheBox');
  if (!box) return;
  box.innerHTML = '';
  const W = 1000;
  const rowH = 34;
  const padL = 150;
  const padR = 100;
  const byProvider = usageDim === 'provider';
  const acc = new Map();
  for (const row of Array.isArray(usageStatsCache?.by_bucket) ? usageStatsCache.by_bucket : []) {
    const key = String(row.model_key || '');
    const seriesKey = byProvider ? key.split(':', 2)[1] || key || '?' : key;
    const name = byProvider ? (row.provider_name || seriesKey) : (row.model_name || key);
    const item = acc.get(seriesKey) || { name, input_tokens: 0, cached_tokens: 0 };
    item.input_tokens += Number(row.input_tokens || 0);
    item.cached_tokens += Number(row.cached_tokens || 0);
    acc.set(seriesKey, item);
  }
  const rows = [...acc.values()]
    .map((item) => ({ ...item, rate: item.input_tokens ? item.cached_tokens / item.input_tokens : 0 }))
    .filter((item) => item.input_tokens > 0)
    .sort((a, b) => b.rate - a.rate);
  if (!rows.length) {
    box.appendChild(usageEmptySvg(W, 80, '暂无数据。'));
    return;
  }
  const H = rows.length * rowH + 8;
  const svg = usageSvgEl('svg', { viewBox: `0 0 ${W} ${H}` });
  const bw = W - padL - padR;
  rows.forEach((row, i) => {
    const y = i * rowH + 5;
    const name = usageSvgEl('text', { x: padL - 10, y: y + 14, 'text-anchor': 'end', 'font-size': 12, fill: 'var(--text)' });
    name.textContent = row.name;
    svg.appendChild(name);
    svg.appendChild(usageSvgEl('rect', { x: padL, y: y + 3, width: bw, height: 13, rx: 4, fill: 'var(--surface-2)' }));
    svg.appendChild(usageSvgEl('rect', { x: padL, y: y + 3, width: Math.max(bw * row.rate, 1), height: 13, rx: 4, fill: 'var(--success)', opacity: 0.8 }));
    const val = usageSvgEl('text', { x: padL + bw + 8, y: y + 14, 'font-size': 11.5, fill: 'var(--muted)', 'font-variant-numeric': 'tabular-nums' });
    val.textContent = `${(row.rate * 100).toFixed(1)}%（缓存 ${usageFmtTok(row.cached_tokens)}）`;
    svg.appendChild(val);
  });
  box.appendChild(svg);
}

/* 分流：供应商 → 模型 两层桑基（按 Token 量；hover 看单流占比）。 */
function usageRenderSankey() {
  const box = $('#usageSankeyBox');
  if (!box) return;
  box.innerHTML = '';
  const modelRows = Array.isArray(usageStatsCache?.by_model) ? usageStatsCache.by_model : [];
  if (!modelRows.length) {
    box.appendChild(usageEmptySvg(1000, 160, '暂无数据。'));
    return;
  }
  const flows = new Map(); // providerId → Map(modelKey → tokens)
  const provTot = new Map();
  const modelTot = new Map();
  const meta = new Map(); // modelKey → { name, providerId }
  for (const row of modelRows) {
    const key = String(row.model_key || '');
    const providerId = key.split(':', 2)[1] || key || '?';
    const tokens = Number(row.total_tokens || 0);
    if (!flows.has(providerId)) flows.set(providerId, new Map());
    flows.get(providerId).set(key, (flows.get(providerId).get(key) || 0) + tokens);
    provTot.set(providerId, (provTot.get(providerId) || 0) + tokens);
    modelTot.set(key, (modelTot.get(key) || 0) + tokens);
    meta.set(key, { name: row.model_name || key, providerId });
  }
  const provs = [...provTot.entries()].sort((a, b) => b[1] - a[1]);
  const models = [...modelTot.entries()].sort((a, b) => b[1] - a[1]).slice(0, USAGE_SANKEY_MAX_MODELS);
  const grand = [...provTot.values()].reduce((s, v) => s + v, 0) || 1;
  const W = 1000;
  const H = 300;
  const padL = 96;
  const padR = 110;
  const padT = 14;
  const padB = 14;
  const usableH = H - padT - padB;
  const gap = 14;
  const provHsum = usableH - gap * (provs.length - 1);
  const modelHsum = usableH - gap * (models.length - 1);
  const x0 = padL;
  const x1 = W - padR;
  const nodeW = 13;
  const svg = usageSvgEl('svg', { viewBox: `0 0 ${W} ${H}` });
  const provNameOf = (providerId) => {
    for (const row of modelRows) {
      if (String(row.model_key || '').split(':', 2)[1] === providerId) return row.provider_name || providerId;
    }
    return providerId;
  };
  const colorOf = (providerId) => USAGE_PROVIDER_COLORS[providerId] || USAGE_SERIES_COLORS[provs.findIndex(([pid]) => pid === providerId) % USAGE_SERIES_COLORS.length];
  let y = padT;
  const provGeo = new Map();
  for (const [providerId, tokens] of provs) {
    const h = Math.max(10, (provHsum * tokens) / grand);
    provGeo.set(providerId, { y0: y, h, tokens });
    svg.appendChild(usageSvgEl('rect', { x: x0 - nodeW, y, width: nodeW, height: h, rx: 3, fill: colorOf(providerId) }));
    const lbl = usageSvgEl('text', { x: x0 - nodeW - 7, y: y + h / 2 + 4, 'text-anchor': 'end', 'font-size': 11.5, fill: 'var(--text)' });
    lbl.textContent = provNameOf(providerId);
    svg.appendChild(lbl);
    const val = usageSvgEl('text', { x: x0 - nodeW - 7, y: y + h / 2 + 16, 'text-anchor': 'end', 'font-size': 10, fill: 'var(--muted)' });
    val.textContent = usageFmtTok(tokens);
    svg.appendChild(val);
    y += h + gap;
  }
  y = padT;
  const modelGeo = new Map();
  for (const [modelKey, tokens] of models) {
    const info = meta.get(modelKey);
    const h = Math.max(8, (modelHsum * tokens) / grand);
    modelGeo.set(modelKey, { y0: y, h, tokens });
    svg.appendChild(usageSvgEl('rect', { x: x1, y, width: nodeW, height: h, rx: 3, fill: colorOf(info?.providerId || '') }));
    const lbl = usageSvgEl('text', { x: x1 + nodeW + 7, y: y + h / 2 + 4, 'font-size': 11.5, fill: 'var(--text)' });
    lbl.textContent = info?.name || modelKey;
    svg.appendChild(lbl);
    y += h + gap;
  }
  // 流带：按目标模型内堆叠；hover 高亮 + 显示占比。
  const cursorAt = new Map();
  for (const [providerId] of provs) {
    const g0 = provGeo.get(providerId);
    let srcOffset = 0;
    const targets = models
      .map(([mk]) => [mk, flows.get(providerId)?.get(mk) || 0])
      .filter(([, tokens]) => tokens > 0)
      .sort((a, b) => b[1] - a[1]);
    for (const [modelKey, tokens] of targets) {
      const g1 = modelGeo.get(modelKey);
      const h0 = Math.max(2, (g0.h * tokens) / g0.tokens);
      const yOff = cursorAt.get(modelKey) || 0;
      const h1 = Math.max(2, (g1.h * tokens) / g1.tokens);
      const y0 = g0.y0 + srcOffset;
      const y1 = g1.y0 + yOff;
      const mx = (x0 + x1) / 2;
      const path = usageSvgEl('path', {
        d: `M${x0},${y0}C${mx},${y0} ${mx},${y1} ${x1},${y1}L${x1},${y1 + h1}C${mx},${y1 + h1} ${mx},${y0 + h0} ${x0},${y0 + h0}Z`,
        fill: colorOf(providerId), opacity: 0.3, class: 'usage-sankey-ribbon',
      });
      path.addEventListener('mousemove', (ev) => {
        path.setAttribute('opacity', '0.55');
        usageShowTooltip(`<div class="usage-tooltip-title">${escapeHtml(provNameOf(providerId))} → ${escapeHtml(meta.get(modelKey)?.name || modelKey)}</div><div class="usage-tooltip-row"><span class="usage-tt-name">Token</span><span class="usage-tt-val">${usageFmtTok(tokens)}</span></div><div class="usage-tooltip-row"><span class="usage-tt-name">占比</span><span class="usage-tt-val">${((tokens / grand) * 100).toFixed(1)}%</span></div><div class="usage-tooltip-muted">窗口内按 Token 量</div>`, ev.clientX, ev.clientY);
      });
      path.addEventListener('mouseleave', () => {
        path.setAttribute('opacity', '0.3');
        usageHideTooltip();
      });
      svg.appendChild(path);
      srcOffset += h0;
      cursorAt.set(modelKey, yOff + h1);
    }
  }
  box.appendChild(svg);
}

/* 明细表（沿用旧表口径；维度随工具行切换）。 */
function usageRenderTable() {
  const byProvider = usageDim === 'provider';
  const head = $('#usageDetailHead');
  const body = $('#usageDetailBody');
  const title = $('#usageDetailTitle');
  const desc = $('#usageDetailDesc');
  if (!head || !body) return;
  if (title) title.textContent = byProvider ? '按 API 供应商明细' : '按模型明细';
  if (desc) desc.textContent = byProvider
    ? '当前时间窗内每个 API 供应商的消耗与费用。'
    : '当前时间窗内每个模型的消耗与费用。';
  head.innerHTML = `<th>${byProvider ? 'API 供应商' : '模型'}</th><th>轮次</th><th>请求</th><th>输入</th><th>命中</th><th>输出</th><th>命中率</th><th>费用</th>`;
  const rows = byProvider
    ? (Array.isArray(usageStatsCache?.by_provider) ? usageStatsCache.by_provider : [])
    : (Array.isArray(usageStatsCache?.by_model) ? usageStatsCache.by_model : []);
  body.innerHTML = rows.length
    ? rows.map((row) => {
      const input = Number(row.input_tokens || 0);
      const cached = Number(row.cached_tokens || 0);
      const rate = input ? `${((cached / input) * 100).toFixed(1)}%` : '—';
      const label = byProvider
        ? (row.provider_name || row.provider_id || '未知供应商')
        : (row.model_name || row.model_key || '未知模型');
      const costCell = row.priced
        ? escapeHtml(byProvider ? (usageCostsLabel(row.costs) || '—') : usageCostLabel(row.cost))
        : '<span class="usage-unpriced-cell">未定价</span>';
      return `<tr><td>${escapeHtml(label)}</td>${usageNumCell(row.turns)}${usageNumCell(row.requests)}${usageNumCell(input)}${usageNumCell(cached)}${usageNumCell(row.output_tokens)}<td>${rate}</td><td>${costCell}</td></tr>`;
    }).join('')
    : '<tr><td colspan="8" class="usage-empty">暂无数据——开始对话后这里会出现统计。</td></tr>';
}

/* KPI 六卡（口径与表格一致：窗口聚合、多币种分行、未定价轮次单独提示）。 */
function usageRenderKpi(agg) {
  const totals = usageStatsCache?.totals || {};
  const requests = Number(totals.requests || 0);
  const input = Number(totals.input_tokens || 0);
  const cached = Number(totals.cached_tokens || 0);
  const output = Number(totals.output_tokens || 0);
  const minutes = Math.max(1, (agg.end - agg.start) / 60000);
  const setText = (id, text) => {
    const el = $(`#${id}`);
    if (el) el.textContent = text;
  };
  const callsEl = $('#usageKpiCalls');
  if (callsEl) callsEl.innerHTML = `${usageNumber(requests)}<small>次</small>`;
  setText('usageKpiCallsSub', `${usageNumber(totals.turns || 0)} 轮对话`);
  setText('usageKpiCost', usageCostsLabel(totals.costs));
  setText('usageKpiCostSub', Number(totals.unpriced_turns || 0) ? `${usageNumber(totals.unpriced_turns)} 轮未定价未计入` : '全部供应商已计价');
  const tokensEl = $('#usageKpiTokens');
  if (tokensEl) tokensEl.innerHTML = `${usageFmtTok(input + output)}<small>tok</small>`;
  setText('usageKpiTokensSub', `输入 ${usageFmtTok(input)} · 输出 ${usageFmtTok(output)}`);
  setText('usageKpiRpm', (requests / minutes).toFixed(2));
  setText('usageKpiTpm', ((input + output) / minutes / 1000).toFixed(1));
  setText('usageKpiCache', input ? `${((cached / input) * 100).toFixed(1)}%` : '—');
  setText('usageKpiCacheSub', `缓存输入 ${usageFmtTok(cached)} / 总输入 ${usageFmtTok(input)}`);
}

/* 总渲染：窗口标签 + KPI + 全部图表 + 明细表。维度/图例切换不重新请求。 */
function usageRenderAll(bounds = null) {
  if (!usageStatsCache) return;
  const { start, end, label } = bounds || usageWindowBounds();
  const rangeLabel = usagePrefs.range === 'custom' && usageCustom
    ? `${new Date(start).toLocaleDateString()} ~ ${new Date(end).toLocaleDateString()}`
    : label;
  usageSyncWindowControls();
  const agg = usageAggregate();
  usageRenderKpi(agg);
  usageRenderDist(agg);
  usageRenderTrend(agg);
  usageRenderProviders();
  usageRenderCache(agg);
  usageRenderSankey();
  usageRenderTable();
}

// 工具行控件与状态的同步（active 态 / select 值 / 自定义 chip 的高亮）。
function usageSyncWindowControls() {
  const chips = $('#usageRangeChips');
  if (chips) {
    for (const chip of chips.querySelectorAll('[data-usage-range]')) {
      chip.classList.toggle('active', chip.dataset.usageRange === usagePrefs.range);
    }
  }
  const dim = $('#usageDimSeg');
  if (dim) {
    for (const btn of dim.querySelectorAll('[data-usage-dim]')) {
      btn.classList.toggle('active', btn.dataset.usageDim === usageDim);
    }
  }
  const gran = $('#usageGranSel');
  if (gran) gran.value = usagePrefs.gran;
  const chart = $('#usageChartSeg');
  if (chart) {
    for (const btn of chart.querySelectorAll('[data-usage-chart]')) {
      btn.classList.toggle('active', btn.dataset.usageChart === usagePrefs.chart);
    }
  }
  const metric = $('#usageMetricSeg');
  if (metric) {
    for (const btn of metric.querySelectorAll('[data-usage-metric]')) {
      btn.classList.toggle('active', btn.dataset.usageMetric === usagePrefs.metric);
    }
  }
}

/* ═══════════ 工具行 / 弹窗事件（由 15-bind-events.js 绑定） ═══════════ */

export function setUsageRange(range) {
  if (range === 'custom') {
    openUsageFilterDialog();
    return;
  }
  if (!USAGE_PREF_KEYS.range.includes(range)) return;
  usagePrefs.range = range;
  usageCustom = null;
  void loadUsageStats();
}

export function setUsageDim(dim) {
  if (dim !== 'model' && dim !== 'provider') return;
  usageDim = dim;
  usageRenderAll();
}

export function setUsageGran(gran) {
  if (!USAGE_PREF_KEYS.gran.includes(gran)) return;
  usagePrefs.gran = gran;
  void loadUsageStats();
}

export function setUsageChart(type) {
  if (!USAGE_PREF_KEYS.chart.includes(type)) return;
  usagePrefs.chart = type;
  usageRenderAll();
}

export function setUsageMetric(metric) {
  if (!USAGE_PREF_KEYS.metric.includes(metric)) return;
  usagePrefs.metric = metric;
  usageRenderAll();
}

/* ---------- 费用单价弹层（用量统计 → 按 base_url 分组 → 模型） ---------- */
// 为什么单开一处：单价原先挂在「API 供应商 → 编辑」表单里，和连接配置混在一起，
// 既看不出「这是谁的价」，改 Key / 改模型时还可能顺手把价格清掉。这里按
// 「供应商 → 模型」两层管理，写入只走 POST /api/providers/pricing（只提交
// id/kind/pricing）——**不复用整表单**，因为那张表单要求 base_url/model/api_key，
// 前端手里也没有真 Key，用它提交等于顺手覆盖连接配置。
//
// 分组键 = base_url 归一（去空白、去末尾斜杠、小写）：卡片名是用户随手填的
// （「主力对话」「深度思考」都可能是同一个端点），而归一后的地址才是计费身份。
// 组内可整组套用币种；行内符号按钮只改单个模型；未定价的卡片收在「添加模型定价」里。
const PRICING_BASE_CURRENCIES = ['¥', '$', '€'];
const PRICING_TIER_FIELDS = ['input_per_million', 'cached_input_per_million', 'output_per_million'];
const PRICING_TIER_LABELS = ['输入（未命中）', '缓存命中', '输出'];
const PRICING_DEFAULT_CURRENCY = '¥';

// 一组 = 同一 base_url 归一后的所有卡片；priced = 已设单价的（含本次新加的草稿），
// pool = 还没定价、可从「添加模型定价」拉进来的。全部派生自 bootstrap 的卡片列表。
let pricingGroups = [];
let pricingCurrent = -1;
// 本次打开期间「从池子加进来、还没写库」的卡片 id（草稿行）。
let pricingDraftIds = new Set();

function pricingNormUrl(url) {
  return String(url || '').trim().toLowerCase().replace(/\/+$/, '');
}

function pricingOf(provider) {
  const pricing = provider?.pricing;
  return (pricing && typeof pricing === 'object') ? pricing : {};
}

function pricingHasValue(provider) {
  const pricing = pricingOf(provider);
  return PRICING_TIER_FIELDS.some((field) => {
    const value = pricing[field];
    return value !== undefined && value !== null && value !== '';
  });
}

function pricingCurrencyOf(provider) {
  return String(pricingOf(provider).currency || PRICING_DEFAULT_CURRENCY);
}

function pricingBuildGroups() {
  const map = new Map();
  for (const provider of providerProfiles()) {
    const key = pricingNormUrl(provider.base_url);
    if (!map.has(key)) map.set(key, []);
    map.get(key).push(provider);
  }
  pricingGroups = [...map.entries()].map(([url, cards]) => ({
    url,
    cards,
    priced: cards.filter((card) => pricingHasValue(card) || pricingDraftIds.has(card.id)),
    pool: cards.filter((card) => !pricingHasValue(card) && !pricingDraftIds.has(card.id)),
  }));
}

// 面板头角标 = 全站未定价卡片数（一眼看出还有几个模型没计价）。
export function refreshUsagePricingBadge() {
  const badge = $('#usagePricingCount');
  if (!badge) return;
  const unpriced = providerProfiles().filter((provider) => !pricingHasValue(provider)).length;
  badge.textContent = String(unpriced);
  badge.hidden = unpriced === 0;
}

// 写库：只提交 id/kind/pricing。成功后就地改 bootstrap 里的卡片（不重拉整份列表）。
async function pricingWrite(provider, pricing) {
  const result = await api('/api/providers/pricing', {
    method: 'POST',
    body: { id: provider.id, kind: provider.kind || 'online', pricing },
  });
  pricingPatchProvider(provider.id, result?.pricing);
  return result;
}

function pricingPatchProvider(id, pricing) {
  for (const key of ['providers', 'model_profiles']) {
    const list = state.bootstrap?.[key];
    if (!Array.isArray(list)) continue;
    const item = list.find((entry) => entry.id === id);
    if (!item) continue;
    if (pricing && Object.keys(pricing).length) item.pricing = pricing;
    else delete item.pricing;
  }
}

// 改完价格后：角标 → 分组 → 币种条 → 弹层 → 用量页（KPI / 明细 / 未定价提示都按当前单价现算）。
// **币种条必须在这里一起重渲染**：整组套用币种 / 移除自定义币种 / 删除定价都会改变
// 「哪些币种正在被用」，漏了它就会出现「写完库但 chip 条还是旧样子」——用户既看不到
// 刚加的自定义币种，也就点不到那个 × 去删它（一级时 pricingCurrent = -1，函数自己会早退）。
function pricingAfterWrite(message) {
  pricingBuildGroups();
  refreshUsagePricingBadge();
  pricingRenderLevel1();
  pricingRenderCurBar();
  pricingRenderLevel2();
  void loadUsageStats();
  if (message) toast(message);
  return;
}

export function openUsagePricingDialog() {
  const dlg = $('#usagePricingDialog');
  if (!dlg) return;
  pricingDraftIds = new Set();
  pricingCurrent = -1;
  pricingBuildGroups();
  pricingShowLevel1();
  refreshUsagePricingBadge();
  dlg.showModal();
  usageBindDialogViewport(true);
  usageSyncDialogBounds();
}

function pricingShowLevel1() {
  pricingCurrent = -1;
  const level1 = $('#usagePricingLevel1');
  const level2 = $('#usagePricingLevel2');
  if (level1) level1.hidden = false;
  if (level2) level2.hidden = true;
  const back = $('#usagePricingBack');
  if (back) back.hidden = true;
  pricingSetText('usagePricingTitle', '费用单价');
  pricingSetText('usagePricingSub', '按 base_url 分组的 API 供应商 → 模型');
  pricingSetText('usagePricingNote', '保存即生效 · 历史费用按新价重算');
  pricingRenderLevel1();
  const body = pricingDialogBody();
  if (body) body.scrollTop = 0;
}

function pricingShowLevel2(index) {
  const group = pricingGroups[index];
  if (!group) return;
  pricingCurrent = index;
  const level1 = $('#usagePricingLevel1');
  const level2 = $('#usagePricingLevel2');
  if (level1) level1.hidden = true;
  if (level2) level2.hidden = false;
  const back = $('#usagePricingBack');
  if (back) back.hidden = false;
  pricingSetText('usagePricingTitle', pricingGroupTitle(group));
  pricingRenderCurBar();
  pricingRenderLevel2();
  const body = pricingDialogBody();
  if (body) body.scrollTop = 0;
}

function pricingDialogBody() {
  const dlg = $('#usagePricingDialog');
  return dlg ? dlg.querySelector('.pricing-body') : null;
}

// 本段自己的文本写入 helper（usageRenderKpi 里的 setText 是那支函数的局部常量，借不到）。
function pricingSetText(id, text) {
  const el = $(`#${id}`);
  if (el) el.textContent = text;
}

function pricingGroupTitle(group) {
  const lead = group.priced[0] || group.cards[0] || {};
  return String(lead.name || '未命名供应商');
}

function pricingGroupHost(group) {
  return pricingNormUrl(group.url) || '（未填写 API 地址）';
}

/* ---- 一级：分组列表 ---- */
function pricingRenderLevel1() {
  const box = $('#usagePricingGroups');
  if (!box) return;
  if (!pricingGroups.length) {
    box.innerHTML = '<p class="pricing-empty">还没有任何 API 供应商卡片。<br>先到「API 供应商」里添加模型，再回来设单价。</p>';
    return;
  }
  box.innerHTML = pricingGroups.map((group, index) => {
    const total = group.cards.length;
    const priced = group.priced.length;
    const tag = priced === total
      ? `<span class="pricing-tag ok">已定价 ${priced}/${total}</span>`
      : (priced === 0
        ? `<span class="pricing-tag muted">${total} 个未定价</span>`
        : `<span class="pricing-tag warn">${total - priced} 个未定价</span>`);
    const currencies = new Set(group.priced.map((card) => pricingCurrencyOf(card)));
    const curLabel = currencies.size > 1 ? '混合' : ([...currencies][0] || PRICING_DEFAULT_CURRENCY);
    const host = pricingGroupHost(group);
    const lead = pricingGroupTitle(group);
    const initial = Array.from(lead)[0] || '?';
    return `<div class="pricing-group">
      <button class="pricing-group-head" type="button" data-pricing-group="${index}" aria-label="管理 ${escapeHtml(lead)} 的单价">
        <span class="pricing-group-avatar" aria-hidden="true">${escapeHtml(initial)}</span>
        <span class="pricing-group-meta"><b>${escapeHtml(lead)}</b><small title="${escapeHtml(host)}">${escapeHtml(host)} · ${total} 个模型</small></span>
        <span class="pricing-tag muted" title="组内币种">${escapeHtml(curLabel)}</span>
        ${tag}
        <span class="pricing-group-go" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"></path></svg></span>
      </button>
    </div>`;
  }).join('');
}

/* ---- 二级：币种条 + 条目行 + 添加 ---- */
function pricingRenderCurBar() {
  const group = pricingGroups[pricingCurrent];
  const chips = $('#usagePricingCurChips');
  if (!group || !chips) return;
  const used = new Map();
  group.priced.forEach((card) => {
    const cur = pricingCurrencyOf(card);
    used.set(cur, (used.get(cur) || 0) + 1);
  });
  const usedKeys = [...used.keys()];
  const mixed = usedKeys.length > 1;
  const options = [...PRICING_BASE_CURRENCIES, ...usedKeys.filter((cur) => !PRICING_BASE_CURRENCIES.includes(cur))];
  chips.innerHTML = options.map((cur) => {
    const on = !mixed && usedKeys.length === 1 && usedKeys[0] === cur;
    // 非基础档 = 自定义币种：带一个 × 直接移除（把用到它的模型改回默认币种）。
    const removable = !PRICING_BASE_CURRENCIES.includes(cur);
    return `<button class="pricing-cur-chip${on ? ' is-on' : ''}" type="button" data-pricing-currency="${escapeHtml(cur)}" title="整组套用 ${escapeHtml(cur)}">`
      + `${escapeHtml(cur)}${removable ? `<span class="pricing-cur-x" data-pricing-drop-currency="${escapeHtml(cur)}" role="button" title="移除币种 ${escapeHtml(cur)}">✕</span>` : ''}</button>`;
  }).join('') + `<button class="pricing-cur-chip${mixed ? ' is-mixed' : ''}" type="button" data-pricing-custom="1">`
    + (mixed ? `混合 ${escapeHtml(usedKeys.join(' '))}` : '其他…') + '</button>';
  const hint = $('#usagePricingCurHint');
  if (hint) {
    hint.textContent = mixed
      ? '组内币种不一致，可整组统一'
      : (group.priced.length ? '整组套用' : '先添加一个模型定价');
  }
}

function pricingRowMarkup(card, index) {
  const pricing = pricingOf(card);
  const draft = pricingDraftIds.has(card.id);
  const badge = draft
    ? '<span class="pricing-row-badge is-dirty">待填写</span>'
    : '<span class="pricing-row-badge is-saved">已保存</span>';
  const currency = pricingCurrencyOf(card);
  const fields = PRICING_TIER_FIELDS.map((field, tier) => {
    const value = pricing[field];
    const text = (value === undefined || value === null) ? '' : String(value);
    return `<div class="pricing-field">
      <label>${PRICING_TIER_LABELS[tier]}</label>
      <div class="pricing-field-box">
        <input type="number" min="0" max="1000000" step="any" inputmode="decimal" data-pricing-price data-tier="${tier}" value="${escapeHtml(text)}" placeholder="—" aria-label="${PRICING_TIER_LABELS[tier]}单价">
        <button class="pricing-cur-btn" type="button" data-pricing-row-currency title="点一下切换这个模型的币种">${escapeHtml(currency)}</button>
      </div></div>`;
  }).join('');
  return `<div class="pricing-row${draft ? ' is-draft' : ''}" data-pricing-row="${index}" data-pricing-id="${escapeHtml(card.id)}" data-pricing-cur="${escapeHtml(currency)}">
    <div class="pricing-row-head">
      <span class="pricing-row-name" title="${escapeHtml(card.model || '')}">${escapeHtml(card.model || '未指定模型')}</span>
      <span class="pricing-row-card">卡片：${escapeHtml(card.name || '未命名')}</span>
      ${badge}
    </div>
    <div class="pricing-price-grid">${fields}</div>
    <div class="pricing-row-foot">
      <span class="pricing-row-note">按此价计费；改完点保存即刻生效，历史费用一并重算</span>
      <button class="control-button tiny" type="button" data-pricing-remove>删除定价</button>
      <button class="primary-button tiny" type="button" data-pricing-save hidden>保存</button>
    </div>
  </div>`;
}

function pricingRenderLevel2() {
  const group = pricingGroups[pricingCurrent];
  if (!group) return;
  const rows = $('#usagePricingRows');
  if (rows) {
    rows.innerHTML = group.priced.length
      ? group.priced.map((card, index) => pricingRowMarkup(card, index)).join('')
      : '<p class="pricing-empty">这个分组还没有设定单价的模型。<br>点下方「＋ 添加模型定价」开始。</p>';
  }
  const pool = $('#usagePricingPool');
  const poolList = $('#usagePricingPoolList');
  const addBtn = $('#usagePricingAdd');
  if (poolList) {
    poolList.innerHTML = group.pool.map((card, index) => `<button class="pricing-pool-item" type="button" data-pricing-pick="${index}">`
      + `<span class="n">${escapeHtml(card.model || card.id)}</span>`
      + `<span class="p">${escapeHtml(card.name || '未命名')}</span></button>`).join('');
  }
  if (pool) pool.hidden = true;
  if (addBtn) {
    addBtn.hidden = group.pool.length === 0;
    addBtn.textContent = group.pool.length ? `＋ 添加模型定价（${group.pool.length} 个待设）` : '＋ 添加模型定价';
  }
  const note = $('#usagePricingPoolNote');
  if (note) note.textContent = `选择要添加单价的模型（这个地址下尚未定价的 ${group.pool.length} 个卡片）：`;
  pricingSetText('usagePricingSub', `${pricingGroupHost(group)} · ${group.priced.length} 个已定价`
    + (group.pool.length ? ` · ${group.pool.length} 个未定价` : ''));
}

export function pricingTogglePool() {
  const pool = $('#usagePricingPool');
  if (pool) pool.hidden = !pool.hidden;
}

export function pricingOpenCustomCurrency() {
  const box = $('#usagePricingCurCustom');
  if (!box) return;
  box.hidden = false;
  $('#usagePricingCurInput')?.focus();
}

export function pricingCloseCustomCurrency() {
  const box = $('#usagePricingCurCustom');
  const input = $('#usagePricingCurInput');
  if (box) box.hidden = true;
  if (input) input.value = '';
}

// 自定义币种：1–8 个字符，确定后整组套用（与后端 PRICING_CURRENCY_MAX_CHARS 同口径）。
export async function pricingConfirmCustomCurrency() {
  const input = $('#usagePricingCurInput');
  const value = String(input?.value || '').replace(/\s+/g, '').slice(0, 8);
  if (!value) { input?.focus(); return; }
  pricingCloseCustomCurrency();
  await pricingApplyGroupCurrency(value);
}

// 整组套用：把该组所有已定价卡片的币种改成 cur（逐张写库；张数 = 卡片数，通常个位数）。
export async function pricingApplyGroupCurrency(cur) {
  const group = pricingGroups[pricingCurrent];
  if (!group || !group.priced.length) {
    toast('这个分组还没有定价条目，先添加一个模型定价');
    return;
  }
  const targets = group.priced.filter((card) => pricingCurrencyOf(card) !== cur);
  if (!targets.length) return;
  try {
    for (const card of targets) {
      await pricingWrite(card, { ...pricingOf(card), currency: cur });
    }
    pricingAfterWrite(`币种已改为 ${cur}（${targets.length} 个模型）`);
  } catch (error) {
    pricingAfterWrite();
    toast(`改币种失败：${error.message}`);
  }
}

// 移除自定义币种：把用到它的卡片改回默认币种（会改账目口径，所以先确认）。
export async function pricingDropCurrency(cur) {
  const group = pricingGroups[pricingCurrent];
  if (!group) return;
  const targets = group.priced.filter((card) => pricingCurrencyOf(card) === cur);
  if (targets.length && !confirm(`移除币种「${cur}」：${targets.length} 个模型会改回默认币种 ${PRICING_DEFAULT_CURRENCY}，金额口径随之变化。继续吗？`)) {
    return;
  }
  if (!targets.length) { pricingRenderCurBar(); return; }
  try {
    for (const card of targets) {
      await pricingWrite(card, { ...pricingOf(card), currency: PRICING_DEFAULT_CURRENCY });
    }
    pricingAfterWrite(`已移除币种「${cur}」 · ${targets.length} 个模型改回 ${PRICING_DEFAULT_CURRENCY}`);
  } catch (error) {
    pricingAfterWrite();
    toast(`移除币种失败：${error.message}`);
  }
}

export function pricingAddFromPool(index) {
  const group = pricingGroups[pricingCurrent];
  const card = group?.pool?.[index];
  if (!card) return;
  pricingDraftIds.add(card.id);
  pricingBuildGroups();
  pricingRenderLevel1();
  pricingRenderCurBar();
  pricingRenderLevel2();
  const draft = document.querySelector(`.pricing-row[data-pricing-id="${CSS.escape(card.id)}"]`);
  draft?.querySelector('input[data-pricing-price]')?.focus();
}

// 行内改价：标记「未保存」，浮出保存按钮（保存前不写库、不影响统计）。
export function pricingMarkRowDirty(row) {
  if (!row) return;
  row.classList.add('is-dirty');
  const badge = row.querySelector('.pricing-row-badge');
  if (badge) {
    badge.className = 'pricing-row-badge is-dirty';
    badge.textContent = '未保存';
  }
  const save = row.querySelector('[data-pricing-save]');
  if (save) save.hidden = false;
}

// 行内币种：点一下循环切换（¥ → $ → € → 本组自定义 → ¥），只改这一个模型。
export function pricingCycleRowCurrency(row) {
  if (!row) return;
  const group = pricingGroups[pricingCurrent];
  const card = group?.priced?.[Number(row.dataset.pricingRow)];
  if (!card) return;
  const options = [...PRICING_BASE_CURRENCIES];
  const current = row.dataset.pricingCur || PRICING_DEFAULT_CURRENCY;
  if (!options.includes(current)) options.push(current);
  const next = options[(options.indexOf(current) + 1) % options.length];
  row.dataset.pricingCur = next;
  row.querySelectorAll('[data-pricing-row-currency]').forEach((button) => { button.textContent = next; });
  pricingMarkRowDirty(row);
}

// 保存一张卡片：读这一行的三档 + 币种，写库后整层重渲染（保证徽标/金额一致）。
export async function pricingSaveRow(row) {
  if (!row) return;
  const group = pricingGroups[pricingCurrent];
  const card = group?.priced?.[Number(row.dataset.pricingRow)];
  if (!card) return;
  const inputs = [...row.querySelectorAll('[data-pricing-price]')];
  const pricing = { currency: row.dataset.pricingCur || PRICING_DEFAULT_CURRENCY };
  inputs.forEach((input) => {
    const field = PRICING_TIER_FIELDS[Number(input.dataset.tier)];
    const raw = input.value.trim();
    if (raw !== '') pricing[field] = raw;
  });
  if (PRICING_TIER_FIELDS.every((field) => pricing[field] === undefined)) {
    pricingRowNote(row, '三档全空 = 未定价，请至少填一档');
    return;
  }
  const saveBtn = row.querySelector('[data-pricing-save]');
  if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = '保存中…'; }
  try {
    await pricingWrite(card, pricing);
    pricingDraftIds.delete(card.id);
    pricingAfterWrite(`已保存 · 「${card.model || card.id}」立即按 ${pricing.currency} 计价`);
  } catch (error) {
    pricingRowNote(row, `保存失败：${error.message}`);
    if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存'; }
  }
}

// 删除定价 = 提交空 pricing（后端删键 ⇒ 未定价，不再计费）。该行回到「添加」池。
export async function pricingRemoveRow(row) {
  if (!row) return;
  const group = pricingGroups[pricingCurrent];
  const card = group?.priced?.[Number(row.dataset.pricingRow)];
  if (!card) return;
  try {
    await pricingWrite(card, {});
    pricingDraftIds.delete(card.id);
    pricingAfterWrite(`已删除定价 · 「${card.model || card.id}」不再计费`);
  } catch (error) {
    pricingRowNote(row, `删除失败：${error.message}`);
  }
}

export function pricingGoBackToList() {
  pricingShowLevel1();
}

export function pricingOpenGroup(index) {
  pricingShowLevel2(index);
}

function pricingRowNote(row, text) {
  const note = row.querySelector('.pricing-row-note');
  if (!note) return;
  note.textContent = text;
  note.classList.add('is-error');
  window.setTimeout(() => {
    note.classList.remove('is-error');
    note.textContent = '按此价计费；改完点保存即刻生效，历史费用一并重算';
  }, 2600);
}

/* ═══════════ 手机端弹层可视视口适配（与 @ 弹层修复同源的问题） ═══════════ */
// 软键盘弹出时 Android Chrome 只缩 visualViewport（布局视口不动），居中 dialog
// 以布局视口定位，底部会被键盘盖住。打开用量弹窗期间监听 vv resize/scroll，把
// dialog 的 max-height 压到可视区内（CSS 的 100dvh 兜底普通小屏，这里兜键盘态）。
function usageSyncDialogBounds() {
  for (const id of ['usageFilterDialog', 'usagePrefsDialog', 'usagePricingDialog']) {
    const dlg = $(`#${id}`);
    if (!dlg || !dlg.open) continue;
    const vv = window.visualViewport;
    if (!vv) {
      dlg.style.removeProperty('max-height');
      continue;
    }
    const avail = Math.max(240, Math.min(vv.height, window.innerHeight - vv.offsetTop) - 16);
    dlg.style.maxHeight = `${avail}px`;
  }
}

function usageDialogViewportListeners() {
  usageSyncDialogBounds();
}

function usageBindDialogViewport(on) {
  const vv = window.visualViewport;
  if (on) {
    window.addEventListener('resize', usageDialogViewportListeners);
    vv?.addEventListener('resize', usageDialogViewportListeners);
    vv?.addEventListener('scroll', usageDialogViewportListeners);
  } else {
    window.removeEventListener('resize', usageDialogViewportListeners);
    vv?.removeEventListener('resize', usageDialogViewportListeners);
    vv?.removeEventListener('scroll', usageDialogViewportListeners);
  }
}

export function openUsageFilterDialog() {
  const dlg = $('#usageFilterDialog');
  if (!dlg) return;
  // 回填当前窗口（所见即所选）：自定义控件反映实况，快选 chip 高亮当前 range。
  const { start, end } = usageWindowBounds();
  const p2 = (n) => String(n).padStart(2, '0');
  const sd = new Date(start);
  const ed = new Date(end);
  const startD = $('#usageFilterStartD');
  const startT = $('#usageFilterStartT');
  const endD = $('#usageFilterEndD');
  const endT = $('#usageFilterEndT');
  if (startD) startD.value = `${sd.getFullYear()}-${p2(sd.getMonth() + 1)}-${p2(sd.getDate())}`;
  if (startT) startT.value = `${p2(sd.getHours())}:${p2(sd.getMinutes())}`;
  if (endD) endD.value = `${ed.getFullYear()}-${p2(ed.getMonth() + 1)}-${p2(ed.getDate())}`;
  if (endT) endT.value = `${p2(ed.getHours())}:${p2(ed.getMinutes())}`;
  const gran = $('#usageFilterGran');
  if (gran) gran.value = usagePrefs.gran;
  const chips = $('#usageFilterChips');
  if (chips) {
    for (const chip of chips.querySelectorAll('[data-usage-filter-range]')) {
      chip.classList.toggle('active', chip.dataset.usageFilterRange === usagePrefs.range);
    }
  }
  dlg.showModal();
  usageBindDialogViewport(true);
  usageSyncDialogBounds();
}

export function applyUsageFilter() {
  const gran = $('#usageFilterGran')?.value;
  if (USAGE_PREF_KEYS.gran.includes(gran)) usagePrefs.gran = gran;
  const startD = $('#usageFilterStartD')?.value;
  const startT = $('#usageFilterStartT')?.value || '00:00';
  const endD = $('#usageFilterEndD')?.value;
  const endT = $('#usageFilterEndT')?.value || '23:59';
  const active = document.querySelector('#usageFilterChips .usage-chip.active');
  const startMs = startD ? new Date(`${startD}T${startT}`).getTime() : 0;
  const endMs = endD ? new Date(`${endD}T${endT}`).getTime() : 0;
  if (startMs && endMs && endMs > startMs) {
    // 填了完整起止时间 = 自定义窗口优先（快选不再生效，弹窗里有说明）。
    usagePrefs.range = 'custom';
    usageCustom = { startMs, endMs: Math.min(endMs, Date.now()) };
  } else if (active && USAGE_PREF_KEYS.range.includes(active.dataset.usageFilterRange)) {
    usagePrefs.range = active.dataset.usageFilterRange;
    usageCustom = null;
  }
  $('#usageFilterDialog')?.close();
  usageUnbindDialogViewport();
  void loadUsageStats();
}

export function resetUsageFilter() {
  usagePrefs.range = USAGE_PREF_DEFAULTS.range;
  usagePrefs.gran = USAGE_PREF_DEFAULTS.gran;
  usageCustom = null;
  $('#usageFilterDialog')?.close();
  usageUnbindDialogViewport();
  void loadUsageStats();
}

export function openUsagePrefsDialog() {
  const dlg = $('#usagePrefsDialog');
  if (!dlg) return;
  const range = $('#usagePrefsRange');
  const gran = $('#usagePrefsGran');
  const chart = $('#usagePrefsChart');
  const metric = $('#usagePrefsMetric');
  if (range) range.value = usagePrefs.range === 'custom' ? USAGE_PREF_DEFAULTS.range : usagePrefs.range;
  if (gran) gran.value = usagePrefs.gran;
  if (chart) chart.value = usagePrefs.chart;
  if (metric) metric.value = usagePrefs.metric;
  dlg.showModal();
  usageBindDialogViewport(true);
  usageSyncDialogBounds();
}

// 偏好保存：与「侧栏分组与排序」同款——POST /api/settings 的 usage_dash 键，
// 服务端白名单校验（config.py），成功后回写 bootstrap 镜像。失败提示不回滚
// （偏好不是数据，重进设置页服务端值会校正回来）。
export async function saveUsagePrefs() {
  const next = {
    range: $('#usagePrefsRange')?.value || usagePrefs.range,
    gran: $('#usagePrefsGran')?.value || usagePrefs.gran,
    chart: $('#usagePrefsChart')?.value || usagePrefs.chart,
    metric: $('#usagePrefsMetric')?.value || usagePrefs.metric,
  };
  const normalized = normalizeUsagePrefs(next);
  const btn = $('#usagePrefsSave');
  const prev = btn?.textContent;
  if (btn) {
    btn.disabled = true;
    btn.textContent = '保存中…';
  }
  try {
    const result = await api('/api/settings', { method: 'POST', body: { usage_dash: normalized } });
    usagePrefs = normalizeUsagePrefs(result?.settings?.usage_dash || normalized);
    if (state.bootstrap?.settings) state.bootstrap.settings.usage_dash = usagePrefs;
    if (usagePrefs.range !== 'custom') usageCustom = null;
    $('#usagePrefsDialog')?.close();
    usageUnbindDialogViewport();
    usagePrefsSynced = true;
    usageRenderAll();
    void loadUsageStats();
    toast('用量默认设置已保存');
  } catch (error) {
    toast(`保存偏好失败：${error.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = prev || '保存偏好设置';
    }
  }
}

export function usageUnbindDialogViewport() {
  usageBindDialogViewport(false);
  const dlg = $('#usageFilterDialog');
  const prefs = $('#usagePrefsDialog');
  dlg?.style.removeProperty('max-height');
  prefs?.style.removeProperty('max-height');
}

// 筛选弹窗内点快选 chip（只改高亮；应用时才生效）。
export function selectUsageFilterRange(range) {
  const chips = $('#usageFilterChips');
  if (!chips) return;
  for (const chip of chips.querySelectorAll('[data-usage-filter-range]')) {
    chip.classList.toggle('active', chip.dataset.usageFilterRange === range);
  }
  // 选了快选：清掉自定义输入，避免「看起来选了 7 天其实还是自定义」的歧义。
  if (USAGE_PREF_KEYS.range.includes(range)) {
    const startD = $('#usageFilterStartD');
    const endD = $('#usageFilterEndD');
    if (startD) startD.value = '';
    if (endD) endD.value = '';
  }
}

/* ---------- 历史数据管理 ---------- */
export async function loadStorageStats() {
  const dbSize = $('#dbSize');
  if (!dbSize) return;
  try {
    const stats = await api('/api/storage/stats');
    dbSize.textContent = formatBytes(Number(stats.db_bytes || 0));
    // 注意 id 是 storageTaskCount：顶栏任务徽标也叫 taskCount（历史重复 id 会让
    // $('#taskCount') 命中顶栏那个，打开设置页时把顶栏文字写成「0 条（已结束 0）」）。
    const tasks = $('#storageTaskCount');
    if (tasks) {
      tasks.textContent = `${Number(stats.task_count || 0)} 条（已结束 ${Number(stats.terminal_task_count || 0)}）`;
    }
    const events = $('#eventCount');
    if (events) {
      events.textContent = `${Number(stats.event_count || 0).toLocaleString()} 条`;
    }
  } catch (error) {
    toast(`统计加载失败：${error.message}`);
  }
}

export async function compactDatabase() {
  const btn = $('#compactDatabase');
  if (!btn) return;
  if (!confirm('压缩数据库会回收已清理记录占用的磁盘空间（VACUUM）。请确认当前没有正在进行的对话任务，期间界面可能短暂卡顿。继续吗？')) return;
  const prev = btn.textContent;
  btn.disabled = true;
  btn.textContent = '压缩中…';
  try {
    const result = await api('/api/storage/compact', { method: 'POST', body: {} });
    toast(`压缩完成：${formatBytes(result.before_bytes)} → ${formatBytes(result.after_bytes)}`);
    await loadStorageStats();
  } catch (error) {
    toast(`压缩失败：${error.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = prev;
  }
}

export function renderWorkspaceControl() {
  const resolved = String(state.bootstrap?.resolved_workspace_dir || '').trim();
  const raw = String(state.bootstrap?.settings?.workspace_dir || 'workspace').trim() || 'workspace';
  const label = raw === 'workspace' ? 'workspace' : (raw.split(/[\\/]/).filter(Boolean).pop() || raw);
  const button = $('#workspaceLabel');
  if (button) button.textContent = label;
  const detail = $('#workspaceDialogResolved');
  if (detail) detail.textContent = resolved || '保存后显示解析路径';
  const input = $('#workspaceDialogInput');
  if (input && document.activeElement !== input) input.value = raw === 'workspace' ? '' : raw;
}

export function workspaceEntryMarkup(entry) {
  const icon = entry.kind === 'directory' ? '▸' : '·';
  return `<button type="button" class="workspace-entry ${entry.kind}" data-workspace-path="${escapeHtml(entry.path)}" data-workspace-kind="${entry.kind}"><span class="workspace-entry-icon">${icon}</span><span class="workspace-entry-name">${escapeHtml(entry.name)}</span>${entry.kind === 'file' && entry.size != null ? `<small>${Number(entry.size).toLocaleString()} B</small>` : ''}</button>`;
}

export async function loadWorkspaceTree(path = '') {
  const tree = $('#workspaceTree');
  if (!tree) return;
  tree.innerHTML = '<p class="activity">正在读取工作区…</p>';
  try {
    const result = await api('/api/workspace/browse?path=' + encodeURIComponent(path || ''));
    state.workspaceBrowsePath = result.path || result.root || '';
    $('#workspaceTreePath').textContent = state.workspaceBrowsePath || '-';
    $('#workspaceTreeTitle').textContent = (state.workspaceBrowsePath.split(/[\\/]/).filter(Boolean).pop() || '当前工作区');
    $('#workspaceUp').disabled = !result.parent;
    tree.innerHTML = result.entries?.length ? result.entries.map(workspaceEntryMarkup).join('') : '<p class="activity">此目录为空</p>';
    $$('#workspaceTree .workspace-entry').forEach((button) => button.addEventListener('dblclick', () => {
      if (button.dataset.workspaceKind === 'directory') loadWorkspaceTree(button.dataset.workspacePath);
    }));
    $$('#workspaceTree .workspace-entry').forEach((button) => button.addEventListener('click', () => {
      if (button.dataset.workspaceKind === 'directory') loadWorkspaceTree(button.dataset.workspacePath);
      else { $('#workspaceDialogInput').value = result.root || ''; toast(`已选中文件：${button.querySelector('.workspace-entry-name')?.textContent || ''}`); }
    }));
  } catch (error) { tree.innerHTML = `<p class="form-error">${escapeHtml(error.message)}</p>`; }
}

export async function loadMcpServers() {
  const data = await api('/api/mcp');
  state.bootstrap.mcp_servers = data.servers || [];
  renderMcp();
  return state.bootstrap.mcp_servers;
}

const visionModelsCache = new Map();
let visionModelsToken = 0;

export function populateVisionSettings() {
  const settings = state.bootstrap.settings || {};
  const vision = settings.vision || {};
  const select = $('#visionProvider');
  if (select) {
    const providers = state.bootstrap.model_profiles || state.bootstrap.providers || [];
    const previous = select.value;
    select.replaceChildren(new Option('OVH 免费视觉链（默认）', ''));
    for (const kind of ['online', 'local']) {
      const list = providers.filter((p) => (p.kind || 'online') === kind);
      if (!list.length) continue;
      const group = document.createElement('optgroup');
      group.label = kind === 'local' ? '本地 API / 模型' : '在线 API';
      for (const provider of list) {
        // 与 Studio 参数设置同口径：下拉只显示供应商名，模型交给右侧模型下拉。
        const option = new Option(provider.name || provider.model_key || provider.id, provider.model_key || provider.id);
        group.append(option);
      }
      select.append(group);
    }
    const target = vision.provider_model_key || previous || '';
    if ([...select.options].some((option) => option.value === target)) select.value = target;
    void populateVisionModels(select.value, vision.model || '', true);
  }
  const timeout = $('#visionTimeout'); if (timeout) timeout.value = vision.timeout_ms || 180000;
  const maxImages = $('#visionMaxImages'); if (maxImages) maxImages.value = vision.max_images || 4;
}

/**
 * 视觉模型下拉：按选中的 API 档案读取 /models。
 * wantedModel 为空时用档案自身配置的 model 作为默认值；读取失败也保留这个值，
 * 保证「供应商 + 模型」至少能显示用户原本配置的模型。
 */
export async function populateVisionModels(providerKey = '', wantedModel = '', useProfileDefault = false) {
  const select = $('#visionModel');
  if (!select) return;
  const key = String(providerKey || '').trim();
  if (!key) {
    select.replaceChildren(new Option('OVH 默认链（自动）', ''));
    select.disabled = true;
    return;
  }
  select.disabled = false;
  const providers = state.bootstrap.model_profiles || state.bootstrap.providers || [];
  const provider = providers.find((item) => (item.model_key || item.id) === key) || {};
  const profileModel = String(provider.model || '').trim();
  const target = String(wantedModel || (useProfileDefault ? profileModel : select.value) || profileModel).trim();
  select.replaceChildren(new Option(target || '正在读取模型…', target));
  const token = ++visionModelsToken;
  let models = visionModelsCache.get(key);
  if (!models) {
    try {
      ({ models } = await api('/api/providers/models', { method: 'POST', body: { model_key: key } }));
    } catch (error) {
      models = [];
    }
    visionModelsCache.set(key, models || []);
  }
  if (token !== visionModelsToken || ($('#visionProvider')?.value || '') !== key) return;
  const ids = (models || [])
    .map((entry) => (typeof entry === 'object' ? (entry.id ?? entry.model ?? entry.name) : String(entry)))
    .map((value) => String(value || '').trim())
    .filter(Boolean);
  if (target && !ids.includes(target)) ids.unshift(target);
  if (!ids.length) {
    select.replaceChildren(new Option(target || '未检测到模型', target));
    return;
  }
  select.replaceChildren(...ids.map((id) => new Option(id, id)));
  select.value = ids.includes(target) ? target : ids[0];
}

export function populateSearchSettings() {
  const settings = state.bootstrap.settings || {};
  const search = settings.search || {};
  const profiles = searchProfiles(search);
  const select = $('#searchProfileSelect');
  if (!select) return;
  select.replaceChildren(...profiles.map((profile) => new Option(profile.name || profile.endpoint || '未命名搜索 API', profile.id)));
  if (!profiles.length) select.append(new Option('尚未添加搜索 API', ''));
  const target = profiles.some((profile) => profile.id === search.provider_id)
    ? search.provider_id
    : (profiles[0]?.id || '');
  select.value = target;
  renderSearchProfileFields(profiles.find((profile) => profile.id === target) || {});
  $('#deleteSearchProfile').disabled = !target;
  // web_search 可用性诊断：是否已配置端点 + 是否为当前会话工具集可用（只读提示）
  const active = profiles.find((profile) => profile.id === target) || profiles[0] || null;
  const endpointConfigured = Boolean(active?.endpoint?.trim());
  const status = $('#searchAvailability');
  if (status) {
    status.textContent = endpointConfigured
      ? `web_search 可用性：端点已配置 ✓（${(active.endpoint || '').slice(0, 48)}）。只要 Agent 工具集包含 web_search，模型即可调用。`
      : `web_search 可用性：端点未配置 ✗ —— web_search 工具不会出现在工具清单中。请填写“端点 URL”并点击“测试搜索连接”。`;
  }
}

export function searchProfiles(search = state.bootstrap?.settings?.search || {}) {
  if (Array.isArray(search.profiles) && search.profiles.length) {
    return search.profiles.map((profile) => ({ ...profile }));
  }
  if (search.endpoint) {
    return [{
      id: 'legacy-search',
      name: '搜索 API',
      endpoint: search.endpoint,
      api_key: search.api_key || '',
      max_results: search.max_results || 5,
    }];
  }
  return [];
}

export function renderSearchProfileFields(profile) {
  $('#searchProfileName').value = profile.name || '';
  $('#searchEndpoint').value = profile.endpoint || '';
  $('#searchApiKey').value = profile.api_key || '';
  $('#searchMaxResults').value = profile.max_results || 5;
}

export function searchProfileFormValue(id = '') {
  return {
    id: id || `search_${Date.now().toString(36)}`,
    name: $('#searchProfileName')?.value.trim() || '搜索 API',
    endpoint: $('#searchEndpoint')?.value.trim() || '',
    api_key: $('#searchApiKey')?.value.trim() || '',
    max_results: Number($('#searchMaxResults')?.value || 5),
  };
}

export async function saveVisionSettings(options = {}) {
  const payload = {
    vision: {
      provider_model_key: $('#visionProvider')?.value || '',
      model: $('#visionModel')?.value || '',
      timeout_ms: Number($('#visionTimeout')?.value || 180000),
      max_images: Number($('#visionMaxImages')?.value || 4),
    },
  };
  try {
    const result = await api('/api/settings', { method: 'POST', body: payload });
    Object.assign(state.bootstrap.settings, result.settings);
    if (!options.quiet) toast('视觉设置已保存');
  } catch (error) {
    toast(`视觉设置保存失败：${error.message}`);
  }
}

export async function persistSearchProfiles(profiles, providerId, quiet = false) {
  const payload = { search: { provider_id: providerId || '', profiles } };
  const result = await api('/api/settings', { method: 'POST', body: payload });
  Object.assign(state.bootstrap.settings, result.settings);
  populateSearchSettings();
  if (!quiet) toast('搜索 API 已保存');
}

export async function saveSearchSettings(options = {}) {
  const search = state.bootstrap.settings.search || {};
  const profiles = searchProfiles(search);
  let id = $('#searchProfileSelect')?.value || '';
  const profile = searchProfileFormValue(id);
  id = profile.id;
  const index = profiles.findIndex((item) => item.id === id);
  if (index >= 0) profiles[index] = profile;
  else profiles.push(profile);
  await persistSearchProfiles(profiles, id, options.quiet === true);
}

export function addSearchProfile() {
  const search = state.bootstrap.settings.search || {};
  const profiles = searchProfiles(search);
  const profile = { id: `search_${Date.now().toString(36)}`, name: '新搜索 API', endpoint: '', api_key: '', max_results: 5 };
  profiles.push(profile);
  state.bootstrap.settings.search = { provider_id: profile.id, profiles };
  populateSearchSettings();
  $('#searchProfileName').select();
}

export async function deleteSearchProfile() {
  const id = $('#searchProfileSelect')?.value || '';
  if (!id) return;
  const search = state.bootstrap.settings.search || {};
  const profiles = searchProfiles(search);
  const current = profiles.find((profile) => profile.id === id);
  if (!confirm(`删除搜索 API“${current?.name || ''}”？`)) return;
  const remaining = profiles.filter((profile) => profile.id !== id);
  await persistSearchProfiles(remaining, remaining[0]?.id || '');
}

export async function testVisionCapability(probe) {
  const el = $('#visionTestResult');
  if (el) el.textContent = '测试中…';
  try {
    const result = await api('/api/vision/test', {
      method: 'POST',
      body: {
        provider_model_key: $('#visionProvider')?.value || '',
        model: $('#visionModel')?.value || '',
        probe,
      },
    });
    if (el) {
      const label = '视觉识别';
      const errors = {
        connection: '服务连接失败',
        text_inference: '文本推理失败',
        image_load: '图片加载失败',
        vision_capability: '视觉能力不可用',
        unknown: '未知错误',
      };
      el.textContent = result.ok
        ? `${label}可用（延迟 ${result.latency_ms ?? '?'}ms，${result.backend || result.model || ''}）`
        : `${label}不可用 [${errors[result.error_kind] || errors.unknown}]：${result.reason || ''}${result.hint ? `；${result.hint}` : ''}`;
    }
  } catch (error) {
    if (el) el.textContent = `测试失败：${error.message}`;
  }
}

export async function testVisionConnection() {
  return testVisionCapability('vision');
}

export async function testSearchConnection() {
  const el = $('#searchTestResult');
  if (el) el.textContent = '测试中…';
  try {
    const result = await api('/api/search/test', {
      method: 'POST',
      body: searchProfileFormValue($('#searchProfileSelect')?.value || ''),
    });
    if (el) el.textContent = result.ok ? `可用（provider=${result.provider || ''}）` : `不可用：${result.reason || ''}`;
  } catch (error) {
    if (el) el.textContent = `测试失败：${error.message}`;
  }
}

// ---- Agent 管理 ----

export async function refreshAgentsFromServer() {
  const data = await api('/api/agents');
  state.bootstrap.agents = data.agents || [];
  state.bootstrap.default_agent_id = data.default_agent_id || 'master';
}

// 卡片上的提示词摘要长度（超出截断，完整内容在弹层里看）。
const AGENT_PROMPT_PREVIEW_LIMIT = 140;

// 弹层里新选的头像文件（保存时才上传；新建 Agent 此时还没有 id，必须延后到保存后）。
let agentAvatarFile = null;
// 「复制为新 Agent」要带走的头像字形：内置 Agent 的 emoji 头像存在 agent.avatar 里，
// 但新建 id 不在 built_in_agent_ids() 中，后端取不到出厂兜底值会落成空串，必须显式带上。
let pendingDuplicateAvatar = '';

// 上传头像的 URL（内置 Agent 的 emoji 头像走 agentAvatarEmoji，不在这里）。
export function agentAvatarUrl(agent) {
  return agentAvatarSrc(agent);
}

function agentCardMarkup(agent) {
  const id = escapeHtml(agent.id || '');
  const name = escapeHtml(agent.name || '未命名 Agent');
  const skills = Array.isArray(agent.skill_ids) ? agent.skill_ids.length : 0;
  const prompt = String(agent.system_prompt || '').trim();
  const preview = prompt.length > AGENT_PROMPT_PREVIEW_LIMIT
    ? `${prompt.slice(0, AGENT_PROMPT_PREVIEW_LIMIT)}…`
    : prompt;
  const avatar = agentAvatarUrl(agent);
  // 内置 Agent 用 emoji 当头像（avatar 字段存字形）；上传过图片的走 <img>。两者互斥。
  const avatarEmoji = agentAvatarEmoji(agent);
  const avatarHtml = avatar
    ? `<img class="agent-card-avatar" src="${escapeHtml(avatar)}" alt="">`
    : (avatarEmoji ? `<span class="agent-card-avatar agent-card-avatar-emoji">${escapeHtml(avatarEmoji)}</span>` : '');
  // 卡片上不再标「默认」角标、也不给默认 Agent 加高亮：默认项由顶栏 Agent 选择器体现，
  // 卡片上一旦有强调色/角标，会被误读成"当前选中/正在编辑的那一个"。
  const badges = [
    agent.built_in ? '<span class="agent-card-tag">内置</span>' : '',
  ].join('');
  // 卡片上把「这份配置有什么」摆成看得见的数字：原来只有一段灰色提示词摘要，
  // 用户会当成静态说明，意识不到提示词 / 工具集 / 固定 Skill 都是能改的。
  const promptChars = prompt.length;
  const toolSetName = toolScopeLabel(agent.tool_scope);
  return `
    <div class="agent-card" data-agent-card="${id}" role="button" tabindex="0" aria-label="编辑 ${name}">
      ${agent.built_in ? '' : `<button class="agent-card-delete" type="button" data-agent-delete="${id}" title="删除 ${name}" aria-label="删除 ${name}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"></path></svg></button>`}
      <span class="agent-card-name" title="${name}">${avatarHtml}${name}</span>
      <span class="agent-card-meta">${skills ? `${skills} 个固定 Skill` : '无固定 Skill'} · 提示词 ${promptChars} 字</span>
      <span class="agent-card-tools" title="该 Agent 的工具集：${escapeHtml(toolSetName)}">工具集：${escapeHtml(toolSetName)}</span>
      <p class="agent-card-prompt">${preview ? escapeHtml(preview) : '未设置系统提示词'}</p>
      <span class="agent-card-foot">${badges}<span class="agent-card-edit-cue" aria-hidden="true">✎ 编辑</span></span>
    </div>`;
}

export async function renderAgentManager() {
  const list = $('#agentCards');
  if (!list) return;
  // 卡片要显示「工具集：预设名」，先确保工具目录已加载（只拉一次，失败下次再试）。
  await ensureToolCatalog();
  const agents = state.bootstrap?.agents || [];
  // 「新增 Agent」卡片固定排在最后一张（列表为空时它就是唯一一张卡）。
  list.innerHTML = agents.map((agent) => agentCardMarkup(agent)).join('') + `
    <button type="button" class="agent-card agent-card-add" data-agent-add>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"></path></svg>
      <span>新增 Agent</span>
    </button>`;
}

export function openAgentCard(agentId) {
  const agent = (state.bootstrap?.agents || []).find((item) => item.id === agentId);
  if (!agent) return;
  showAgentForm(agent);
}

// 「复制为新 Agent」：带当前名称、系统提示词、工具集与固定 Skill 新建一份。
// 关键：必须走 showAgentForm(agent)（agentFormIsNew=false）——若按「新建」填充，
// renderAgentToolPicker() 会把工具范围换成后端的标准模式默认集，副本就和原 Agent 不一样了。
// 这里只在提交前把 #agentFormId 留空，让 /api/agents 分配一个新的持久化 id。
export function duplicateAgent() {
  const id = $('#agentFormId')?.value.trim() || '';
  const agent = (state.bootstrap?.agents || []).find((item) => item.id === id);
  if (!agent) { toast('先打开一个已有的 Agent，再复制'); return; }
  showAgentForm(agent);
  pendingDuplicateAvatar = String(agent.avatar || '').trim();
  $('#agentFormId').value = '';
  $('#agentName').value = `${agent.name || 'Agent'} 副本`;
  $('#agentDialogTitle').textContent = '复制为新 Agent';
  $('#agentDialogSubtitle').textContent = '保存后自动分配 ID（不会改动原 Agent）';
  toast('已带入原 Agent 的配置；改个名字后点「保存 Agent」');
}

// Agent 弹层分区切换（基本 / 系统提示词 / 固定 Skill / 工具集）。
// 四块面板都留在 DOM 里、只切 hidden —— 切页不丢勾选与已输入内容；快捷提示词面板随切页收起。
export function switchAgentTab(name) {
  $$('.agent-tabs button[data-agent-tab]').forEach((button) => {
    const active = button.dataset.agentTab === name;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  $$('.agent-tab-panel').forEach((panel) => { panel.hidden = panel.dataset.agentPanel !== name; });
  closeAgentPromptPresetPanel();
}

export function updateAgentSkillTabCount() {
  const count = $('#agentSkillTabCount');
  if (count) count.textContent = String(state.agentFormSkillIds.length);
}

export function renderAgentSkillPicker() {
  const list = $('#agentSkillList');
  if (!list) return;
  const skills = state.bootstrap?.skills || [];
  // 与工具集同款卡片：勾选框 + 名称 + 两行说明（.skill-card，不复用技能页的 .skill-item 列表样式）。
  list.innerHTML = skills.map((skill) => `
    <label class="skill-card">
      <input type="checkbox" value="${skill.id}" ${state.agentFormSkillIds.includes(skill.id) ? 'checked' : ''}>
      <span><b>${escapeHtml(skill.name)}</b><p>${escapeHtml(skill.description)}</p></span>
    </label>`).join('') || '<p class="activity">暂无可用 Skill</p>';
  updateAgentSkillTabCount();
}

export function showAgentForm(agent = null) {
  // 每次打开表单都清掉「复制待带走的头像」：取消复制后不能把上一个 Agent 的头像带给下一个新建。
  pendingDuplicateAvatar = '';
  $('#agentFormId').value = agent?.id || '';
  $('#agentName').value = agent?.name || '';
  $('#agentSystemPromptEdit').value = agent?.system_prompt || '';
  state.agentFormSkillIds = agent?.skill_ids ? [...agent.skill_ids] : [];
  state.agentFormIsNew = !agent;
  state.agentFormToolScope = agent?.tool_scope ? [...agent.tool_scope] : [];
  // 单独授权：与 tool_scope 分开存放。旧数据没有这个键就是「一项都没授权」。
  state.agentFormToolOptIns = Array.isArray(agent?.tool_opt_ins) ? [...agent.tool_opt_ins] : [];
  state.agentFormUnknownTools = [];
  // 旧 Agent 的 tool_scope 为空 = 不限制（运行时全放行，且以后新增的工具自动纳入）。
  // 界面上按“全选”展示，但只要用户没动过勾选就仍以空数组保存，避免被固化成死列表。
  state.agentFormUnrestricted = Boolean(agent) && !state.agentFormToolScope.length;
  state.agentFormScopeTouched = false;
  // 搜索框每次打开表单复位（否则会残留上一次的关键词，只看到过滤后的工具）。
  state.agentToolFilter = '';
  const toolFilter = $('#agentToolFilter');
  if (toolFilter) toolFilter.value = '';
  // 表单每次打开由 renderAgentToolPicker 重建预设下拉框与模板行；
  // 「存为模板」控件随下方勾选实时显隐（自定义组合时出现）。
  renderAgentSkillPicker();
  renderAgentToolPicker();
  // 快捷提示词面板每次打开表单收起并重建列表（套用结果只进文本框，保存 Agent 才落库）。
  closeAgentPromptPresetPanel();
  renderAgentPromptPresetList();
  // 分区复位到「基本」：避免上一次停留的页残留观感。
  switchAgentTab('basic');
  $('#agentError').textContent = '';
  // 卡片点开即编辑；ID 由后台分配，只在副标题里显示已有 ID 供核对。
  agentAvatarFile = null;
  const existingAvatar = agentAvatarUrl(agent);
  const avatarPreview = $('#agentAvatarPreview');
  if (avatarPreview) {
    avatarPreview.hidden = !existingAvatar;
    avatarPreview.src = existingAvatar;
    avatarPreview.title = existingAvatar ? '当前头像' : '';
  }
  // emoji 头像（内置 Agent）用一个文本节点预览：<img> 画不出字形。
  const existingEmoji = agentAvatarEmoji(agent);
  const emojiPreview = $('#agentAvatarEmojiPreview');
  if (emojiPreview) {
    emojiPreview.hidden = !existingEmoji;
    emojiPreview.textContent = existingEmoji;
  }
  $('#agentDialogTitle').textContent = state.agentFormIsNew ? '新增 Agent' : (agent?.name || 'Agent 设置');
  $('#agentDialogSubtitle').textContent = state.agentFormIsNew
    ? '保存后自动分配 ID'
    : `Agent ID：${agent?.id || ''}`;
  const dialog = $('#agentDialog');
  if (dialog && !dialog.open) dialog.showModal();
  // 弹层确实打开后才聚焦：往关闭的弹层里 focus() 会让浏览器把文档滚到弹层所在位置（幽灵面板/整页
  // 偏移都由它触发），也避免将来弹层取消失败时把页面滚走。
  if (!dialog || dialog.open) $('#agentName').focus();
}

// 「自定义头像」：选图后只做本地预览，保存 Agent 时才真正上传（新建时还没有 id）。
export function pickAgentAvatar() {
  $('#agentAvatarFileInput')?.click();
}

export function handleAgentAvatarFile(file) {
  if (!file) return;
  if (!String(file.type || '').startsWith('image/')) {
    toast('请选择图片文件（PNG / JPG / WebP）');
    return;
  }
  agentAvatarFile = file;
  const preview = $('#agentAvatarPreview');
  if (preview) {
    preview.hidden = false;
    preview.src = URL.createObjectURL(file);
    preview.title = `待保存：${file.name || '头像'}`;
  }
  // 选了新图就顶掉 emoji 头像：保存后 avatar 字段会变成文件名，字形预览必须同步收起。
  const emojiPreview = $('#agentAvatarEmojiPreview');
  if (emojiPreview) {
    emojiPreview.hidden = true;
    emojiPreview.textContent = '';
  }
  toast('头像已选择，点「保存 Agent」后生效');
}

// Agent 设置：工具选择的联动规则。创建者工具依赖其查询工具（与后端
// JOB_CREATOR_TOOL_DEPS / 依赖闭包保持一致）。选中创建者时自动带上查询工具；
// 取消某个查询工具时，若仍有选中的创建者依赖它，则同步取消该创建者，保证
// “创建者被允许 ⇔ 其描述里让你查询的工具也被允许”的 invariant 不被打破。
export const AGENT_TOOL_DEP_RULES = {
  run_in_background: ['job_output', 'job_status', 'job_wait', 'job_kill'],
  subagent: ['job_output'],
  subagent_spawn: ['job_output'],
  comfyui_batch: ['job_output', 'job_status', 'job_wait'],
};

// 互斥组：同一组里只能勾选一个工具（与后端 naiba/run/session.py 的
// MUTUALLY_EXCLUSIVE_TOOL_GROUPS 逐字镜像 —— 改一边必须改另一边）。
// 子代理的两种上下文模式就是这一组：subagent 继承会话历史（fork）/ subagent_spawn
// 干净上下文（spawn）。组内**排前者**是保留方向（fork 选错只是费钱，反过来丢上下文
// 是质量事故），批量勾选（分类全选）冲突时按它归一。
export const AGENT_TOOL_MUTEX_GROUPS = [['subagent', 'subagent_spawn']];

// 工具 → 同组其它工具（勾一个就取消另一个）。
const MUTEX_RIVALS = new Map();
for (const group of AGENT_TOOL_MUTEX_GROUPS) {
  for (const name of group) MUTEX_RIVALS.set(name, group.filter((n) => n !== name));
}

// 互斥归一：两个都在时只留组内排前者（与后端 normalize_tool_mutex 同口径）。
export function normalizeToolMutex(scope) {
  const result = new Set(scope || []);
  for (const group of AGENT_TOOL_MUTEX_GROUPS) {
    const present = group.filter((name) => result.has(name));
    present.slice(1).forEach((name) => result.delete(name));
  }
  return [...result];
}

export function applyAgentToolDependency(scope, changedTool, checked, { applyMutex = true } = {}) {
  const result = new Set(scope);
  if (checked) {
    result.add(changedTool);
    const deps = AGENT_TOOL_DEP_RULES[changedTool];
    if (deps) deps.forEach((dep) => result.add(dep));
    // 互斥：单点勾选时以用户刚点的这个为准（批量全选走 normalizeToolMutex，
    // 那里按组内排前者保留 fork —— 全选没有"用户想选哪个"的语义）。
    if (applyMutex) (MUTEX_RIVALS.get(changedTool) || []).forEach((rival) => result.delete(rival));
  } else {
    result.delete(changedTool);
    // 取消的若是某创建者必需的查询工具，则把这些创建者也一并取消。
    for (const [creator, deps] of Object.entries(AGENT_TOOL_DEP_RULES)) {
      if (deps.includes(changedTool) && result.has(creator)) result.delete(creator);
    }
  }
  return [...result];
}

// 把工具集补齐依赖闭包 + 互斥归一：选中创建者工具时自动带上它依赖的查询工具；
// 互斥组冲突时只留排前者。与后端依赖闭包/互斥归一保持一致，保证这里勾选的状态
// 就是运行时会放行的 allowed_tools。
export function normalizeToolScope(scope) {
  const result = new Set(scope || []);
  for (const [creator, deps] of Object.entries(AGENT_TOOL_DEP_RULES)) {
    if (result.has(creator)) deps.forEach((dep) => result.add(dep));
  }
  return normalizeToolMutex([...result]);
}

// 批量勾选（分类/二级分组全选）后的互斥提示：整组全选会同时命中互斥的两个子代理工具，
// 这里按「保留组内排前者」归一，并提示一次 —— 否则用户看不出为什么少勾了一个。
function notifyToolMutexDrop(before, after) {
  const dropped = (before || []).filter((name) => !after.includes(name));
  if (!dropped.length) return;
  toast('子 Agent 有两种上下文模式，互斥只能开一个：已保留 subagent（继承会话历史）');
}

// —— 工具集：卡片态（内置预设 + 我的工具集）↔ 编辑态 ——
// 两态同框叠放、弹层高度固定：点任意卡片（含「添加」卡）都先按一下再向上滑出，工具列表从下方滑入。

// 一套工具（Agent 的 tool_scope 或工具集的 tools）参与匹配前的归一：滤掉「当前未注册」的幽灵名
// （退役工具、掉线的 MCP 工具）。matchToolScope / toolScopeLabel / 删除工具集前的引用判定
// 都走它，匹配口径只有这一处：幽灵名算进去只会让同一套工具因为几个死名字匹配不上。
function matchableTools(list) {
  const raw = Array.isArray(list) ? list.filter(Boolean) : [];
  const known = knownToolNames();
  return known.size ? raw.filter((name) => known.has(name)) : raw;
}

// 当前工具集命中哪张卡片：内置预设优先，其次「我的工具集」；都不匹配返回 null。
export function matchToolScope(scope) {
  const current = new Set(matchableTools(scope));
  const same = (tools) => tools.length === current.size && tools.every((t) => current.has(t));
  const preset = (state.toolCatalog?.presets || []).find((item) => same(item.tools || []));
  if (preset) return { kind: 'preset', id: preset.id, name: preset.name, tools: preset.tools || [] };
  const template = loadToolTemplates().find((item) => same(usableTemplateTools(item)));
  if (template) return { kind: 'template', id: template.id, name: template.name, tools: template.tools || [] };
  return null;
}

export function matchToolPreset() {
  return matchToolScope(state.agentFormToolScope);
}

// 「指名出卡」显示后缀（只影响显示，不参与任何匹配判定）。
// 六个内置 Agent 的出厂工具集 = 对应预设 + show_media，因此它们在卡片上不该显示成
// 「自定义 · N 个工具」——那会让人以为工具集坏了。识别规则是**只用于显示**的：
//   · 整套精确命中预设 / 我的工具集        → 原名；
//   · 去掉 show_media 后精确命中           → 「原名 + 指名出卡」；
//   · 其余                                 → 自定义 · N 个工具。
// why 不给 matchToolScope 放宽：卡片高亮、套用前的覆盖确认、删除工具集前的引用判定
// 都必须保持**精确匹配**语义——否则「标准模式 + 指名出卡」会被当成标准模式，
// 点回标准卡时不弹确认就静默丢掉 show_media。
const SHOW_MEDIA_TOOL = 'show_media';
const SHOW_MEDIA_LABEL = '指名出卡';

function displayScopeMatch(scope) {
  const exact = matchToolScope(scope);
  if (exact) return exact;
  const raw = Array.isArray(scope) ? scope.filter(Boolean) : [];
  if (!raw.includes(SHOW_MEDIA_TOOL)) return null;
  const base = matchToolScope(raw.filter((name) => name !== SHOW_MEDIA_TOOL));
  if (!base) return null;
  return { ...base, name: `${base.name} + ${SHOW_MEDIA_LABEL}` };
}

// 某个工具集（Agent 的 tool_scope）对应的名称：预设名 → 我的工具集名 → 未限制 / 自定义。
// Agent 卡片用它在「固定 Skill」下方显示这一栏，一眼看出这个 Agent 开的是哪套工具。
export function toolScopeLabel(scope) {
  const raw = Array.isArray(scope) ? scope.filter(Boolean) : [];
  if (!raw.length) return '未限制（全部工具）';
  const tools = matchableTools(raw);
  if (!tools.length) return `自定义 · ${raw.length} 个工具`;
  const matched = displayScopeMatch(raw);
  if (matched) return matched.name;
  return `自定义 · ${tools.length} 个工具`;
}

function toolSetSummary() {
  if (state.agentFormUnrestricted && !state.agentFormScopeTouched) {
    return '当前：未限制（等同全能，以后新增的工具自动包含）';
  }
  const total = state.agentFormToolScope.length;
  const matched = displayScopeMatch(state.agentFormToolScope);
  if (matched) return `当前：${matched.name} · ${total} 个工具`;
  return `当前：自定义（未保存）· ${total} 个工具`;
}

// 卡片态渲染：4 张内置预设（只读）+ 我的工具集（可删）+ 末尾「添加」卡 + 一行摘要。
// 模板下拉：内置预设 / 我的工具集分两组。下拉是「选一套模板来套用」的**动作入口**，
// 不表示当前绑定了哪套 —— Agent 落库只有 tool_scope，没有 preset_id，本来就没有绑定关系
// （连「谁在用这套模板」都是反向比内容猜的，见 toolTemplateUsedByAgents）。
// 所以没有 is-active / is-picked，收起时永远停在占位 option。
export function renderAgentToolPresetCards() {
  const select = $('#agentToolPresetCards');
  if (!select) return;
  const presetOptions = (state.toolCatalog?.presets || []).map((preset) => {
    const count = (preset.tools || []).length;
    return `<option value="preset:${escapeHtml(preset.id)}" data-tool-preset-card="${escapeHtml(preset.id)}"
      title="${escapeHtml(preset.desc || preset.name || '')}">${escapeHtml(preset.name)} · ${count} 个工具</option>`;
  }).join('');
  const templateOptions = loadToolTemplates().map((template) => {
    const usable = usableTemplateTools(template);
    return `<option value="template:${escapeHtml(template.id)}" data-tool-template-card="${escapeHtml(template.id)}"
      title="${escapeHtml(usable.join('、') || '工具已全部失效')}">${escapeHtml(template.name)} · ${usable.length} 个工具</option>`;
  }).join('');
  select.innerHTML = '<option value="">套用工具集模板…</option>' +
    (presetOptions ? `<optgroup label="内置预设">${presetOptions}</optgroup>` : '') +
    (templateOptions ? `<optgroup label="我的工具集">${templateOptions}</optgroup>` : '');
  select.value = '';
  // 「我的工具集」的删除入口：只在刚载入某套模板（editingId 非空）时出现，避免误删。
  const del = $('#deleteAgentToolTemplate');
  if (del) del.hidden = !String(state.agentToolEditingId || '');
  const summary = $('#agentToolPresetState');
  if (summary) summary.textContent = toolSetSummary();
  renderAgentToolPeek();
  updateToolCounter();
}

// 当前已选工具按分类摊平：[{ name: 分类名, tools: [工具名…] }]。
// 卡片态把它直接列在摘要下面 —— 已配好的 Agent 再次打开时，先看清「用了什么」再谈要不要改。
// 依赖工具目录的 groups（`group.tools` 含 MCP 二级分组的成员），目录里没归类的兜底进「其他」。
export function toolScopeBreakdown() {
  const scope = state.agentFormToolScope || [];
  if (!scope.length) return [];
  const selected = new Set(scope);
  const placed = new Set();
  const rows = [];
  for (const group of state.toolCatalog?.groups || []) {
    const tools = (group.tools || []).filter((name) => selected.has(name));
    if (!tools.length) continue;
    tools.forEach((name) => placed.add(name));
    rows.push({ name: group.name, tools });
  }
  const rest = scope.filter((name) => !placed.has(name));
  if (rest.length) rows.push({ name: '其他', tools: rest });
  return rows;
}

// 只读清单：分组名 + 该组用到的工具名（顿号连接）。工具名多时靠容器滚动，不撑破弹层。
export function renderAgentToolPeek() {
  const box = $('#agentToolPeekList');
  if (!box) return;
  const rows = toolScopeBreakdown();
  if (!rows.length) {
    box.innerHTML = '<p class="tool-peek-empty">当前没有勾选任何工具（未限制 = 全部工具）。</p>';
    return;
  }
  const unknown = state.agentFormUnknownTools || [];
  box.innerHTML = rows.map((row) => `<div class="tool-peek-group">
      <b>${escapeHtml(row.name)}</b>
      <span>${escapeHtml(row.tools.join('、'))}</span>
    </div>`).join('') + (unknown.length
    ? `<div class="tool-peek-group is-unknown"><b>已失效</b><span>${escapeHtml(unknown.join('、'))}</span></div>`
    : '');
}

// 同屏后这份只读清单默认收起：下面就是可编辑的分组勾选清单，同一份信息不摆两遍。
// 想核对「按分类摊开」时点「展开清单」临时展开，动作不跨表单残留。
export function resetAgentToolPeek() {
  const box = $('#agentToolPeekList');
  if (box) box.hidden = true;
  const btn = $('#toggleAgentToolPeek');
  if (btn) {
    btn.textContent = '展开清单';
    btn.setAttribute('aria-expanded', 'false');
  }
}

export function toggleAgentToolPeek() {
  const box = $('#agentToolPeekList');
  if (!box) return;
  const show = box.hidden;
  box.hidden = !show;
  const btn = $('#toggleAgentToolPeek');
  if (btn) {
    btn.textContent = show ? '收起清单' : '展开清单';
    btn.setAttribute('aria-expanded', show ? 'true' : 'false');
  }
}

// 勾选变化时刷新：两态同屏后摘要、计数与模板下拉都要更新（下拉复位占位，不保留选中态）。
export function updateToolPresetUI() {
  renderAgentToolPresetCards();
}

export function updateToolCounter() {
  const allTools = state.toolCatalog?.tools || [];
  const optInCount = allTools.filter((tool) => tool.opt_in).length;
  const total = allTools.length - optInCount;
  const counter = $('#agentToolCount');
  const unrestricted = state.agentFormUnrestricted && !state.agentFormScopeTouched;
  // 计数分开写：普通工具的「已选 N / 总数」与「单独授权 K 项」是两条独立通道，
  // 合成一个分母会让人以为 opt-in 也被全选了。
  const optInSuffix = optInCount ? ` · 单独授权 ${(state.agentFormToolOptIns || []).length} 项` : '';
  if (counter) {
    counter.textContent = (unrestricted
      ? `全部 ${total} 个（未限制）`
      : `已选 ${state.agentFormToolScope.length} / ${total} 个工具`) + optInSuffix;
  }
  // 分区标签上的计数：切到别的页也能一眼看到勾了多少。
  const tabCount = $('#agentToolTabCount');
  if (tabCount) {
    tabCount.textContent = unrestricted
      ? `${total}/${total}`
      : `${state.agentFormToolScope.length}/${total}`;
  }
  updateToolOnlySelectedButton(unrestricted ? total : state.agentFormToolScope.length);
}

// 「只看已选 N」按钮：数量随勾选实时变（它是编辑态里核对"这一套到底开了什么"的入口）。
export function updateToolOnlySelectedButton(count) {
  const btn = $('#agentToolOnlySelected');
  if (!btn) return;
  const total = typeof count === 'number' ? count : (state.agentFormToolScope || []).length;
  btn.textContent = `只看已选 ${total}`;
  btn.setAttribute('aria-pressed', state.agentToolOnlySelected ? 'true' : 'false');
  btn.classList.toggle('is-active', Boolean(state.agentToolOnlySelected));
}

export function toggleToolOnlySelected() {
  state.agentToolOnlySelected = !state.agentToolOnlySelected;
  // 两份清单互斥：只看已选时搜索框不参与（否则两份过滤叠加，结果没人看得懂）。
  if (state.agentToolOnlySelected) {
    state.agentToolFilter = '';
    const filter = $('#agentToolFilter');
    if (filter) filter.value = '';
  }
  renderToolScopeList();
}

// 两态同屏：模板下拉/摘要区与分组勾选清单始终同时可见，不再互斥切换、不再有滑入滑出。
// 保留函数名与全部调用点（打开表单 / 关闭编辑器 / 套用模板），只是不再隐藏任何一方。
function swapToolView(_editing) {
  const view = $('#agentToolPresetView');
  const editor = $('#agentToolEditor');
  if (!view || !editor) return;
  view.hidden = false;
  editor.hidden = false;
}

// 进入编辑态：
//   内置预设卡 → 载入该预设的工具（走依赖闭包）、命名栏预填预设名、保存时另存为「我的工具集」；
//   我的工具集卡 → 载入该套工具、命名栏预填它的名字、保存时原地更新；
//   「添加」卡 → 以**当前勾选**为底稿（未限制时 = 当前目录全量）、命名栏留空（留空自动命名）。
//   同屏后「只改当前这套勾选」不需要任何入口：勾选框常驻，直接勾即可，不会覆盖。
export function openAgentToolEditor({ presetId = '', templateId = '' } = {}) {
  const presets = state.toolCatalog?.presets || [];
  const preset = presetId ? presets.find((item) => item.id === presetId) : null;
  const template = templateId
    ? loadToolTemplates().find((item) => item.id === templateId) : null;
  const base = preset || null;
  state.agentToolEditingId = template ? template.id : '';
  if (base) {
    setAgentToolScope(normalizeToolScope(base.tools || []));
  } else if (template) {
    const tools = usableTemplateTools(template);
    if (!tools.length) {
      toast('该工具集里的工具当前都已不存在，未载入');
      return;
    }
    setAgentToolScope(normalizeToolScope(tools));
  } else {
    // 「添加」卡：底稿就是当前勾选的快照（浅拷贝，之后勾选怎么变都不回头改这份底稿）。
    setAgentToolScope(normalizeToolScope([...state.agentFormToolScope]));
  }
  const nameInput = $('#agentToolSetName');
  // 命名栏只预填「被点的那张卡」的名字；「添加」卡没有名字，留空（保存时自动命名）。
  if (nameInput) nameInput.value = preset ? preset.name : (template ? template.name : '');
  enterToolEditorView();
  nameInput?.focus();
  nameInput?.select();
}

// 进入编辑态的共同收尾：清搜索词、按当前模式重画列表、滑入编辑区。
// 从卡片进入 = 分组视图（要看全量、要动手改）；「只看已选」由开关单独切换。
function enterToolEditorView({ onlySelected = false } = {}) {
  state.agentToolFilter = '';
  state.agentToolOnlySelected = onlySelected;
  const filter = $('#agentToolFilter');
  if (filter) filter.value = '';
  renderToolScopeList();
  swapToolView(true);
}

// 当前勾选是不是「还没存成卡片的自定义组合」——点任何卡片都会把它整份换掉的那种。
// 未限制（空表）与已命中某张卡片的组合点卡无损（后者载入的就是同一套），都不算。
function isUnsavedCustomScope() {
  const unrestricted = state.agentFormUnrestricted && !state.agentFormScopeTouched;
  return (state.agentFormToolScope || []).length > 0 && !unrestricted && !matchToolPreset();
}

// 点卡片进编辑态前的防误触：只有「自定义未保存」才拦一次，取消 = 留在卡片态、勾选分毫不动。
// 「添加」卡以当前勾选为底稿、不覆盖任何东西，所以不经过这里（见 handleAgentToolPresetCardsClick）。
export function confirmToolScopeOverwrite() {
  if (!isUnsavedCustomScope()) return true;
  return confirm('当前的自定义工具组合还没有保存成工具集卡片，套用其它工具集会替换现在勾选的全部工具。继续吗？');
}

export function closeAgentToolEditor() {
  state.agentToolEditingId = '';
  // 回到卡片态：下次点卡片重新从分组视图开始（「只看已选」只在当前这次编辑里生效）。
  state.agentToolOnlySelected = false;
  swapToolView(false);
  resetAgentToolPeek();
  renderAgentToolPresetCards();
}

// 保存工具集：写入后端「我的工具集」（编辑中的原地更新），当前勾选已经是表单里的值，无需再套用。
export async function saveAgentToolSet() {
  const known = knownToolNames();
  const tools = normalizeToolMutex(state.agentFormToolScope.filter((name) => known.has(name)));
  if (!tools.length) {
    toast('还没勾选任何工具，先选几个再保存');
    return;
  }
  const nameInput = $('#agentToolSetName');
  const raw = String(nameInput?.value || '').trim();
  const now = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  const name = raw || `自定义组合 ${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`;
  const editingId = String(state.agentToolEditingId || '');
  try {
    await api('/api/tool_sets', {
      method: 'POST',
      body: { id: editingId, name, tools },
    });
  } catch (error) {
    toast(`保存工具集失败：${error.message}`);
    return;
  }
  await refreshToolTemplates();
  if (nameInput) nameInput.value = '';
  closeAgentToolEditor();
  toast(editingId ? `已更新工具集「${name}」` : `已保存工具集「${name}」`);
}

// 模板区按钮委托：「添加自定义工具集」以当前勾选为底稿另存；「删除工具集」删刚载入的那套。
// 选模板套用已改由 <select> 的 change 处理（见 handleAgentToolPresetSelectChange）。
export function handleAgentToolPresetCardsClick(event) {
  const del = event.target.closest('[data-tool-template-del]');
  if (del) {
    event.stopPropagation();
    const id = String(state.agentToolEditingId || '');
    if (id) void deleteToolTemplate(id);
    return;
  }
  const add = event.target.closest('[data-tool-preset-add]');
  if (add) {
    // 「添加」以当前勾选为底稿，不覆盖任何东西，所以不经过 confirmToolScopeOverwrite。
    openAgentToolEditor({});
  }
}

// 下拉选模板：选完立即复位到占位，不保留选中态（下拉是动作入口，不是状态选择器）。
// 防误触：预设 / 我的工具集都会整份覆盖当前勾选，仅在「未保存的自定义组合」时先确认。
export function handleAgentToolPresetSelectChange(event) {
  const value = String(event.target.value || '');
  event.target.value = '';
  if (!value) return;
  if (!confirmToolScopeOverwrite()) return;
  const sep = value.indexOf(':');
  if (sep < 0) return;
  const kind = value.slice(0, sep);
  const id = value.slice(sep + 1);
  if (kind === 'template') { openAgentToolEditor({ templateId: id }); return; }
  if (kind === 'preset') openAgentToolEditor({ presetId: id });
}

// —— 我的工具集：把任意自定义组合存成命名工具集，之后在别的 Agent 表单里点一下卡片即可套用。
// 存后端（config.json 的 tool_sets），**不再用 localStorage**：冻结版 pywebview 默认
// private_mode=True，WebView2 的 localStorage 每次退出都会被清空，用户保存的工具集会凭空消失。
// 老版本存在 localStorage 的数据由 migrateLegacyToolTemplates() 一次性搬到后端。

export const TOOL_TEMPLATE_STORE = 'naiba.agentToolTemplates';
let toolTemplatesMigrated = false;

export function loadToolTemplates() {
  return Array.isArray(state.toolTemplates) ? state.toolTemplates : [];
}

// 老数据（localStorage 时代）一次性搬到后端：只在后端还没有任何工具集时执行，搬完删掉旧键。
export async function migrateLegacyToolTemplates() {
  if (toolTemplatesMigrated) return;
  toolTemplatesMigrated = true;
  let legacy = [];
  try {
    const raw = JSON.parse(localStorage.getItem(TOOL_TEMPLATE_STORE) || '[]');
    legacy = Array.isArray(raw) ? raw : [];
  } catch (_error) {
    legacy = [];
  }
  if (!legacy.length) return;
  if (loadToolTemplates().length) {
    try { localStorage.removeItem(TOOL_TEMPLATE_STORE); } catch (_error) { /* 忽略 */ }
    return;
  }
  for (const item of legacy) {
    const tools = Array.isArray(item?.tools) ? item.tools : [];
    if (!tools.length) continue;
    try {
      await api('/api/tool_sets', {
        method: 'POST',
        body: { name: String(item.name || ''), tools },
      });
    } catch (error) {
      toast(`旧工具集「${item.name || ''}」迁移失败：${error.message}`);
    }
  }
  try { localStorage.removeItem(TOOL_TEMPLATE_STORE); } catch (_error) { /* 忽略 */ }
  await refreshToolTemplates();
  renderAgentToolPresetCards();
}

// 从后端拉一次最新列表（保存/删除后调用，保证多端一致）。
export async function refreshToolTemplates() {
  try {
    const data = await api('/api/tool_sets');
    state.toolTemplates = Array.isArray(data?.tool_sets) ? data.tool_sets : [];
  } catch (error) {
    toast(`工具集列表读取失败：${error.message}`);
  }
  return state.toolTemplates;
}

export function knownToolNames() {
  return new Set((state.toolCatalog?.tools || []).map((tool) => tool.name));
}

// 模板里可能存过已被移除的工具名：复刻时只应用当前目录里还存在的；
// 再过一遍互斥归一，防止老数据/手攒的模板把互斥的两个子代理工具都存进来。
export function usableTemplateTools(template) {
  const known = knownToolNames();
  return normalizeToolMutex((template.tools || []).filter((name) => known.has(name)));
}

// 这套「我的工具集」当前被哪些 Agent 用着：与 matchToolScope 同口径（都过 matchableTools 滤幽灵名后
// 做集合全等），未限制（空 tool_scope）不引用任何工具集、直接跳过。删除前把「谁在用」摆给用户看。
export function toolTemplateUsedByAgents(template, agents) {
  const usable = usableTemplateTools(template);
  if (!usable.length) return [];
  const same = new Set(usable);
  return (agents || [])
    .filter((agent) => {
      const tools = matchableTools(agent?.tool_scope);
      return tools.length > 0 && tools.length === same.size && tools.every((name) => same.has(name));
    })
    .map((agent) => ({ id: agent.id, name: agent.name || agent.id }));
}

export async function deleteToolTemplate(templateId) {
  const template = loadToolTemplates().find((item) => item.id === templateId);
  if (!template) return;
  // 删除不可逆，值得先拉一次最新 Agent 列表再判定「谁在用」：内存里的 state 可能停在别处改过之前。
  // 拉不到就用现有列表兜底，不阻断删除。
  try {
    await refreshAgentsFromServer();
  } catch (_error) { /* 忽略：引用提示是辅助信息，不该拦住删除 */ }
  const users = toolTemplateUsedByAgents(template, state.bootstrap?.agents || []);
  const lines = users.length
    ? `\n\n以下 ${users.length} 个 Agent 当前套用的正是这套工具：\n${users.map((agent) => `· ${agent.name}`).join('\n')}`
      + '\n\n删除只移除这张工具集卡片，不会改动这些 Agent 已保存的配置。'
    : '';
  if (!confirm(`确定删除工具集「${template.name}」吗？${lines}`)) return;
  try {
    await api(`/api/tool_sets/${encodeURIComponent(templateId)}`, { method: 'DELETE' });
  } catch (error) {
    toast(`删除工具集失败：${error.message}`);
    return;
  }
  await refreshToolTemplates();
  renderAgentToolPresetCards();
  toast('工具集已删除');
}

// 用户主动改动工具集时才走这里：标记 touched，并结束“不限制”状态
// （一旦手动选过，就按显式列表保存，不再退回空数组语义）。
export function setAgentToolScope(next) {
  state.agentFormToolScope = next;
  state.agentFormScopeTouched = true;
  state.agentFormUnrestricted = false;
}

// 旧配置里“当前未注册”的工具：保留并告知用户，可一键清除。
export function renderUnknownToolsHint() {
  const box = $('#agentToolUnknownHint');
  if (!box) return;
  const unknown = state.agentFormUnknownTools || [];
  if (!unknown.length) {
    box.hidden = true;
    box.textContent = '';
    return;
  }
  box.hidden = false;
  box.textContent = `旧配置里有 ${unknown.length} 个当前未注册的工具（${unknown.join('、')}），已原样保留，不影响使用。`;
  let btn = box.querySelector('button');
  if (!btn) {
    btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'control-button tiny';
    btn.textContent = '清除';
    btn.addEventListener('click', () => {
      state.agentFormUnknownTools = [];
      state.agentFormScopeTouched = true;
      renderUnknownToolsHint();
    });
    box.append(btn);
  }
}

export function setToolGroupCollapsed(groupEl, collapsed) {
  if (!groupEl) return;
  groupEl.classList.toggle('collapsed', collapsed);
  // 展开区统一包在 .agent-tool-group-body 里（单层网格，或"平铺 + MCP 二级分组"两种形态）。
  const body = groupEl.querySelector('.agent-tool-group-body');
  if (body) body.hidden = collapsed;
}

export function toggleToolGroup(groupEl) {
  setToolGroupCollapsed(groupEl, !groupEl.classList.contains('collapsed'));
}

// 二级分组（当前用于 MCP：按服务器聚合）的全选框与计数，口径与分类级完全一致。
function updateSubgroupSelectAll(subEl) {
  const all = subEl.querySelector('input.subgroup-select-all');
  if (!all) return;
  const cbs = [...subEl.querySelectorAll('.permission-grid input[type="checkbox"]')];
  const selected = cbs.filter((cb) => state.agentFormToolScope.includes(cb.value));
  all.checked = cbs.length > 0 && selected.length === cbs.length;
  all.indeterminate = cbs.length > 0 && selected.length > 0 && selected.length < cbs.length;
  const count = subEl.querySelector('.subgroup-count');
  if (count) count.textContent = `${selected.length}/${cbs.length}`;
}

export function updateGroupSelectAll(groupEl) {
  if (!groupEl) return;
  const all = groupEl.querySelector('input.group-select-all');
  if (all) {
    const toolCbs = [...groupEl.querySelectorAll('.permission-grid input[type="checkbox"]')];
    const selected = toolCbs.filter((cb) => state.agentFormToolScope.includes(cb.value));
    all.checked = toolCbs.length > 0 && selected.length === toolCbs.length;
    // 半选态：该分类下只有部分工具被勾选。
    all.indeterminate = toolCbs.length > 0 && selected.length > 0 && selected.length < toolCbs.length;
    const count = groupEl.querySelector('.group-count');
    if (count) count.textContent = `${selected.length}/${toolCbs.length}`;
  }
  groupEl.querySelectorAll('.tool-subgroup').forEach(updateSubgroupSelectAll);
}

export function syncAgentToolCheckboxes(list) {
  if (!list) return;
  list.querySelectorAll('.permission-grid input[type="checkbox"]').forEach((cb) => {
    cb.checked = state.agentFormToolScope.includes(cb.value);
  });
  // 同步各分类的“全选”框状态（含半选）与计数。
  list.querySelectorAll('.agent-tool-group').forEach(updateGroupSelectAll);
  updateToolCounter();
  updateToolPresetUI();
}

// 工具目录（/api/tool_catalog）带**短时效缓存**：MCP 是「按需连接」的——应用刚启动时
// 服务还没连上，此时拉到的目录里没有 mcp__* 工具；若把它永久缓存，整个页面会话的
// 工具集面板就再也看不到 MCP 工具（用户实测「MCP 工具消失了」）。
// 所以：默认缓存 5 秒，打开工具集面板时强制取新（maxAgeMs: 0），MCP 连接状态变化时清缓存。
let toolCatalogPromise = null;

export async function ensureToolCatalog({ maxAgeMs = 5000 } = {}) {
  const cachedAt = Number(state.toolCatalogAt || 0);
  if (state.toolCatalog && Date.now() - cachedAt < maxAgeMs) return state.toolCatalog;
  if (!toolCatalogPromise) {
    toolCatalogPromise = api('/api/tool_catalog', { method: 'GET' })
      .then((data) => {
        if (data) {
          state.toolCatalog = data;
          state.toolCatalogAt = Date.now();
        }
        return data;
      })
      .catch(() => null)
      .finally(() => { toolCatalogPromise = null; });
  }
  await toolCatalogPromise;
  return state.toolCatalog || null;
}

// MCP 连接状态变化 → 工具目录作废（下次渲染/打开面板会重新拉，MCP 工具立即回来）。
export function invalidateToolCatalog() {
  state.toolCatalog = null;
  state.toolCatalogAt = 0;
  toolCatalogPromise = null;
}

export async function renderAgentToolPicker() {
  const list = $('#agentToolScope');
  if (!list) return;
  // 打开工具集面板时强制取新：MCP 工具是运行时按需连接的，用启动时的旧目录会「看不见 MCP 工具」。
  await ensureToolCatalog({ maxAgeMs: 0 });
  const catalog = state.toolCatalog?.tools || [];
  // 「单独授权」工具（opt_in）**不参与**普通勾选：全选、不限、预设展开都不该打开它。
  // 目录里仍然列出它们（在专用区块里渲染），但这里先把它们从 tool_scope 里摘出去。
  const optInNames = new Set(catalog.filter((tool) => tool.opt_in).map((tool) => tool.name));
  const scopeCatalog = catalog.filter((tool) => !optInNames.has(tool.name));
  if (state.agentFormToolScope.length) {
    state.agentFormToolScope = state.agentFormToolScope.filter((name) => !optInNames.has(name));
  }
  // 只有目录里确实带着 opt_in 条目时才按目录收敛（目录拉取失败/是旧缓存时，
  // 收敛会把已授权项静默清空，下一次保存就真丢授权了——宁可保留不显示）。
  if (optInNames.size) {
    state.agentFormToolOptIns = (state.agentFormToolOptIns || [])
      .filter((name) => optInNames.has(name));
  }
  // 兼容旧配置：挑出当前工具目录里已不存在的名字（老版本移除的工具、临时掉线的
  // MCP 工具等）单独保留。它们不参与勾选、计数与预设匹配，但保存时原样写回，
  // 这样旧 Agent 打开就能看到原本的勾选，不用重新配一遍。
  if (state.agentFormToolScope.length) {
    const knownNames = new Set(scopeCatalog.map((tool) => tool.name));
    state.agentFormUnknownTools = [...new Set(
      state.agentFormToolScope.filter((name) => !knownNames.has(name)),
    )];
    state.agentFormToolScope = state.agentFormToolScope.filter((name) => knownNames.has(name));
  }
  // 仍未选择时：新 Agent 用后端默认选中集（=标准模式）；旧 Agent（空 tool_scope=不限制）按全选展示。
  if (!state.agentFormToolScope.length) {
    state.agentFormToolScope = state.agentFormIsNew
      ? scopeCatalog.filter((tool) => tool.default_selected).map((tool) => tool.name)
      : scopeCatalog.map((tool) => tool.name);
  }
  // 初始加载也应用依赖联动，让显示状态与运行时放行的 allowed_tools 一致。
  // 这里不置 touched：自动补依赖不算用户改配置，未限制的旧 Agent 仍按“不限制”保存。
  state.agentFormToolScope = normalizeToolScope(state.agentFormToolScope);
  // 每次打开表单都回到卡片态（编辑中的工具集不跨表单残留），清单回到展开态、开关回到分组视图。
  state.agentToolEditingId = '';
  state.agentToolOnlySelected = false;
  swapToolView(false);
  resetAgentToolPeek();
  renderAgentToolOptIns();
  renderAgentToolPresetCards();
  renderUnknownToolsHint();
  renderToolScopeList();
}

// 「单独授权」区块：只渲染工具目录里 opt_in=true 的项。
// 它与 tool_scope 是两条独立通道：预设/全选/分组全选/依赖联动都不读也不写这里。
export function renderAgentToolOptIns() {
  const box = $('#agentToolOptIns');
  if (!box) return;
  const items = (state.toolCatalog?.tools || []).filter((tool) => tool.opt_in);
  if (!items.length) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  const selected = new Set(state.agentFormToolOptIns || []);
  const selectedCount = items.filter((tool) => selected.has(tool.name)).length;
  box.hidden = false;
  // 外观和下面的工具分组一致：默认收起成一行，展开后是白底列表。
  box.innerHTML = `
    <summary class="agent-tool-optins-head">
      <span class="group-caret" aria-hidden="true">▸</span>
      <span class="agent-tool-optins-spacer" aria-hidden="true"></span>
      <b class="group-title">单独授权<i class="group-badge" data-tone="warn">默认关闭</i></b>
      <span class="group-desc">这里的工具不会被预设或全选打开，只有在这里打勾才会对这台 Agent 生效</span>
      <span class="group-count agent-tool-optins-count">${selectedCount}/${items.length}</span>
    </summary>
    <div class="agent-tool-optins-list">${items.map((tool) => `
      <label class="agent-tool-optin-card">
        <input type="checkbox" value="${escapeHtml(tool.name)}"${selected.has(tool.name) ? ' checked' : ''}>
        <span><b>${escapeHtml(tool.name)}</b><i>需单独授权</i><p>${escapeHtml(tool.description || '')}</p></span>
      </label>`).join('')}</div>`;
  const countEl = box.querySelector('.agent-tool-optins-count');
  const syncCount = () => {
    if (countEl) countEl.textContent = `${(state.agentFormToolOptIns || []).length}/${items.length}`;
  };
  box.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
    cb.addEventListener('change', () => {
      const next = new Set(state.agentFormToolOptIns || []);
      if (cb.checked) next.add(cb.value);
      else next.delete(cb.value);
      state.agentFormToolOptIns = items
        .map((tool) => tool.name)
        .filter((name) => next.has(name));
      syncCount();
      updateToolCounter();
    });
  });
}

// 工具卡片（分组视图与搜索结果共用）：勾选框 + 名称 + 两行说明。
function buildToolCard(tool, list) {
  const label = document.createElement('label');
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.value = tool.name;
  cb.checked = state.agentFormToolScope.includes(tool.name);
  if (tool.model_target === 'vision') {
    cb.title = '针对支持看图的视觉模型（多模态大脑）：直接读取图片。';
  } else if (tool.model_target === 'text') {
    cb.title = '针对文本模型：通过视觉车道解读图片。';
  }
  cb.addEventListener('change', (e) => {
    setAgentToolScope(applyAgentToolDependency(
      state.agentFormToolScope, tool.name, e.target.checked,
    ));
    syncAgentToolCheckboxes(list);
    queueSelectedScopeRerender();
  });
  const span = document.createElement('span');
  const b = document.createElement('b');
  b.textContent = tool.name;
  if (AGENT_TOOL_DEP_RULES[tool.name]) {
    b.title = '选中后会自动带上其依赖的查询工具（job_output/job_status/job_wait/job_kill 等）。';
  } else if (MUTEX_RIVALS.has(tool.name)) {
    b.title = '与同组的另一个子 Agent 工具互斥：勾选它会自动取消那个（一次只能开一个模式）。';
  }
  const small = document.createElement('small');
  small.textContent = tool.description || '';
  // 卡片里说明只显示两行（保持紧凑、行高一致），完整说明放 title 悬停查看。
  if (tool.description) label.title = `${tool.name}：${tool.description}`;
  span.append(b, small);
  label.append(cb, span);
  return label;
}

function buildToolGrid(tools, list) {
  const grid = document.createElement('div');
  grid.className = 'permission-grid';
  for (const tool of tools) grid.append(buildToolCard(tool, list));
  return grid;
}

// 二级分组（当前用于 MCP：按服务器聚合）：服务器名 + 该服务器的全选框与计数 + 工具网格。
// 这样 40 个 MCP 工具按服务器分块，可以整块全选，不用逐个点。
function buildSubgroupBlock(sub, tools, list) {
  const block = document.createElement('div');
  block.className = 'tool-subgroup';
  const head = document.createElement('div');
  head.className = 'tool-subgroup-head';
  const all = document.createElement('input');
  all.type = 'checkbox';
  all.className = 'subgroup-select-all';
  all.title = `全选/取消全选「${sub.name}」服务器下的所有工具`;
  all.addEventListener('click', (e) => e.stopPropagation());
  all.addEventListener('change', () => {
    let scope = state.agentFormToolScope;
    for (const tool of tools) {
      // 批量勾选不带"想选哪个"的语义 ⇒ 关掉逐项互斥，末尾统一按组内排前者归一。
      scope = applyAgentToolDependency(scope, tool.name, all.checked, { applyMutex: false });
    }
    const before = scope;
    scope = normalizeToolMutex(scope);
    if (all.checked) notifyToolMutexDrop(before, scope);
    setAgentToolScope(scope);
    syncAgentToolCheckboxes(list);
  });
  const name = document.createElement('span');
  name.className = 'subgroup-title';
  name.textContent = sub.name;
  const count = document.createElement('span');
  count.className = 'subgroup-count';
  head.append(all, name, count);
  block.append(head, buildToolGrid(tools, list));
  return block;
}

function buildGroupBlock(group, toolMap, list, { onlySelected = false } = {}) {
  const selected = new Set(state.agentFormToolScope);
  // 「只看已选」视图：网格里只放已勾选的工具（keep 负责过滤，空分类由调用方跳过）。
  const keep = (names) => (onlySelected
    ? (names || []).filter((name) => selected.has(name) && toolMap.has(name))
    : (names || []));
  const groupEl = document.createElement('div');
  // 只看已选时必须展开：折叠起来又变成「不知道配了什么」，正是本次要修的问题。
  groupEl.className = onlySelected ? 'agent-tool-group is-only-selected' : 'agent-tool-group collapsed';
  groupEl.dataset.group = group.name;

  const head = document.createElement('div');
  head.className = 'agent-tool-group-head';
  head.setAttribute('role', 'button');
  head.tabIndex = 0;
  head.title = '点击展开/收起，展开后可逐个勾选';

  const caret = document.createElement('span');
  caret.className = 'group-caret';
  caret.textContent = '▸';

  // 分类级“全选”：点击一次勾选/取消该分类所有工具（沿用依赖联动）。
  const allCb = document.createElement('input');
  allCb.type = 'checkbox';
  allCb.className = 'group-select-all';
  allCb.setAttribute('data-group', group.name);
  allCb.title = onlySelected
    ? `取消勾选「${group.name}」分类下已选的工具`
    : `全选/取消全选「${group.name}」分类下的所有工具`;
  allCb.addEventListener('click', (e) => e.stopPropagation());
  allCb.addEventListener('change', () => {
    // 只看已选视图里网格只有已勾选的工具：取消全选框 = 清空该分类的已选。
    // 绝不能走下面的「整组全选」分支 —— 那会让用户在这一视图里凭空多选出一批没勾过的工具。
    if (onlySelected) {
      if (!allCb.checked) {
        const groupTools = new Set(group.tools || []);
        setAgentToolScope(state.agentFormToolScope.filter((name) => !groupTools.has(name)));
        queueSelectedScopeRerender();
      }
      syncAgentToolCheckboxes(list);
      return;
    }
    let scope = state.agentFormToolScope;
    for (const name of group.tools || []) {
      const tool = toolMap.get(name);
      // 全选没有"用户想选哪个互斥项"的语义 ⇒ 关掉逐项互斥，末尾按组内排前者归一。
      if (tool) scope = applyAgentToolDependency(scope, tool.name, allCb.checked, { applyMutex: false });
    }
    const before = scope;
    scope = normalizeToolMutex(scope);
    if (allCb.checked) notifyToolMutexDrop(before, scope);
    setAgentToolScope(scope);
    // 勾上分类时自动展开，让用户看到自己到底开了什么。
    if (allCb.checked) setToolGroupCollapsed(groupEl, false);
    syncAgentToolCheckboxes(list);
  });

  const title = document.createElement('span');
  title.className = 'group-title';
  title.textContent = group.name;
  // 风险徽标（只读 / 会改文件 / 高风险 / 联网 / 会写产物 / 会改动）：配色走 data-tone。
  if (group.badge) {
    const badge = document.createElement('em');
    badge.className = 'group-badge';
    badge.dataset.tone = group.tone || 'info';
    badge.textContent = group.badge;
    title.append(badge);
  }
  const count = document.createElement('span');
  count.className = 'group-count';
  const desc = document.createElement('small');
  desc.className = 'group-desc';
  desc.textContent = group.desc || '';
  // 一行顺序：箭头 · 全选框 · 分类名（含徽标）· 小字说明 · 计数（CSS 按此列序排布）
  head.append(caret, allCb, title, desc, count);
  head.addEventListener('click', () => toggleToolGroup(groupEl));
  head.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      toggleToolGroup(groupEl);
    }
  });

  // 展开区：先平铺"不属于二级分组"的工具，再逐个渲染二级分组（MCP 按服务器）。
  const body = document.createElement('div');
  body.className = 'agent-tool-group-body';
  body.hidden = !onlySelected;
  const direct = keep(group.direct_tools || group.tools || [])
    .map((name) => toolMap.get(name)).filter(Boolean);
  if (direct.length) body.append(buildToolGrid(direct, list));
  for (const sub of group.subgroups || []) {
    const tools = keep(sub.tools).map((name) => toolMap.get(name)).filter(Boolean);
    if (!tools.length) continue;
    body.append(buildSubgroupBlock(sub, tools, list));
  }
  groupEl.append(head, body);
  return groupEl;
}

function emptyScopeHint(text) {
  const p = document.createElement('p');
  p.className = 'tool-scope-empty';
  p.textContent = text;
  return p;
}

// 分组视图：6 个分类；MCP 动态工具在「联网与外部服务」内按服务器二级分组。
function renderGroupedScope(list, groups, toolMap) {
  let rendered = 0;
  for (const group of groups) {
    if (!(group.tools || []).some((name) => toolMap.has(name))) continue;
    list.append(buildGroupBlock(group, toolMap, list));
    rendered += 1;
  }
  if (!rendered) list.append(emptyScopeHint('工具目录为空'));
}

// 「只看已选」视图：按分类摊开当前勾选的工具，空分类直接不出现。
// 已配好的 Agent 再次打开时，分组视图里 6 个分类全折叠、只给「已选 x/y」，
// 用户看不出这一套到底开了什么（本次要修的问题）；这个视图把答案直接摊开。
function renderSelectedScope(list, groups, toolMap) {
  const selected = new Set(state.agentFormToolScope);
  let rendered = 0;
  for (const group of groups) {
    if (!(group.tools || []).some((name) => selected.has(name) && toolMap.has(name))) continue;
    list.append(buildGroupBlock(group, toolMap, list, { onlySelected: true }));
    rendered += 1;
  }
  if (!rendered) {
    list.append(emptyScopeHint('当前没有勾选任何工具。再点一次「只看已选」回到分组视图。'));
  }
}

// 「只看已选」视图下列表内容就是「已选集合」本身：勾选一变就得重画（取消的卡片要立刻消失）。
// 延到下一帧，避免在事件处理途中把当前节点换掉（正被点击的那张卡片还在冒泡）。
function queueSelectedScopeRerender() {
  if (!state.agentToolOnlySelected) return;
  window.requestAnimationFrame(() => {
    if (state.agentToolOnlySelected) renderToolScopeList();
  });
}

// 搜索结果视图：命中工具平铺一层（卡片带所属分类标签），省去在分组里逐层展开找。
function renderFilteredScope(list, catalog, filter) {
  const matched = catalog.filter((tool) => (
    `${tool.name} ${tool.description || ''}`.toLowerCase().includes(filter)
  ));
  if (!matched.length) {
    list.append(emptyScopeHint(`没有匹配「${String(state.agentToolFilter).trim()}」的工具`));
    return;
  }
  const groupOf = new Map();
  for (const group of state.toolCatalog?.groups || []) {
    for (const name of group.tools || []) groupOf.set(name, group.name);
  }
  const box = document.createElement('div');
  box.className = 'agent-tool-group';
  const head = document.createElement('div');
  head.className = 'agent-tool-group-head search-head';
  const title = document.createElement('span');
  title.className = 'group-title';
  title.textContent = '搜索结果';
  const tip = document.createElement('small');
  tip.className = 'group-desc';
  tip.textContent = '清空搜索框即恢复分组视图';
  const count = document.createElement('span');
  count.className = 'group-count';
  count.textContent = `${matched.length} 个`;
  head.append(title, tip, count);
  const body = document.createElement('div');
  body.className = 'agent-tool-group-body';
  const grid = buildToolGrid(matched, list);
  // 卡片上标出所属分类，避免"只看到工具名、不知道它属于哪一组"。
  [...grid.children].forEach((card, index) => {
    const tag = document.createElement('em');
    tag.className = 'tool-group-tag';
    tag.textContent = groupOf.get(matched[index].name) || '';
    card.querySelector('span')?.append(tag);
  });
  body.append(grid);
  box.append(head, body);
  list.append(box);
}

// 「单独授权」工具不在普通清单里出现：分组视图、只看已选、搜索结果都先剔除它们，
// 否则分类全选会把它们顺带勾进 tool_scope（那条通道与 opt-in 是分开的两件事）。
function stripOptInGroups(groups, optInNames) {
  if (!optInNames.size) return groups || [];
  const keep = (names) => (names || []).filter((name) => !optInNames.has(name));
  return (groups || []).map((group) => ({
    ...group,
    tools: keep(group.tools),
    direct_tools: keep(group.direct_tools),
    subgroups: (group.subgroups || [])
      .map((sub) => ({ ...sub, tools: keep(sub.tools) }))
      .filter((sub) => sub.tools.length),
  })).filter((group) => (group.tools || []).length);
}

// 只重画工具列表（搜索框输入时调用）：不重拉目录、不改已选范围。
export function renderToolScopeList() {
  const list = $('#agentToolScope');
  if (!list) return;
  // 单独授权块现在和普通工具同在一个滚动区里；重画分组时保留原节点（事件与勾选状态都不丢）。
  const optIns = $('#agentToolOptIns');
  const allTools = state.toolCatalog?.tools || [];
  const optInNames = new Set(allTools.filter((tool) => tool.opt_in).map((tool) => tool.name));
  const catalog = allTools.filter((tool) => !optInNames.has(tool.name));
  const groups = stripOptInGroups(state.toolCatalog?.groups || [], optInNames);
  const toolMap = new Map(catalog.map((tool) => [tool.name, tool]));
  const filter = String(state.agentToolFilter || '').trim().toLowerCase();
  list.innerHTML = '';
  if (optIns) list.append(optIns);
  // 「只看已选」优先于搜索：它是一份核对清单，搜索框此时不参与（切换开关时会清空搜索词）。
  if (state.agentToolOnlySelected) renderSelectedScope(list, groups, toolMap);
  else if (filter) renderFilteredScope(list, catalog, filter);
  else renderGroupedScope(list, groups, toolMap);
  // 初始渲染后同步一次，让各分类“全选”框进入正确的勾选/半选状态。
  syncAgentToolCheckboxes(list);
}

// 「展开全部 / 收起全部」：一键切换所有分类。
export function toggleAllToolGroups() {
  const list = $('#agentToolScope');
  if (!list) return;
  const groupEls = [...list.querySelectorAll('.agent-tool-group')];
  const expand = groupEls.some((el) => el.classList.contains('collapsed'));
  groupEls.forEach((el) => setToolGroupCollapsed(el, !expand));
  const btn = $('#toggleAllToolGroups');
  if (btn) btn.textContent = expand ? '收起全部' : '展开全部';
}

// 关闭 Agent 弹层（Esc、右上角关闭、取消、保存成功四条路径都走这里）。
export function hideAgentForm() {
  const dialog = $('#agentDialog');
  if (dialog?.open) dialog.close();
  $('#agentError').textContent = '';
}

export async function saveAgentForm() {
  // 旧 Agent 若原本是空 tool_scope（=不限制）且用户没动过勾选，就继续以空数组保存，
  // 保留“以后新增工具自动纳入”的语义，不要在这里被固化成一份死的工具名单。
  const keepUnrestricted = state.agentFormUnrestricted && !state.agentFormScopeTouched;
  const payload = {
    // 新建时不带 id（留空）：后端分配持久化唯一 id，前端不再让用户手填。
    id: $('#agentFormId').value.trim(),
    name: $('#agentName').value.trim(),
    system_prompt: $('#agentSystemPromptEdit').value,
    skill_ids: state.agentFormSkillIds,
    tool_scope: keepUnrestricted
      ? []
      : [...new Set([...state.agentFormToolScope, ...state.agentFormUnknownTools])],
    // 单独授权：独立通道，永远按实际勾选保存（"未限制"语义不覆盖它——
    // 不限制指的是普通工具，不是"连整段视频逐帧落盘也一并放开"）。
    tool_opt_ins: [...new Set(state.agentFormToolOptIns || [])],
    // 只有「复制内置 Agent 后新建」这条路径带 avatar：后端对新建取不到出厂 emoji 兜底值。
    ...(!$('#agentFormId').value.trim() && pendingDuplicateAvatar
      ? { avatar: pendingDuplicateAvatar } : {}),
  };
  try {
    const saved = await api('/api/agents', { method: 'POST', body: payload });
    // 头像延后到这里上传：新建 Agent 保存前还没有 id。
    if (agentAvatarFile && saved?.id) {
      try {
        const form = new FormData();
        form.append('agent_id', saved.id);
        form.append('file', agentAvatarFile, agentAvatarFile.name || 'avatar.png');
        await api('/api/agents/avatar', { method: 'POST', body: form });
      } catch (error) {
        toast(`头像上传失败：${error.message}`);
      }
      agentAvatarFile = null;
    }
    await refreshAgentsFromServer();
    pendingDuplicateAvatar = '';
    hideAgentForm();
    renderAgents();
    renderAgentManager();
    applyConversationAgent(state.conversations.find((item) => item.id === state.conversationId));
    toast('Agent 已保存');
  } catch (error) {
    $('#agentError').textContent = error.message;
  }
}

export async function deleteAgent(agentId) {
  const agent = (state.bootstrap?.agents || []).find((item) => item.id === agentId);
  if (!confirm(`删除 Agent「${agent?.name || agentId}」？引用它的对话将回退到默认 Agent。`)) return;
  try {
    await api(`/api/agents/${encodeURIComponent(agentId)}`, { method: 'DELETE' });
    await refreshAgentsFromServer();
    // 正在编辑被删掉的 Agent：连弹层一起关掉，避免表单停在已不存在的条目上。
    if ($('#agentFormId').value === agentId) hideAgentForm();
    renderAgents();
    renderAgentManager();
    applyConversationAgent(state.conversations.find((item) => item.id === state.conversationId));
    toast('Agent 已删除');
  } catch (error) {
    toast(`删除失败：${error.message}`);
  }
}

export async function saveRuntimeSettings() {
  const mode = [...document.querySelectorAll('input[name="proxyMode"]')].find((el) => el.checked)?.value || 'system';
  let proxy;
  if (mode === 'manual') {
    const url = String($('#proxyUrl')?.value || '').trim();
    if (!url) {
      toast('手动代理需要填写代理地址（如 http://127.0.0.1:7890）');
      return;
    }
    proxy = { enabled: true, url, use_system_fallback: false };
  } else if (mode === 'direct') {
    proxy = { enabled: false, url: '', use_system_fallback: false };
  } else {
    proxy = { enabled: true, url: '', use_system_fallback: true };
  }
  // 阈值留空按默认 80 处理（0 才是"关闭提醒"，避免误清空导致静默关闭）。
  const warningRaw = String($('#contextWarningPercent')?.value ?? '').trim();
  // 这两项同理：0 是有效值，只有「留空」才回落到默认值。
  const firstByteRaw = String($('#localFirstByteTimeout')?.value ?? '').trim();
  const maxStepsRaw = String($('#agentStepLimit')?.value ?? '').trim();
  const replayMaxRaw = String($('#reasoningReplayMaxChars')?.value ?? '').trim();
  const replayTurnRaw = String($('#reasoningReplayTurnChars')?.value ?? '').trim();
  const imageCacheRaw = String($('#imageEncodeCacheMb')?.value ?? '').trim();
  const payload = {
    command_timeout: Number($('#commandTimeout')?.value || 120),
    context_warning_percent: warningRaw === '' ? 80 : Number(warningRaw),
    // 总结请求的输出上限（summary_max_tokens）没有界面入口：保存时沿用当前值，
    // 不因为「这次没提交」被重置回默认（服务端 resolve_settings 只兜底不记忆）。
    auto_compaction: {
      mode: String($('#autoCompactionMode')?.value || 'auto'),
      threshold_percent: Number($('#autoCompactionThreshold')?.value || 70),
      retain_turns: Number($('#autoCompactionRetain')?.value || 3),
      ...(Number(state.bootstrap?.settings?.auto_compaction?.summary_max_tokens) > 0
        ? { summary_max_tokens: Number(state.bootstrap.settings.auto_compaction.summary_max_tokens) }
        : {}),
    },
    local_first_byte_timeout_seconds: firstByteRaw === '' ? 120 : Number(firstByteRaw),
    // 思考回放限长：0 有意义（关闭限长），只有「留空」才回落到默认值。
    reasoning_replay_max_chars: replayMaxRaw === '' ? 4000 : Number(replayMaxRaw),
    reasoning_replay_turn_chars: replayTurnRaw === '' ? 16000 : Number(replayTurnRaw),
    // 图片编码记忆：0 = 关闭记忆（每轮重编码），同样只有「留空」才回落默认值。
    image_encode_cache_mb: imageCacheRaw === '' ? 512 : Number(imageCacheRaw),
    agent_step_limit: maxStepsRaw === '' ? 200 : Number(maxStepsRaw),
    context_reset_seed_template: String($('#contextResetSeedTemplate')?.value || ''),
    workspace_dir: $('#workspaceDir')?.value.trim() || '',
    imaging: {
      image_upload_original: Boolean($('#imageUploadOriginal')?.checked),
      image_max_pixels: Number($('#imageMaxPixels')?.value || 2000000),
      thumbnail_max_pixels: Number($('#thumbnailMaxPixels')?.value || 500000),
      auto_clean_limit_mb: Number($('#autoCleanLimitMb')?.value ?? 256),
      generated_clean_limit_mb: Number($('#generatedCleanLimitMb')?.value ?? 512),
    },
    proxy,
  };
  const result = await api('/api/settings', { method: 'POST', body: payload });
  Object.assign(state.bootstrap.settings, result.settings);
  state.bootstrap.resolved_workspace_dir = result.resolved_workspace_dir || state.bootstrap.resolved_workspace_dir;
  if ($('#resolvedWorkspaceDir')) $('#resolvedWorkspaceDir').textContent = state.bootstrap.resolved_workspace_dir || '-';
  if (result.image_cache_bytes !== undefined) renderCacheSizes(result);
  if (result.proxy_state) {
    state.bootstrap.proxy_state = result.proxy_state;
    renderProxyStateHint(result);
  }
  renderWorkspaceControl();
  toast('运行参数已保存');
  snapshotRuntimeBaseline();
}

export async function saveWorkspaceSettings() {
  const value = $('#workspaceDialogInput')?.value.trim() || '';
  try {
    const result = await api('/api/settings', { method: 'POST', body: { workspace_dir: value } });
    Object.assign(state.bootstrap.settings, result.settings);
    state.bootstrap.resolved_workspace_dir = result.resolved_workspace_dir || state.bootstrap.resolved_workspace_dir;
    state.workspaceBrowsePath = state.bootstrap.resolved_workspace_dir;
    if ($('#workspaceDir')) $('#workspaceDir').value = value;
    renderWorkspaceControl();
    if ($('#workspaceDialog')) $('#workspaceDialog').close();
    toast('工作区已保存');
  } catch (error) {
    toast(`工作区保存失败：${error.message}`);
  }
}

export async function pickWorkspace(targetId = 'workspaceDialogInput') {
  try {
    const current = String($(targetId)?.value || '');
    const result = await api('/api/workspace/pick', { method: 'POST', body: { initial: current } });
    if (result.cancelled) return;
    const input = $('#' + targetId);
    if (input) input.value = result.path || '';
    if (targetId === 'workspaceDir' && $('#resolvedWorkspaceDir')) {
      $('#resolvedWorkspaceDir').textContent = result.resolved || '-';
    }
  } catch (error) { toast(`目录选择失败：${error.message}`); }
}

export async function saveAccessToken() {
  const value = $('#accessTokenInput').value.trim();
  if (!value) {
    toast('请输入新口令');
    return;
  }
  if (value.length < 4) {
    toast('口令至少 4 位');
    return;
  }
  const result = await api('/api/settings', { method: 'POST', body: { access_token: value } });
  Object.assign(state.bootstrap.settings, result.settings);
  // 更新本会话使用的口令，避免保存后立即失效
  state.token = value;
  localStorage.setItem('naibaChatToken', value);
  $('#accessTokenInput').value = '';
  $('#accessTokenInput').placeholder = '口令已更新（输入可再次修改）';
  toast('口令已更新，其他设备需用新口令登录');
}

// ══ MCP 连接器（设置 → MCP 连接器）══════════════════════════════════════════
// 列表一行一个服务：chevron + 首字母头像 + id + 状态点 + 一句副标题；命令 / 环境变量
// KEY / 错误全文 / 工具 chips / 操作按钮全在展开区。
//
// 缺陷前提（旧实现）：`renderMcp()` 先把「id · 状态」和错误文本拼成一行，再事后
// `append` 按钮到同一个 flex 行——长错误（如 spawn npx ENOENT 一整段）会把「测试 /
// 重连 / 删除」挤成一坨。现在行头是固定三列 grid，副标题单独一行且单行截断。
const MCP_AVATAR_CLASSES = ['c1', 'c2', 'c3', 'c4'];
const MCP_MODE_FORM = 'form';
const MCP_MODE_JSON = 'json';
// 展开态与表单态都是「渲染之间的记忆」：轮询每 15 秒重绘一次列表，展开着的行不能被收起。
const mcpOpenIds = new Set();
let mcpFormMode = MCP_MODE_FORM;
let mcpEditingId = '';
let mcpJsonDraft = '';

export function mcpRowStatus(server) {
  if (server.status === 'error' || server.error) return { dot: 'is-bad', label: '连接失败', bad: true };
  if (server.activity === 'calling' || (server.active_calls && server.active_calls > 0)) {
    return { dot: 'is-busy', label: '使用中', bad: false };
  }
  if (server.status === 'connecting' || server.status === 'reconnecting') {
    return { dot: 'is-warn', label: '连接中', bad: false };
  }
  if (server.connected) return { dot: 'is-ok', label: '已就绪', bad: false };
  return { dot: '', label: '待机', bad: false };
}

function mcpLastUsedText(timestamp) {
  const seconds = Math.round(Date.now() / 1000 - Number(timestamp));
  if (!Number.isFinite(seconds) || seconds < 0) return '';
  if (seconds < 60) return `${seconds} 秒前`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} 分钟前`;
  return `${Math.round(seconds / 3600)} 小时前`;
}

function mcpRowSubtitle(server) {
  const status = mcpRowStatus(server);
  if (status.bad) {
    const error = String(server.error || '').trim();
    return error ? `连接失败：${error}` : '连接失败';
  }
  const tools = Array.isArray(server.tools) ? server.tools.length : 0;
  const parts = [status.label];
  if (tools) parts.push(`${tools} 个工具`);
  if (status.label === '使用中' && server.last_used_at) {
    const lastUsed = mcpLastUsedText(server.last_used_at);
    if (lastUsed) parts.push(`${lastUsed}调用`);
  }
  return parts.join(' · ');
}

function mcpCountText(servers) {
  if (!servers.length) return '我的 MCP(0)';
  const connected = servers.filter((server) => server.connected).length;
  return `我的 MCP(${servers.length}) · ${connected} 个已连接`;
}

function mcpRowMatches(server, query) {
  const haystack = [
    server.id,
    server.command,
    ...(Array.isArray(server.args) ? server.args : []),
    ...(Array.isArray(server.env_keys) ? server.env_keys : []),
  ].join(' ').toLowerCase();
  return haystack.includes(query);
}

function mcpRowBodyMarkup(server) {
  const id = escapeHtml(server.id);
  const parts = [];
  const command = String(server.command || '').trim();
  const args = Array.isArray(server.args) ? server.args.map((item) => String(item)) : [];
  if (command) {
    parts.push(`<code class="mcp-cmd"><span class="mcp-cmd-label">命令</span>${escapeHtml([command, ...args].join(' '))}</code>`);
  }
  const envKeys = (Array.isArray(server.env_keys) ? server.env_keys : []).filter(Boolean);
  if (envKeys.length) {
    // 只给 KEY：env 里常放 GITHUB_TOKEN 一类令牌，值只在「编辑」时由用户自己重填。
    parts.push(`<div class="mcp-env">环境变量：${escapeHtml(envKeys.join('、'))}</div>`);
  }
  const timeoutMs = Number(server.start_timeout_ms || 0);
  if (timeoutMs > 0) parts.push(`<div class="mcp-env">启动超时：${Math.round(timeoutMs / 1000)} 秒</div>`);
  if (server.error) parts.push(`<div class="mcp-error">${escapeHtml(server.error)}</div>`);
  const tools = Array.isArray(server.tools) ? server.tools : [];
  if (tools.length) {
    const shown = tools.slice(0, 40);
    const chips = shown.map((tool) => `<code>${escapeHtml(tool.name || '')}</code>`).join('');
    const more = tools.length > shown.length ? `<span class="mcp-tool-more">另有 ${tools.length - shown.length} 个</span>` : '';
    parts.push(`<div class="mcp-tool-list">${chips}${more}</div>`);
  }
  parts.push(`<div class="mcp-row-actions">
      <button class="control-button" type="button" data-mcp-action="test" data-mcp-id="${id}">测试</button>
      <button class="control-button" type="button" data-mcp-action="reconnect" data-mcp-id="${id}">重连</button>
      <button class="control-button" type="button" data-mcp-action="edit" data-mcp-id="${id}">编辑</button>
      <button class="control-button mcp-remove" type="button" data-mcp-action="remove" data-mcp-id="${id}">删除</button>
    </div>`);
  return parts.join('');
}

function mcpRowMarkup(server, index) {
  const id = escapeHtml(server.id);
  const status = mcpRowStatus(server);
  const open = mcpOpenIds.has(server.id);
  const avatar = MCP_AVATAR_CLASSES[index % MCP_AVATAR_CLASSES.length];
  const initial = escapeHtml(String(server.id || '?').slice(0, 1).toUpperCase());
  return `<div class="mcp-row" data-mcp-id="${id}" data-open="${open ? '1' : '0'}">
      <button class="mcp-row-head" type="button" data-mcp-toggle="${id}" aria-expanded="${open ? 'true' : 'false'}">
        <span class="mcp-chevron" aria-hidden="true"></span>
        <span class="mcp-avatar ${avatar}" aria-hidden="true">${initial}</span>
        <span class="mcp-row-title"><b>${id}</b><span class="mcp-dot ${status.dot}" aria-hidden="true"></span></span>
      </button>
      <div class="mcp-row-sub${status.bad ? ' is-bad' : ''}" data-mcp-toggle="${id}"${open ? ' hidden' : ''}>${escapeHtml(mcpRowSubtitle(server))}</div>
      <div class="mcp-row-body"${open ? '' : ' hidden'}>${mcpRowBodyMarkup(server)}</div>
    </div>`;
}

export function renderMcpRows() {
  const servers = state.bootstrap.mcp_servers || [];
  const query = String($('#mcpSearchInput')?.value || '').trim().toLowerCase();
  const visible = query ? servers.filter((server) => mcpRowMatches(server, query)) : servers;
  const list = $('#mcpList');
  if (list) {
    list.innerHTML = visible.length
      ? visible.map((server, index) => mcpRowMarkup(server, index)).join('')
      : (servers.length ? '<p class="mcp-nomatch">没有匹配的 MCP 服务</p>' : '');
  }
  const empty = $('#mcpEmpty');
  // 空态只在「一个服务都没有」时出现；搜索无结果另给一行提示，两者不重叠。
  if (empty) empty.hidden = servers.length > 0;
  const count = $('#mcpCount');
  if (count) count.textContent = mcpCountText(servers);
}

export function toggleMcpRow(serverId) {
  if (!serverId) return;
  const row = $$('#mcpList .mcp-row').find((item) => item.dataset.mcpId === serverId);
  if (!row) return;
  const wasOpen = mcpOpenIds.has(serverId);
  if (wasOpen) mcpOpenIds.delete(serverId); else mcpOpenIds.add(serverId);
  row.dataset.open = wasOpen ? '0' : '1';
  const head = row.querySelector('.mcp-row-head');
  if (head) head.setAttribute('aria-expanded', String(!wasOpen));
  const body = row.querySelector('.mcp-row-body');
  if (body) body.hidden = wasOpen;
  // 展开时副标题让位给正文（避免同一句话出现两遍）。
  const sub = row.querySelector('.mcp-row-sub');
  if (sub) sub.hidden = !wasOpen;
}

export function handleMcpListClick(event) {
  const target = event.target;
  if (!(target instanceof Element)) return;
  const actionButton = target.closest('[data-mcp-action]');
  if (actionButton) {
    const serverId = actionButton.dataset.mcpId || '';
    const action = actionButton.dataset.mcpAction || '';
    if (action === 'edit') openMcpForm(serverId);
    else if (action === 'remove') removeMcpServer(serverId);
    else mcpAction(serverId, action);
    return;
  }
  const toggle = target.closest('[data-mcp-toggle]');
  if (toggle) toggleMcpRow(toggle.dataset.mcpToggle || '');
}

export function renderMcp() {
  const servers = state.bootstrap.mcp_servers || [];
  // 顶栏 MCP 指示灯：**只看颜色**（绿=已连接 / 红=未连接或出错 / 黄=连接中 / 灰=未配置服务），
  // 文字恒为「MCP」，具体状态放 title 里（此前文字拼「MCP · 已就绪」等，啰嗦且占宽）。
  const mcpButton = $('#mcpStatus');
  const label = mcpButton?.querySelector('span');
  const anyError = servers.some((s) => s.status === 'error' || s.error);
  const anyCalling = servers.some((s) => s.activity === 'calling' || (s.active_calls && s.active_calls > 0));
  const anyConnecting = servers.some((s) => s.status === 'connecting' || s.status === 'reconnecting');
  const allConnected = servers.length > 0 && servers.every((s) => s.connected);
  if (mcpButton) mcpButton.classList.remove('connected', 'calling', 'connecting', 'error', 'disconnected');
  let statusText;
  if (anyError) {
    mcpButton?.classList.add('error');
    statusText = '连接错误';
  } else if (anyConnecting) {
    mcpButton?.classList.add('connecting');
    statusText = '连接中';
  } else if (allConnected) {
    mcpButton?.classList.add(anyCalling ? 'calling' : 'connected');
    statusText = anyCalling ? '使用中' : '已连接';
  } else if (servers.length) {
    mcpButton?.classList.add('disconnected');
    statusText = '未连接';
  } else {
    statusText = '未配置服务';
  }
  if (label) label.textContent = 'MCP';
  if (mcpButton) mcpButton.title = `MCP：${statusText}（点击打开 MCP 连接器）`;
  renderMcpRows();
}

export async function mcpAction(serverId, action) {
  try {
    const result = await api('/api/mcp/' + action, { method: 'POST', body: { server_id: serverId } });
    const server = (state.bootstrap.mcp_servers || []).find((item) => item.id === serverId);
    if (server) Object.assign(server, result);
    renderMcp();
    if (action === 'test') {
      const parts = ['MCP 测试完成'];
      if (result.connected !== undefined) parts.push(result.connected ? '已就绪' : '未连接');
      if (result.comfyui_reachable !== undefined) parts.push(result.comfyui_reachable ? 'ComfyUI 可达' : 'ComfyUI 不可达');
      if (result.error) parts.push('错误：' + result.error);
      toast(parts.join(' · '));
    } else {
      toast('MCP 已重新连接');
    }
  } catch (error) {
    toast('MCP 操作失败：' + error.message);
  }
}

export async function removeMcpServer(serverId) {
  if (!confirm(`确定删除 MCP 服务「${serverId}」？`)) return;
  try {
    await api('/api/mcp/remove', { method: 'POST', body: { server_id: serverId } });
    state.bootstrap.mcp_servers = (state.bootstrap.mcp_servers || []).filter((item) => item.id !== serverId);
    mcpOpenIds.delete(serverId);
    if (mcpEditingId === serverId) closeMcpForm();
    renderMcp();
    toast(`MCP 服务「${serverId}」已删除`);
  } catch (error) {
    toast('删除 MCP 服务失败：' + error.message);
  }
}

// ── 表单：引号感知的参数切分 ────────────────────────────────────────────────
// 「参数（空格分隔）」抄的是参考稿，但带空格的路径（"D:\Program Files\z"）必须整块留下，
// 所以切分要认引号：成对的 " / ' 内的空格不切，引号本身不进入参数。
export function splitArgs(text) {
  const source = String(text || '');
  const args = [];
  let current = '';
  let quote = '';
  let pending = false;
  for (let index = 0; index < source.length; index += 1) {
    const char = source[index];
    if (quote) {
      if (char === quote) { quote = ''; continue; }
      current += char;
      continue;
    }
    if (char === '"' || char === "'") { quote = char; pending = true; continue; }
    if (/\s/.test(char)) {
      if (pending) { args.push(current); current = ''; pending = false; }
      continue;
    }
    current += char;
    pending = true;
  }
  if (pending) args.push(current);
  return args;
}

// ── 表单：JSON 模式解析 ────────────────────────────────────────────────────
// 同时吃 {"server-name": {...}} 与 {"mcpServers": {"server-name": {...}}}（Claude 桌面
// 客户端那种导出格式）；多条只取第一条并回报 ignored，由调用方提示。
export function parseMcpJson(text) {
  let parsed;
  try {
    parsed = JSON.parse(String(text || '').trim() || '{}');
  } catch (error) {
    throw new Error(`JSON 格式不正确：${error.message}`);
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('配置必须是一个 JSON 对象');
  }
  const nested = parsed.mcpServers;
  const root = nested && typeof nested === 'object' && !Array.isArray(nested) ? nested : parsed;
  const entries = Object.entries(root)
    .filter(([, value]) => value && typeof value === 'object' && !Array.isArray(value));
  if (!entries.length) {
    throw new Error('没有找到服务配置：应为 {"名称": {"command": "..."}}');
  }
  const [rawId, body] = entries[0];
  const id = String(rawId).trim();
  const command = String(body.command || '').trim();
  if (!command) throw new Error(`服务「${id}」缺少 command`);
  const rawArgs = body.args;
  const args = Array.isArray(rawArgs)
    ? rawArgs.map((item) => String(item))
    : (rawArgs ? splitArgs(String(rawArgs)) : []);
  const payload = { id, command, args };
  const timeout = body.start_timeout_ms ?? body.timeout_ms ?? body.timeout;
  if (timeout !== undefined && timeout !== null && timeout !== '') {
    payload.start_timeout_ms = Number(timeout);
  }
  if (body.env !== undefined && body.env !== null) {
    if (typeof body.env !== 'object' || Array.isArray(body.env)) throw new Error('env 必须是 JSON 对象');
    payload.env = Object.fromEntries(
      Object.entries(body.env).map(([key, value]) => [String(key), String(value ?? '')]),
    );
  }
  return { ...payload, ignored: entries.length - 1 };
}

function mcpFormDraftJson() {
  const id = String($('#mcpFormId')?.value || '').trim() || 'my-mcp-server';
  const body = {
    type: 'stdio',
    command: String($('#mcpFormCommand')?.value || ''),
    args: splitArgs($('#mcpFormArgs')?.value || ''),
    start_timeout_ms: Number(String($('#mcpFormTimeout')?.value ?? '').trim() || 30000),
  };
  return JSON.stringify({ [id]: body }, null, 2);
}

export function setMcpFormMode(mode) {
  mcpFormMode = mode === MCP_MODE_JSON ? MCP_MODE_JSON : MCP_MODE_FORM;
  $$('#mcpFormMode button').forEach((button) => {
    const active = button.dataset.mcpMode === mcpFormMode;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', String(active));
  });
  if ($('#mcpFormFields')) $('#mcpFormFields').hidden = mcpFormMode !== MCP_MODE_FORM;
  if ($('#mcpFormJson')) $('#mcpFormJson').hidden = mcpFormMode !== MCP_MODE_JSON;
  // 切到 JSON 时按表单当前内容给一份草稿（只在用户没改过 JSON 时覆盖，避免吃掉手写内容）。
  const area = $('#mcpFormJsonText');
  if (mcpFormMode === MCP_MODE_JSON && area) {
    const current = String(area.value || '');
    if (!current.trim() || current === mcpJsonDraft) {
      mcpJsonDraft = mcpFormDraftJson();
      area.value = mcpJsonDraft;
    }
  }
}

// 新建（无参）或编辑（给 id，用 state() 回显的 command/args/start_timeout_ms 回填）。
export function openMcpForm(serverId = '') {
  const servers = state.bootstrap.mcp_servers || [];
  const server = serverId ? servers.find((item) => item.id === serverId) : null;
  mcpEditingId = server ? server.id : '';
  if ($('#mcpFormTitle')) {
    $('#mcpFormTitle').textContent = mcpEditingId ? `编辑 MCP 服务器：${mcpEditingId}` : '新建 MCP 服务器';
  }
  if ($('#mcpFormDesc')) {
    $('#mcpFormDesc').textContent = mcpEditingId
      ? '保存后立即按新配置重连；改名称等于换一个服务（旧条目会被删除）。'
      : '填写新的 MCP 配置，保存后返回列表。';
  }
  if ($('#mcpFormId')) $('#mcpFormId').value = mcpEditingId;
  if ($('#mcpFormCommand')) $('#mcpFormCommand').value = server ? String(server.command || '') : '';
  if ($('#mcpFormArgs')) $('#mcpFormArgs').value = server && Array.isArray(server.args) ? server.args.join(' ') : '';
  if ($('#mcpFormTimeout')) {
    $('#mcpFormTimeout').value = String(server && server.start_timeout_ms ? server.start_timeout_ms : 30000);
  }
  if ($('#mcpFormEnv')) {
    // 列表只回显 KEY（令牌不出接口），所以编辑时这里刻意留空：
    // 留空 = 保持原有环境变量；填了 JSON 才整体替换。
    $('#mcpFormEnv').value = '';
  }
  if ($('#mcpFormEnvHint')) {
    const keys = server && Array.isArray(server.env_keys) ? server.env_keys : [];
    $('#mcpFormEnvHint').textContent = keys.length
      ? `留空 = 保持现有 ${keys.length} 个环境变量（${keys.join('、')}）；填 JSON 则整体替换。`
      : '只回显 KEY，不显示值。';
  }
  mcpJsonDraft = mcpFormDraftJson();
  if ($('#mcpFormJsonText')) $('#mcpFormJsonText').value = mcpJsonDraft;
  setMcpFormMode(MCP_MODE_FORM);
  if ($('#mcpListView')) $('#mcpListView').hidden = true;
  if ($('#mcpFormView')) $('#mcpFormView').hidden = false;
  $('#mcpFormId')?.focus();
}

export function closeMcpForm() {
  mcpEditingId = '';
  if ($('#mcpFormView')) $('#mcpFormView').hidden = true;
  if ($('#mcpListView')) $('#mcpListView').hidden = false;
  renderMcpRows();
}

function mcpEnvFromText(text) {
  const raw = String(text || '').trim();
  if (!raw) return null;
  let env;
  try { env = JSON.parse(raw); }
  catch (_error) { throw new Error('环境变量不是合法 JSON'); }
  if (!env || typeof env !== 'object' || Array.isArray(env)) throw new Error('环境变量必须是 JSON 对象');
  return Object.fromEntries(Object.entries(env).map(([key, value]) => [String(key), String(value ?? '')]));
}

function readMcpFormFields() {
  const id = String($('#mcpFormId')?.value || '').trim();
  if (!id) throw new Error('请填写名称（即服务 ID）');
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(id)) throw new Error('名称只能包含字母、数字、下划线或连字符');
  const command = String($('#mcpFormCommand')?.value || '').trim();
  if (!command) throw new Error('请填写启动命令');
  const timeoutRaw = String($('#mcpFormTimeout')?.value ?? '').trim();
  const timeout = timeoutRaw === '' ? 30000 : Number(timeoutRaw);
  if (!Number.isInteger(timeout)) throw new Error('超时时间必须是整数（毫秒）');
  const payload = {
    id,
    command,
    args: splitArgs($('#mcpFormArgs')?.value || ''),
    start_timeout_ms: timeout,
    enabled: true,
  };
  const env = mcpEnvFromText($('#mcpFormEnv')?.value || '');
  if (env) payload.env = env;
  return payload;
}

function readMcpFormJson() {
  const parsed = parseMcpJson($('#mcpFormJsonText')?.value || '');
  if (parsed.ignored > 0) toast(`一次只能保存一个服务，已忽略另外 ${parsed.ignored} 个`);
  const payload = { ...parsed, enabled: true };
  delete payload.ignored;
  return payload;
}

export async function submitMcpForm() {
  let payload;
  try {
    payload = mcpFormMode === MCP_MODE_JSON ? readMcpFormJson() : readMcpFormFields();
  } catch (error) {
    toast(error.message);
    return;
  }
  const previousId = mcpEditingId;
  try {
    await api('/api/mcp/register', { method: 'POST', body: payload });
    // 改名 = 新建一条 + 删掉旧条目（id 是主键，upsert 不会跟着改名走）。
    if (previousId && previousId !== payload.id) {
      await api('/api/mcp/remove', { method: 'POST', body: { server_id: previousId } }).catch(() => {});
      mcpOpenIds.delete(previousId);
    }
    state.bootstrap.mcp_servers = await loadMcpServers();
    closeMcpForm();
    toast(`MCP 服务「${payload.id}」已保存`);
  } catch (error) {
    toast('保存 MCP 服务失败：' + error.message);
  }
}

// 轻量轮询：仅刷新状态相关字段（status/connected/active_calls/activity/last_used_at），
// 保留 bootstrap 中已有的 tools 与 error 信息，使"使用中/已就绪"状态实时反映。
export async function pollMcpStatus() {
  if (state.mcpPollInFlight || document.visibilityState === 'hidden') return;
  state.mcpPollInFlight = true;
  try {
    const data = await api('/api/mcp/status/light');
    const servers = data.servers || [];
    const prev = state.bootstrap.mcp_servers || [];
    const byId = {};
    for (const s of prev) byId[s.id] = s;
    let connectivityChanged = false;
    for (const s of servers) {
      const cur = byId[s.id];
      if (!cur) {
        // 后端出现了本地快照中不存在的 MCP 服务（例如对话内 agent 刚注册的）。
        // light 接口不含工具明细，升级为全量刷新以完整展示。
        await loadMcpServers();
        return;
      }
      if (Boolean(cur.connected) !== Boolean(s.connected)) connectivityChanged = true;
      cur.status = s.status;
      cur.connected = s.connected;
      cur.active_calls = s.active_calls;
      cur.activity = s.activity;
      cur.last_used_at = s.last_used_at;
    }
    // MCP 刚连上/断开 → 工具目录里 mcp__* 的集合变了，作废缓存，别让工具集面板用旧目录。
    if (connectivityChanged) invalidateToolCatalog();
    renderMcp();
  } catch (_error) {
    /* 轮询失败不阻断界面 */
  } finally {
    state.mcpPollInFlight = false;
  }
}

export function startMcpPoll() {
  if (state.mcpPolling) return;
  state.mcpPolling = true;
  scheduleMcpPoll(2000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      if (state.mcpPollTimer) window.clearTimeout(state.mcpPollTimer);
      state.mcpPollTimer = null;
    } else {
      scheduleMcpPoll(0);
    }
  });
}

export function scheduleMcpPoll(delay = null) {
  if (!state.mcpPolling || document.visibilityState === 'hidden') return;
  if (state.mcpPollTimer) window.clearTimeout(state.mcpPollTimer);
  const servers = state.bootstrap?.mcp_servers || [];
  const active = servers.some((server) => Number(server.active_calls || 0) > 0 || server.status === 'connecting');
  const interval = active ? 2000 : 15000;
  state.mcpPollTimer = window.setTimeout(async () => {
    state.mcpPollTimer = null;
    if (document.visibilityState === 'visible') await pollMcpStatus();
    scheduleMcpPoll();
  }, delay ?? interval);
}

// ============================================================
// 通用模型选择弹层：首启引导 (#onboardingModel) 与供应商设置 (#providerModel) 共用，
// 替代原生 <select> 弹出框；底层仍以隐藏 <select> 作为唯一状态源。
// ============================================================
let modelPickerSession = null;
// var 而不是 let：15-bind-events 的顶层会在循环导入期间调用 bindModelPickerDialog，
// 此时 09 还没执行到本行；var 已提升（undefined 可读），并在本行保留已绑定状态，避免 TDZ/重复绑定。
var modelPickerBound = modelPickerBound === true;

function modelSelectCatalog(select) {
  if (!select) return [];
  const items = [];
  for (const option of [...select.options]) {
    const id = String(option.value || '').trim();
    if (!id || id === '__custom__') continue;
    items.push({ id, label: String(option.textContent || id).trim() || id });
  }
  return items;
}

export function syncModelSelectTrigger(selectId, triggerId) {
  const select = document.getElementById(selectId);
  const trigger = document.getElementById(triggerId);
  if (!select || !trigger) return;
  const textEl = trigger.querySelector('.model-select-trigger-text');
  const metaEl = trigger.querySelector('.model-select-trigger-meta');
  const items = modelSelectCatalog(select);
  const value = String(select.value || '');
  const selectedOption = [...select.options].find((opt) => opt.value === value);
  if (textEl) {
    if (value === '__custom__') {
      textEl.textContent = '手动填写模型名称';
      textEl.className = 'model-select-trigger-text is-custom';
    } else if (value) {
      textEl.textContent = selectedOption?.textContent || value;
      textEl.className = 'model-select-trigger-text';
    } else {
      textEl.textContent = selectedOption?.textContent || (items.length ? '请选择模型' : '检测后选择模型');
      textEl.className = 'model-select-trigger-text is-placeholder';
    }
  }
  if (metaEl) {
    metaEl.textContent = items.length > 1 ? `${items.length} 个可选` : '';
  }
  trigger.disabled = Boolean(select.disabled);
  if (modelPickerSession && modelPickerSession.selectId === selectId && $('#modelPickerDialog')?.open) {
    modelPickerSession.items = items;
    if (!modelPickerSession.pending || !items.some((item) => item.id === modelPickerSession.pending)) {
      modelPickerSession.pending = (value && value !== '__custom__' && items.some((item) => item.id === value))
        ? value
        : (items[0]?.id || '');
    }
    renderModelPickerList();
  }
}

function modelPickerFilteredItems(session, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return session.items;
  return session.items.filter((item) => item.id.toLowerCase().includes(q) || item.label.toLowerCase().includes(q));
}

function applyModelPickerSelection(value, customDraft = '') {
  const session = modelPickerSession;
  const dialog = $('#modelPickerDialog');
  if (!session) return;
  const select = document.getElementById(session.selectId);
  if (select) {
    select.value = value;
    syncModelSelectTrigger(session.selectId, session.triggerId);
    select.dispatchEvent(new Event('change', { bubbles: true }));
  }
  if (value === '__custom__' && customDraft && session.customInputId) {
    const input = document.getElementById(session.customInputId);
    if (input) {
      input.value = customDraft;
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }
  if (dialog?.open) dialog.close('confirm');
  if (value === '__custom__' && session.customInputId) {
    document.getElementById(session.customInputId)?.focus();
  }
}

function updateModelPickerSelectionUI() {
  const session = modelPickerSession;
  const list = $('#modelPickerList');
  const confirm = $('#modelPickerConfirm');
  if (!session || !list) return;
  for (const node of list.querySelectorAll('.model-picker-option')) {
    const selected = node.dataset.modelId === session.pending;
    node.classList.toggle('is-selected', selected);
    node.setAttribute('aria-selected', String(selected));
  }
  if (confirm) confirm.disabled = !session.pending;
}

function renderModelPickerList() {
  const session = modelPickerSession;
  const list = $('#modelPickerList');
  const countEl = $('#modelPickerCount');
  const confirm = $('#modelPickerConfirm');
  const search = $('#modelPickerSearch');
  if (!session || !list) return;
  const rawQuery = String(search?.value || '').trim();
  const filtered = modelPickerFilteredItems(session, rawQuery);
  if (countEl) {
    if (!session.items.length) countEl.textContent = '';
    else if (rawQuery) countEl.textContent = `匹配 ${filtered.length} / ${session.items.length} 个模型`;
    else countEl.textContent = `共 ${session.items.length} 个模型`;
  }
  list.replaceChildren();
  if (!filtered.length) {
    const empty = document.createElement('div');
    empty.className = 'model-picker-empty';
    const message = document.createElement('span');
    message.textContent = session.items.length
      ? `没有匹配「${rawQuery}」的模型`
      : '尚未检测到可用模型，可先检测模型或手动填写模型名称。';
    empty.append(message);
    const actions = document.createElement('div');
    actions.className = 'model-picker-empty-actions';
    if (!session.items.length && typeof session.onRefresh === 'function') {
      const refreshBtn = document.createElement('button');
      refreshBtn.type = 'button';
      refreshBtn.className = 'model-picker-btn';
      refreshBtn.textContent = '立即检测模型';
      refreshBtn.addEventListener('click', () => {
        const handler = session.onRefresh;
        $('#modelPickerDialog')?.close('refresh');
        handler();
      });
      actions.append(refreshBtn);
    }
    const manualBtn = document.createElement('button');
    manualBtn.type = 'button';
    manualBtn.className = 'model-picker-btn';
    manualBtn.textContent = session.items.length && rawQuery ? `直接使用「${rawQuery}」` : '手动填写模型名称';
    manualBtn.addEventListener('click', () => {
      applyModelPickerSelection('__custom__', session.items.length ? rawQuery : '');
    });
    actions.append(manualBtn);
    empty.append(actions);
    list.append(empty);
    if (confirm) confirm.disabled = !session.pending;
    return;
  }
  const frag = document.createDocumentFragment();
  for (const item of filtered) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'model-picker-option';
    btn.setAttribute('role', 'option');
    btn.dataset.modelId = item.id;
    const selected = item.id === session.pending;
    btn.classList.toggle('is-selected', selected);
    btn.setAttribute('aria-selected', String(selected));
    const check = document.createElement('span');
    check.className = 'model-picker-check';
    check.setAttribute('aria-hidden', 'true');
    check.innerHTML = '<svg viewBox="0 0 16 16"><path d="M3.2 8.2 6.5 11.4 12.8 4.8"></path></svg>';
    const name = document.createElement('span');
    name.className = 'model-picker-name';
    name.textContent = item.label;
    btn.append(check, name);
    frag.append(btn);
  }
  list.append(frag);
  if (confirm) confirm.disabled = !session.pending;
}

export function bindModelPickerDialog() {
  if (modelPickerBound) return;
  const dialog = $('#modelPickerDialog');
  if (!dialog) return;
  modelPickerBound = true;
  const search = $('#modelPickerSearch');
  const list = $('#modelPickerList');
  $('#modelPickerClose')?.addEventListener('click', () => dialog.close('cancel'));
  $('#modelPickerCancel')?.addEventListener('click', () => dialog.close('cancel'));
  $('#modelPickerManual')?.addEventListener('click', () => applyModelPickerSelection('__custom__'));
  $('#modelPickerConfirm')?.addEventListener('click', () => {
    if (modelPickerSession?.pending) applyModelPickerSelection(modelPickerSession.pending);
  });
  search?.addEventListener('input', () => renderModelPickerList());
  search?.addEventListener('keydown', (event) => {
    if (event.isComposing) return;
    if (event.key === 'ArrowDown') {
      const first = list?.querySelector('.model-picker-option');
      if (first) {
        event.preventDefault();
        first.focus();
      }
      return;
    }
    if (event.key === 'Enter' && modelPickerSession) {
      event.preventDefault();
      const filtered = modelPickerFilteredItems(modelPickerSession, search.value);
      if (filtered.length === 1) {
        applyModelPickerSelection(filtered[0].id);
      } else if (modelPickerSession.pending && filtered.some((item) => item.id === modelPickerSession.pending)) {
        applyModelPickerSelection(modelPickerSession.pending);
      } else if (filtered.length > 0) {
        applyModelPickerSelection(filtered[0].id);
      }
    }
  });
  list?.addEventListener('click', (event) => {
    const option = event.target.closest('.model-picker-option');
    if (!option || !modelPickerSession) return;
    modelPickerSession.pending = option.dataset.modelId || '';
    updateModelPickerSelectionUI();
  });
  list?.addEventListener('dblclick', (event) => {
    const option = event.target.closest('.model-picker-option');
    if (!option || !modelPickerSession) return;
    const id = option.dataset.modelId || '';
    if (id) applyModelPickerSelection(id);
  });
  list?.addEventListener('keydown', (event) => {
    if (!modelPickerSession) return;
    const options = [...list.querySelectorAll('.model-picker-option')];
    if (!options.length) return;
    const currentIndex = options.indexOf(document.activeElement);
    let nextIndex = -1;
    if (event.key === 'ArrowDown') nextIndex = currentIndex < 0 ? 0 : Math.min(options.length - 1, currentIndex + 1);
    else if (event.key === 'ArrowUp') nextIndex = currentIndex <= 0 ? 0 : currentIndex - 1;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = options.length - 1;
    else if (event.key === 'Enter' && currentIndex >= 0) {
      event.preventDefault();
      const id = options[currentIndex].dataset.modelId || '';
      if (id) applyModelPickerSelection(id);
      return;
    }
    if (nextIndex >= 0) {
      event.preventDefault();
      const target = options[nextIndex];
      target.focus();
      modelPickerSession.pending = target.dataset.modelId || '';
      updateModelPickerSelectionUI();
    }
  });
  dialog.addEventListener('close', () => {
    dialog.returnValue = '';
    modelPickerSession = null;
  });
  // Safari 等不支持 closedby="any" 时按指针落点补齐点击遮罩关闭。
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (event) => {
      const rect = dialog.getBoundingClientRect();
      return event.clientX < rect.left || event.clientX > rect.right
        || event.clientY < rect.top || event.clientY > rect.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener('pointerdown', (event) => { pressedOutside = outside(event); });
    dialog.addEventListener('pointerup', (event) => {
      if (pressedOutside && outside(event) && dialog.open) dialog.close('backdrop');
      pressedOutside = false;
    });
  }
}

export function openModelPickerDialog({
  selectId,
  triggerId,
  customInputId = '',
  title = '选择要使用的模型',
  subtitle = '以下是模型提供商的可用模型，勾选要使用的模型。',
  confirmLabel = '选择模型',
  onRefresh = null,
} = {}) {
  bindModelPickerDialog();
  const dialog = $('#modelPickerDialog');
  const select = document.getElementById(selectId);
  if (!dialog || !select) return;
  const items = modelSelectCatalog(select);
  const current = String(select.value || '');
  const pending = current && current !== '__custom__' && items.some((item) => item.id === current)
    ? current
    : (items[0]?.id || '');
  modelPickerSession = { selectId, triggerId, customInputId, items, pending, onRefresh };
  const titleEl = $('#modelPickerTitle');
  const subEl = $('#modelPickerSubtitle');
  const confirmEl = $('#modelPickerConfirm');
  const search = $('#modelPickerSearch');
  if (titleEl) titleEl.textContent = title;
  if (subEl) subEl.textContent = subtitle;
  if (confirmEl) confirmEl.textContent = confirmLabel;
  if (search) search.value = '';
  renderModelPickerList();
  if (!dialog.open) dialog.showModal();
  const activeOption = $('#modelPickerList')?.querySelector('.model-picker-option.is-selected');
  activeOption?.scrollIntoView({ block: 'nearest' });
  if (items.length) search?.focus();
  else $('#modelPickerList button')?.focus();
}

export function openProviderModelPicker() {
  openModelPickerDialog({
    selectId: 'providerModel',
    triggerId: 'providerModelTrigger',
    customInputId: 'providerModelCustom',
    title: '选择默认模型',
    subtitle: '以下是模型提供商的可用模型，勾选要使用的默认模型。',
    confirmLabel: '确认选择',
    onRefresh: () => { void loadProviderModels({ automatic: false }); },
  });
}

// ============================================================
// 单模型独立参数（上下文、最大输出、温度、思考等级、视觉输入能力）
// ============================================================
const MODEL_OVERRIDE_EFFORT_LABELS = {
  auto: '自动',
  off: '关闭',
  low: '低',
  medium: '中',
  high: '高',
};

let providerModelOverridesDraft = {};
let modelOverrideSession = null;
let modelOverrideBound = false;

function cloneModelOverrides(raw) {
  const out = {};
  if (!raw || typeof raw !== 'object') return out;
  for (const [key, value] of Object.entries(raw)) {
    const name = String(key || '').trim();
    if (!name || !value || typeof value !== 'object') continue;
    const copy = { ...value };
    if (Object.keys(copy).length) out[name] = copy;
  }
  return out;
}

function modelOverrideSummaryChips(override) {
  if (!override || typeof override !== 'object') return [];
  const chips = [];
  if (Number(override.context_window) > 0) {
    chips.push(`上下文 ${Number(override.context_window).toLocaleString()}`);
  }
  if (Number(override.max_output_tokens) > 0) {
    chips.push(`输出 ${Number(override.max_output_tokens).toLocaleString()}`);
  }
  if (override.temperature !== undefined && override.temperature !== null && override.temperature !== '') {
    chips.push(`温度 ${override.temperature}`);
  }
  if (override.reasoning_effort && MODEL_OVERRIDE_EFFORT_LABELS[override.reasoning_effort]) {
    chips.push(`思考 ${MODEL_OVERRIDE_EFFORT_LABELS[override.reasoning_effort]}`);
  }
  if (override.supports_images === true) chips.push('视觉 支持图片');
  else if (override.supports_images === false) chips.push('视觉 纯文本');
  else if (override.supports_images === 'auto') chips.push('视觉 自动检测');
  return chips;
}

export function renderProviderModelOverrides() {
  const container = $('#providerModelOverrideList');
  if (!container) return;
  const entries = Object.entries(providerModelOverridesDraft);
  if (!entries.length) {
    container.innerHTML = '<p class="provider-overrides-empty">暂未设置单模型独立参数，全部模型默认继承上方配置。</p>';
    return;
  }
  container.replaceChildren();
  const frag = document.createDocumentFragment();
  for (const [modelName, override] of entries) {
    const row = document.createElement('div');
    row.className = 'provider-override-item';
    row.dataset.overrideModel = modelName;
    const main = document.createElement('div');
    main.className = 'provider-override-main';
    const title = document.createElement('div');
    title.className = 'provider-override-name';
    title.textContent = modelName;
    const chipsWrap = document.createElement('div');
    chipsWrap.className = 'provider-override-chips';
    for (const text of modelOverrideSummaryChips(override)) {
      const chip = document.createElement('span');
      chip.className = 'provider-override-chip';
      chip.textContent = text;
      chipsWrap.append(chip);
    }
    main.append(title, chipsWrap);
    const actions = document.createElement('div');
    actions.className = 'provider-override-actions';
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.className = 'control-button tiny';
    editBtn.dataset.overrideEdit = modelName;
    editBtn.textContent = '编辑';
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'control-button tiny';
    delBtn.dataset.overrideDelete = modelName;
    delBtn.textContent = '删除';
    actions.append(editBtn, delBtn);
    row.append(main, actions);
    frag.append(row);
  }
  container.append(frag);
}

function updateModelOverrideCapabilityHints(modelName) {
  const clean = String(modelName || '').trim();
  const cap = (state.providerModelCapabilities && state.providerModelCapabilities[clean]) || {};
  const syncCap = (value, hintId, btnId) => {
    const hint = $(hintId);
    const btn = $(btnId);
    const num = Number(value);
    const ok = Number.isFinite(num) && num > 0;
    if (hint) {
      hint.hidden = !ok;
      hint.textContent = ok ? `模型目录建议：${num.toLocaleString()}` : '';
    }
    if (btn) {
      btn.hidden = !ok;
      btn.dataset.capValue = ok ? String(num) : '';
    }
  };
  syncCap(cap.context_window, '#modelOverrideContextCap', '#applyModelOverrideContextCap');
  syncCap(cap.max_output_tokens, '#modelOverrideMaxOutCap', '#applyModelOverrideMaxOutCap');
  const visionHint = $('#modelOverrideVisionHint');
  if (visionHint) {
    const val = $('#modelOverrideSupportsImages')?.value || 'inherit';
    if (val === 'true') visionHint.textContent = '强制将该模型视为支持图片输入。';
    else if (val === 'false') visionHint.textContent = '强制将该模型视为纯文本，不发送原图。';
    else if (val === 'auto') visionHint.textContent = '覆盖供应商设定，按模型名与运行时探针自动检测视觉能力。';
    else if (typeof cap.supports_images === 'boolean') {
      visionHint.textContent = `模型目录报告：${cap.supports_images ? '支持图片' : '纯文本'}（当前跟随供应商默认）。`;
    } else {
      visionHint.textContent = '留作「跟随供应商默认」时，沿用供应商卡片里的视觉设置。';
    }
  }
}

function fillModelOverrideFields(override = {}, modelName = '') {
  const cw = override?.context_window;
  const mot = override?.max_output_tokens;
  const temp = override?.temperature;
  $('#modelOverrideContextWindow').value = cw ? String(cw) : '';
  $('#modelOverrideMaxOutputTokens').value = mot ? String(mot) : '';
  $('#modelOverrideTemperature').value = (temp !== undefined && temp !== null && temp !== '') ? String(temp) : '';
  $('#modelOverrideReasoningEffort').value = override?.reasoning_effort || 'inherit';
  if (override?.supports_images === true) $('#modelOverrideSupportsImages').value = 'true';
  else if (override?.supports_images === false) $('#modelOverrideSupportsImages').value = 'false';
  else if (override?.supports_images === 'auto') $('#modelOverrideSupportsImages').value = 'auto';
  else $('#modelOverrideSupportsImages').value = 'inherit';
  $('#modelOverrideError').textContent = '';
  const hasExisting = Boolean(override && Object.keys(override).length);
  const resetBtn = $('#modelOverrideReset');
  if (resetBtn) resetBtn.hidden = !hasExisting;
  updateModelOverrideCapabilityHints(modelName);
}

function collectModelOverrideFormValue() {
  const modelName = String($('#modelOverrideModel')?.value || '').trim();
  if (!modelName) throw new Error('请先选择或填写模型名称');
  if (modelName.length > 200) throw new Error('模型名称不能超过 200 个字符');
  const override = {};
  const parseIntField = (selector, label) => {
    const raw = String($(selector)?.value || '').trim();
    if (!raw) return;
    const num = Number(raw);
    if (!Number.isInteger(num) || num < 1 || num > 1048576) {
      throw new Error(`${label}必须是 1 到 1048576 之间的整数`);
    }
    return num;
  };
  const cw = parseIntField('#modelOverrideContextWindow', '上下文窗口 Tokens');
  if (cw !== undefined) override.context_window = cw;
  const mot = parseIntField('#modelOverrideMaxOutputTokens', '最大输出 Tokens');
  if (mot !== undefined) override.max_output_tokens = mot;
  const rawTemp = String($('#modelOverrideTemperature')?.value || '').trim();
  if (rawTemp) {
    const temp = Number(rawTemp);
    if (!Number.isFinite(temp) || temp < 0 || temp > 2) {
      throw new Error('温度必须是 0 到 2 之间的数字');
    }
    override.temperature = temp;
  }
  const effort = String($('#modelOverrideReasoningEffort')?.value || 'inherit');
  if (effort !== 'inherit') override.reasoning_effort = effort;
  const img = String($('#modelOverrideSupportsImages')?.value || 'inherit');
  if (img === 'true') override.supports_images = true;
  else if (img === 'false') override.supports_images = false;
  else if (img === 'auto') override.supports_images = 'auto';
  return { modelName, override };
}

function populateModelOverrideDatalist(candidates = []) {
  const list = $('#modelOverrideModelList');
  if (!list) return;
  const unique = [...new Set(candidates.map((item) => String(item || '').trim()).filter(Boolean))];
  list.replaceChildren(...unique.map((id) => {
    const opt = document.createElement('option');
    opt.value = id;
    return opt;
  }));
}

function openModelOverrideDialog({
  mode = 'draft',
  provider = null,
  modelName = '',
  candidates = [],
  existingOverrides = {},
  lockModelName = false,
} = {}) {
  bindModelOverrideDialog();
  const dialog = $('#modelOverrideDialog');
  if (!dialog) return;
  const cleanModel = String(modelName || '').trim();
  modelOverrideSession = {
    mode,
    provider,
    originalModelName: cleanModel,
    existingOverrides: cloneModelOverrides(existingOverrides),
    lockModelName,
  };
  populateModelOverrideDatalist([...candidates, ...Object.keys(existingOverrides || {}), cleanModel]);
  const modelInput = $('#modelOverrideModel');
  modelInput.value = cleanModel;
  modelInput.readOnly = Boolean(lockModelName);
  const providerName = String(provider?.name || $('#providerName')?.value || '当前供应商').trim();
  const hint = $('#modelOverrideProviderHint');
  if (hint) {
    hint.textContent = lockModelName
      ? `所属供应商：${providerName}`
      : `所属供应商：${providerName}；可从下拉候选里选，也可手填任意模型 ID。`;
  }
  const existing = cleanModel ? modelOverrideSession.existingOverrides[cleanModel] : null;
  fillModelOverrideFields(existing || {}, cleanModel);
  if (!dialog.open) dialog.showModal();
  if (!cleanModel && !lockModelName) modelInput.focus();
  else $('#modelOverrideContextWindow')?.focus();
}

export function openProviderModelOverrideEditor(modelName = '') {
  const select = $('#providerModel');
  const catalogIds = select ? modelSelectCatalog(select).map((item) => item.id) : [];
  const currentSelected = select?.value === '__custom__'
    ? String($('#providerModelCustom')?.value || '').trim()
    : String(select?.value || '').trim();
  const initialModel = String(modelName || '').trim() || (!providerModelOverridesDraft[currentSelected] ? currentSelected : '');
  openModelOverrideDialog({
    mode: 'draft',
    provider: { name: $('#providerName')?.value?.trim() || '当前供应商' },
    modelName: initialModel,
    candidates: [currentSelected, ...catalogIds],
    existingOverrides: providerModelOverridesDraft,
    lockModelName: Boolean(modelName),
  });
}

export function openComposerModelOverrideEditor(modelKey, modelName) {
  const provider = providerProfiles().find((item) => item.model_key === modelKey);
  if (!provider) {
    toast('未找到对应的供应商配置');
    return;
  }
  const select = $('#composerModelSelect');
  const candidates = select
    ? [...select.options].map((opt) => opt.value).filter((v) => v && v !== '__refresh_composer_models__')
    : [];
  openModelOverrideDialog({
    mode: 'instant',
    provider,
    modelName,
    candidates,
    existingOverrides: provider.model_overrides || {},
    lockModelName: true,
  });
}

async function commitModelOverride(resetToDefault = false) {
  const session = modelOverrideSession;
  const dialog = $('#modelOverrideDialog');
  if (!session) return;
  const errorBox = $('#modelOverrideError');
  if (errorBox) errorBox.textContent = '';
  let modelName = '';
  let override = {};
  try {
    if (resetToDefault) {
      modelName = String($('#modelOverrideModel')?.value || session.originalModelName || '').trim();
      if (!modelName) throw new Error('模型名称不能为空');
      override = {};
    } else {
      ({ modelName, override } = collectModelOverrideFormValue());
    }
  } catch (error) {
    if (errorBox) errorBox.textContent = error.message;
    return;
  }
  const hasAny = Object.keys(override).length > 0;
  if (session.mode === 'draft') {
    if (session.originalModelName && session.originalModelName !== modelName) {
      delete providerModelOverridesDraft[session.originalModelName];
    }
    if (hasAny) providerModelOverridesDraft[modelName] = override;
    else delete providerModelOverridesDraft[modelName];
    renderProviderModelOverrides();
    if (dialog?.open) dialog.close('confirm');
    return;
  }
  // instant 模式（对话输入区模型下拉直接保存）
  const saveBtn = $('#modelOverrideSave');
  const resetBtn = $('#modelOverrideReset');
  const prevText = saveBtn?.textContent || '保存参数';
  if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = '保存中…'; }
  if (resetBtn) resetBtn.disabled = true;
  try {
    const result = await api('/api/providers/model-override', {
      method: 'POST',
      body: {
        id: session.provider.id,
        kind: session.provider.kind || 'online',
        model_name: modelName,
        override: hasAny ? override : null,
      },
    });
    const nextMap = cloneModelOverrides(result.model_overrides);
    ['providers', 'model_profiles'].forEach((listKey) => {
      const target = (state.bootstrap?.[listKey] || []).find(
        (item) => item.id === session.provider.id && (item.kind || 'online') === (session.provider.kind || 'online'),
      );
      if (target) target.model_overrides = cloneModelOverrides(nextMap);
    });
    if ($('#providerDialog')?.open && $('#providerId')?.value === session.provider.id) {
      providerModelOverridesDraft = cloneModelOverrides(nextMap);
      renderProviderModelOverrides();
    }
    syncComposerModelPicker();
    if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
    document.dispatchEvent(new CustomEvent('cat-chat:model-overrides-updated'));
  }
    if (dialog?.open) dialog.close('confirm');
    toast(hasAny ? `已保存 ${modelName} 的独立参数` : `已恢复 ${modelName} 为供应商默认参数`);
  } catch (error) {
    if (errorBox) errorBox.textContent = error.message;
  } finally {
    if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = prevText; }
    if (resetBtn) resetBtn.disabled = false;
  }
}

export function bindModelOverrideDialog() {
  if (modelOverrideBound) return;
  const dialog = $('#modelOverrideDialog');
  if (!dialog) return;
  modelOverrideBound = true;
  $('#modelOverrideClose')?.addEventListener('click', () => dialog.close('cancel'));
  $('#modelOverrideCancel')?.addEventListener('click', () => dialog.close('cancel'));
  $('#modelOverrideForm')?.addEventListener('submit', (event) => {
    event.preventDefault();
    void commitModelOverride(false);
  });
  $('#modelOverrideReset')?.addEventListener('click', () => {
    void commitModelOverride(true);
  });
  $('#modelOverrideModel')?.addEventListener('input', () => {
    if (!modelOverrideSession) return;
    const name = String($('#modelOverrideModel')?.value || '').trim();
    const existing = modelOverrideSession.existingOverrides[name];
    if (existing) fillModelOverrideFields(existing, name);
    else updateModelOverrideCapabilityHints(name);
  });
  $('#modelOverrideSupportsImages')?.addEventListener('change', () => {
    updateModelOverrideCapabilityHints($('#modelOverrideModel')?.value || '');
  });
  $('#applyModelOverrideContextCap')?.addEventListener('click', () => {
    const val = $('#applyModelOverrideContextCap')?.dataset?.capValue || '';
    if (val) $('#modelOverrideContextWindow').value = val;
  });
  $('#applyModelOverrideMaxOutCap')?.addEventListener('click', () => {
    const val = $('#applyModelOverrideMaxOutCap')?.dataset?.capValue || '';
    if (val) $('#modelOverrideMaxOutputTokens').value = val;
  });
  $('#providerModelOverrideList')?.addEventListener('click', (event) => {
    const editBtn = event.target.closest('[data-override-edit]');
    if (editBtn) {
      openProviderModelOverrideEditor(editBtn.dataset.overrideEdit || '');
      return;
    }
    const delBtn = event.target.closest('[data-override-delete]');
    if (delBtn) {
      const target = delBtn.dataset.overrideDelete || '';
      if (target && target in providerModelOverridesDraft) {
        delete providerModelOverridesDraft[target];
        renderProviderModelOverrides();
      }
    }
  });
  document.addEventListener('cat-chat:open-model-override', (event) => {
    const detail = event.detail || {};
    if (detail.modelKey && detail.modelName) {
      openComposerModelOverrideEditor(detail.modelKey, detail.modelName);
    }
  });
  dialog.addEventListener('close', () => {
    dialog.returnValue = '';
    modelOverrideSession = null;
  });
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const outside = (event) => {
      const rect = dialog.getBoundingClientRect();
      return event.clientX < rect.left || event.clientX > rect.right
        || event.clientY < rect.top || event.clientY > rect.bottom;
    };
    let pressedOutside = false;
    dialog.addEventListener('pointerdown', (event) => { pressedOutside = outside(event); });
    dialog.addEventListener('pointerup', (event) => {
      if (pressedOutside && outside(event) && dialog.open) dialog.close('backdrop');
      pressedOutside = false;
    });
  }
}


