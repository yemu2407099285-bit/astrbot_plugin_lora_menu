import { h, render } from 'preact';
import { useState, useEffect, useMemo, useCallback, useRef } from 'preact/hooks';
import htm from 'htm';

const html = htm.bind(h);

/* ------------------------------------------------------------------ */
/* 内嵌桌面设计系统线性图标（按 LoRA-Roulette-Design 规范）              */
/* ------------------------------------------------------------------ */

const ROUL_ICONS = {
  sliders: 'M3 6h9m4 0h5M3 18h4m4 0h10M14 4v4M9 16v4M3 12h4m4 0h10M9 10v4',
  dice: 'M6 3h12a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V6a3 3 0 0 1 3-3M8 8h.2m7.8 0h.2M12 12h.2M8 16h.2m7.8 0h.2',
  down: 'm6 9 6 6 6-6',
  right: 'm9 6 6 6-6 6',
  search: 'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5',
  image: 'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2Zm-2 14 5-5 4 4 4-5 5 6M15 8h.1',
  filter: 'M3 5h18l-7 8v6l-4 2v-8Z',
  edit: 'M14 5 19 10M20 13v6q0 2-2 2H5q-2 0-2-2V6q0-2 2-2h6M18 2 8 12 7 17l5-1L22 6Z',
  refresh: 'M20 9a8.5 8.5 0 1 0 0 6M20 3v6h-6',
  fold: 'm6 10 6-6 6 6M6 19l6-6 6 6',
  expand: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  x: 'M5 5l14 14M19 5 5 19',
  pulse: 'M2 12h5l3-9 4 18 3-9h5',
  settings: 'M3 7h4m4 0h10M3 17h10m4 0h4M7 7a2 2 0 1 1 4 0 2 2 0 1 1-4 0M13 17a2 2 0 1 1 4 0 2 2 0 1 1-4 0',
  save: 'M4 3h13l4 4v14H3V3zM7 3v6h9V3M7 21v-8h10v8',
  swap: 'M3 8h18l-4-4M21 16H3l4 4',
  rank: 'M5 18v-6M12 18V4M19 18V9M2 21h20',
  star: 'm12 2 3 6.5 7 .9-5 5 .95 7L12 18l-6 3.4 1-7-5-5 7-.9Z',
  checksq: 'M20 12v8H4V4h11M9 10l3 3 10-10',
  bookmark: 'M6 3h12v18l-6-4-6 4z',
  pin: 'M16 3l5 5-3 .8-4 5 .5 4L6 9.5l4 .5 5-4zM10 14l-7 7',
  scale: 'M12 3v17M5 6h14M7 21h10M5 6l-4 9q4 4 8 0zM19 6l-4 9q4 4 8 0z',
};

function Ico({ name, className = '' }) {
  const d = ROUL_ICONS[name] || '';
  return html`<svg class=${'roul-ico ' + className} viewBox="0 0 24 24" aria-hidden="true"><path d=${d} /></svg>`;
}

/* ------------------------------------------------------------------ */
/* API 与基础工具                                                      */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'content-type': 'application/json' },
    ...options,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (res.status === 401 && window === window.top && ['/roulette', '/roulette.html'].includes(location.pathname)) {
    location.replace('/login.html?next=' + encodeURIComponent(location.pathname + location.search));
    throw Error('登录状态已失效');
  }
  const data = await res.json().catch(() => null);
  if (!res.ok || !data || (data.error && data.ok === undefined && !data.instance)) {
    const err = new Error(data?.error || `请求失败 ${res.status}`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

const fmt = (v, d = 2) =>
  v === null || v === undefined || Number.isNaN(Number(v)) ? '—' : Number(v).toFixed(d);

// 可选分数：1 ~ 5，步长 0.5
const SCORE_STEPS = (() => {
  const out = [];
  for (let s = 1; s <= 5; s += 0.5) out.push(s);
  return out;
})();

function formatLoraWLr(loras) {
  return (loras || [])
    .filter((l) => l && l.name)
    .map((l) => `<wlr:${l.name}:${Number(Number(l.weight || 0).toFixed(1))}:1:1>`)
    .join(', ');
}

async function copyText(text) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {}
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/* ------------------------------------------------------------------ */
/* 统一池计数与表单校验（02 / 03 / 06 / 14）                            */
/* ------------------------------------------------------------------ */

const SETTINGS_KEYS = [
  'countMin', 'countMax', 'weightMin', 'weightMax', 'biasMode', 'biasStrength',
  'width', 'height', 'steps', 'cfg', 'model', 'prompt', 'negative', 'pinnedOnly', 'loraPrefix',
];

function settingsToDraft(s) {
  const src = s || {};
  return {
    countMin: src.countMin != null ? String(src.countMin) : '2',
    countMax: src.countMax != null ? String(src.countMax) : '4',
    weightMin: src.weightMin != null ? String(src.weightMin) : '0.3',
    weightMax: src.weightMax != null ? String(src.weightMax) : '1',
    biasMode: String(src.biasMode || 'off'),
    biasStrength: src.biasStrength != null ? String(src.biasStrength) : '1',
    width: src.width != null ? String(src.width) : '832',
    height: src.height != null ? String(src.height) : '1216',
    steps: src.steps != null ? String(src.steps) : '12',
    cfg: src.cfg != null ? String(src.cfg) : '1',
    model: String(src.model || ''),
    loraPrefix: String(src.loraPrefix ?? 'moss'),
    prompt: String(src.prompt || ''),
    negative: String(src.negative || ''),
    pinnedOnly: !!src.pinnedOnly,
  };
}

function parseStrictNum(raw) {
  if (typeof raw === 'number') return Number.isFinite(raw) ? raw : NaN;
  const s = String(raw ?? '').trim();
  if (!s) return NaN;
  const n = Number(s);
  return Number.isFinite(n) ? n : NaN;
}

function validateDraftSettings(draft, batchRaw, needBatch = false) {
  const errors = {};
  const parsed = {};

  const checkInt = (key, label, min, max, raw) => {
    const n = parseStrictNum(raw);
    if (!Number.isInteger(n) || n < min || n > max) {
      errors[key] = `${label}应为 ${min}~${max} 的整数`;
    } else {
      parsed[key] = n;
    }
  };
  const checkFloat = (key, label, min, max, raw) => {
    const n = parseStrictNum(raw);
    if (!Number.isFinite(n) || n < min || n > max) {
      errors[key] = `${label}应为 ${min}~${max} 的有限数`;
    } else {
      parsed[key] = Math.round(n * 100) / 100;
    }
  };

  checkInt('countMin', '最少数量', 1, 12, draft.countMin);
  checkInt('countMax', '最多数量', 1, 12, draft.countMax);
  checkFloat('weightMin', '权重下限', 0, 2, draft.weightMin);
  checkFloat('weightMax', '权重上限', 0, 2, draft.weightMax);
  checkInt('width', '宽度', 64, 4096, draft.width);
  checkInt('height', '高度', 64, 4096, draft.height);
  checkInt('steps', '步数', 1, 100, draft.steps);
  checkFloat('cfg', 'CFG', 0, 20, draft.cfg);
  checkFloat('biasStrength', '加权强度', 0, 3, draft.biasStrength);

  const mode = String(draft.biasMode || 'off');
  if (!['off', 'score', 'rank', 'manual'].includes(mode)) errors.biasMode = '无效的偏好模式';
  else parsed.biasMode = mode;

  if (!errors.countMin && !errors.countMax && parsed.countMin > parsed.countMax) {
    errors.countMin = '最少数量不能大于最多数量';
    errors.countMax = '最多数量不能小于最少数量';
  }
  if (!errors.weightMin && !errors.weightMax && parsed.weightMin > parsed.weightMax) {
    errors.weightMin = '权重下限不能大于上限';
    errors.weightMax = '权重上限不能小于下限';
  }

  let batch = null;
  if (needBatch) {
    const bn = parseStrictNum(batchRaw);
    if (!Number.isInteger(bn) || bn < 1 || bn > 20) {
      errors.batch = '生成张数应为 1~20 的整数';
    } else {
      batch = bn;
    }
  }

  parsed.model = String(draft.model || '');
  parsed.loraPrefix = String(draft.loraPrefix ?? '').trim();
  parsed.prompt = String(draft.prompt || '');
  parsed.negative = String(draft.negative || '');
  parsed.pinnedOnly = !!draft.pinnedOnly;

  const firstKey = Object.keys(errors)[0];
  return {
    ok: !firstKey,
    error: firstKey ? errors[firstKey] : '',
    errors,
    settings: parsed,
    batch,
  };
}

function computePoolCounts(loras, draft) {
  const list = Array.isArray(loras) ? loras : [];
  const missing = list.filter((l) => l && l.missing);
  const pinned = list.filter((l) => l && l.pinned === true && !l.missing);
  const pinnedNames = new Set(pinned.map((l) => l.name));
  const randomPool = list.filter((l) => l && l.enabled !== false && !l.missing && !pinnedNames.has(l.name));
  const cMin = parseStrictNum(draft?.countMin);
  const cMax = parseStrictNum(draft?.countMax);
  const lo = Number.isInteger(cMin) ? Math.max(0, Math.min(cMin, randomPool.length)) : 0;
  const hi = Number.isInteger(cMax) ? Math.max(0, Math.min(cMax, randomPool.length)) : 0;
  const roundMin = draft?.pinnedOnly ? pinned.length : pinned.length + Math.min(lo, hi);
  const roundMax = draft?.pinnedOnly ? pinned.length : pinned.length + Math.max(lo, hi);
  const roundLabel = roundMin === roundMax ? String(roundMin) : `${roundMin}~${roundMax}`;
  return {
    pinned,
    randomPool,
    missing,
    totalValid: list.length - missing.length,
    roundMin,
    roundMax,
    roundLabel,
    extraLo: Math.min(lo, hi),
    extraHi: Math.max(lo, hi),
  };
}

/* ------------------------------------------------------------------ */
/* Toast & 通用确认弹窗（兼容沙盒 iframe，不依赖 window.confirm）         */
/* ------------------------------------------------------------------ */

function Toast({ toast }) {
  if (!toast) return null;
  return html`<div class="toast ${toast.kind || ''}" role="status">${toast.msg}</div>`;
}

function ConfirmModal({ dialog, onResolve }) {
  useEffect(() => {
    if (!dialog) return;
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        onResolve(null);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [dialog, onResolve]);

  if (!dialog) return null;
  const actions = dialog.actions || [
    { id: 'cancel', label: dialog.cancelText || '取消', ghost: true },
    { id: 'ok', label: dialog.okText || '确定', danger: !!dialog.danger },
  ];

  return html`
    <div class="modal-backdrop confirm-modal-backdrop" onClick=${() => onResolve(null)}>
      <div class="inst-modal confirm-modal" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
        <h3>${dialog.title || '确认操作'}</h3>
        <p>${dialog.message}</p>
        <div class="confirm-modal-foot">
          ${actions.map((a) => html`
            <button type="button"
                    class=${'btn small' + (a.ghost ? ' ghost' : '') + (a.danger ? ' danger-btn' : '')}
                    onClick=${() => onResolve(a.id)}>
              ${a.label}
            </button>
          `)}
        </div>
      </div>
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* 悬浮预览 & 单击大图预览（10）                                        */
/* ------------------------------------------------------------------ */

function HoverTip({ tip, previews }) {
  if (!tip) return null;
  const p = previews?.[tip.name];
  const W = 280;
  const H = Math.round((W * 1216) / 832);

  let left = tip.left - W - 14;
  if (left < 8) left = tip.left + tip.width + 14;
  if (left + W > window.innerWidth - 8) left = window.innerWidth - W - 8;

  let top = tip.top + tip.height / 2 - H / 2;
  top = Math.max(8, Math.min(top, window.innerHeight - H - 8));

  return html`
    <div class="hover-tip" style=${{ left: left + 'px', top: top + 'px', width: W + 'px' }}>
      ${p
        ? html`<img src=${p.image} alt=${tip.name} />`
        : html`<div class="hover-tip-empty">还没有预览图</div>`}
      <div class="hover-tip-label">
        ${p ? `${tip.name}　w=${p.weight}` : tip.name}
      </div>
    </div>
  `;
}

function PreviewZoomModal({ item, busy, onClose, onRegenerate }) {
  useEffect(() => {
    if (!item) return;
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [item, onClose]);

  if (!item) return null;
  return html`
    <div class="modal-backdrop preview-zoom-backdrop" onClick=${onClose}>
      <div class="preview-zoom-box" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
        <img src=${item.preview.image} alt=${item.name} />
        <div class="preview-zoom-foot">
          <span title=${item.name}>${item.name}（w=${item.preview.weight}）</span>
          <div class="preset-foot-btns">
            <button type="button" class="btn ghost small" disabled=${busy}
                    onClick=${() => { onRegenerate(item.name); onClose(); }}>
              ${busy ? '生成中…' : '重新生成预览'}
            </button>
            <button type="button" class="btn small" onClick=${onClose}>关闭</button>
          </div>
        </div>
      </div>
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* 设置面板（草稿已提升至 App：02 / 06 / 07 / 14）                       */
/* ------------------------------------------------------------------ */

function SettingsPanel({
  draft,
  batchStr,
  setBatchStr,
  dirtyKeys,
  fieldErrors,
  onDraftChange,
  onResetDraft,
  onSave,
  onDrawPreview,
  onGenerate,
  onGenerateDrawn,
  drawnResult,
  onClearDrawn,
  busy,
  modelsState,
  modelsBusy,
  onReloadModels,
  workflowCaps,
  poolCounts,
  onCopyText,
  narrowCollapsed,
  onToggleNarrowCollapse,
  isNarrow,
  isEmbedDesktop,
  onPin,
  onClearPins,
  onSetPinnedOnly,
}) {
  const [showFullModel, setShowFullModel] = useState(false);
  const [promptModalOpen, setPromptModalOpen] = useState(false);
  const [modelModalOpen, setModelModalOpen] = useState(false);

  useEffect(() => {
    if (!promptModalOpen && !modelModalOpen && !drawnResult) return;
    if (!isEmbedDesktop) return;
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (promptModalOpen) setPromptModalOpen(false);
        else if (modelModalOpen) setModelModalOpen(false);
        else if (drawnResult && onClearDrawn) onClearDrawn();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [isEmbedDesktop, promptModalOpen, modelModalOpen, drawnResult, onClearDrawn]);

  const onField = (key) => (e) => onDraftChange(key, e.target.value);
  const errOf = (k) => fieldErrors?.[k] || '';
  const clsOf = (k) => (errOf(k) ? 'field-invalid' : '');
  const filterField = html`
    <div class=${isEmbedDesktop ? 'roul-pair' : 'field-row'}>
      <label for="poolFilter">同步筛选</label>
      <input id="poolFilter" type="text" placeholder="留空同步全部" value=${draft.loraPrefix}
             onInput=${onField('loraPrefix')} />
      <small>默认 moss。保存后重新同步，请确认模型兼容。</small>
    </div>
  `;
  const biasOff = (draft.biasMode || 'off') === 'off';
  const modelMissing = modelsState?.models?.length > 0 && draft.model && !modelsState.models.includes(draft.model);

  if (isEmbedDesktop) {
    const pinnedList = poolCounts.pinned || [];
    const pinN = pinnedList.length;
    const onlyPinned = !!draft.pinnedOnly;
    const emptyPinnedOnly = onlyPinned && pinN === 0;
    const extraRange = poolCounts.extraLo === poolCounts.extraHi
      ? String(poolCounts.extraLo)
      : `${poolCounts.extraLo}–${poolCounts.extraHi}`;
    const swapDims = () => {
      const w = draft.width;
      const h = draft.height;
      onDraftChange('width', h);
      onDraftChange('height', w);
    };
    const stepBatch = (delta) => {
      const cur = Number(batchStr) || 1;
      const next = Math.max(1, Math.min(20, cur + delta));
      setBatchStr(String(next));
    };

    return html`
      <section class="roul-panel roul-settings" id="settings">
        <div class="roul-title roul-row">
          <${Ico} name="sliders" />
          <h2>抽卡设置</h2>
          <div class="roul-grow"></div>
          ${dirtyKeys.length > 0 && html`
            <button type="button" class="roul-plain roul-alt" title=${`还原 ${dirtyKeys.length} 项未保存草稿`} onClick=${onResetDraft}>
              还原 (${dirtyKeys.length})
            </button>
          `}
          <button type="button" class="roul-plain" onClick=${onSave} title="保存当前抽卡与生成设置">
            <${Ico} name="save" />
            <span>保存设置${dirtyKeys.length > 0 ? ' •' : ''}</span>
          </button>
        </div>

        <div class="roul-scroll roul-pad">
          <div class="roul-summary">
            <div class="roul-row">
              <b>本轮组合</b>
              <span class="roul-grow"></span>
              <label class="roul-row roul-only" title="仅使用固定 LoRA 生成，不额外随机抽取">
                仅固定
                <input type="checkbox" class="roul-switch"
                       checked=${onlyPinned}
                       disabled=${pinN === 0 && !onlyPinned}
                       onChange=${(e) => onSetPinnedOnly && onSetPinnedOnly(e.target.checked)} />
              </label>
            </div>
            <div class="roul-math roul-row">
              固定 <b>${pinN}</b>
              <small>+</small>
              随机 <b>${onlyPinned ? '0' : extraRange}</b>
              <small>=</small>
              <strong>${poolCounts.roundLabel}</strong> 个
              ${poolCounts.missing?.length > 0 && html`<span class="roul-miss-pill">失效 ${poolCounts.missing.length}</span>`}
            </div>
            <div class="roul-pins roul-row">
              ${pinnedList.length > 0
                ? html`
                    ${pinnedList.map((p) => html`
                      <button type="button" key=${p.name} class="roul-pin-chip" title=${`取消固定：${p.name}`}
                              onClick=${() => onPin && onPin(p.name, false)}>
                        <span class="roul-ellipsis">${p.name}</span>
                        <${Ico} name="x" />
                      </button>
                    `)}
                    ${pinnedList.length > 1 && html`
                      <button type="button" class="roul-pin-clear" onClick=${onClearPins}>全部取消</button>
                    `}
                  `
                : html`<small>${onlyPinned ? '请先在排行固定 LoRA' : '在排行点图钉可固定 LoRA'}</small>`}
            </div>
          </div>

          ${emptyPinnedOnly && html`
            <div class="roul-warn-inline">
              <span>固定组为空，无法仅固定生成</span>
              <button type="button" class="roul-plain" onClick=${() => onSetPinnedOnly ? onSetPinnedOnly(false) : onDraftChange('pinnedOnly', false)}>关闭仅固定</button>
            </div>
          `}

          ${filterField}
          <div class="roul-pair">
            <label>额外随机数量</label>
            <div class="roul-row">
              <input type="number" min="1" max="12" step="1" class=${clsOf('countMin')}
                     aria-label="最少随机数量" value=${draft.countMin}
                     onInput=${onField('countMin')} disabled=${onlyPinned} />
              <span>–</span>
              <input type="number" min="1" max="12" step="1" class=${clsOf('countMax')}
                     aria-label="最多随机数量" value=${draft.countMax}
                     onInput=${onField('countMax')} disabled=${onlyPinned} />
            </div>
          </div>
          ${(errOf('countMin') || errOf('countMax')) && html`<div class="field-err">${errOf('countMin') || errOf('countMax')}</div>`}

          <div class="roul-pair">
            <label>全局权重 <small>0 – 2</small></label>
            <div class="roul-row">
              <input type="number" min="0" max="2" step="0.1" class=${clsOf('weightMin')}
                     aria-label="最低权重" value=${draft.weightMin} onInput=${onField('weightMin')} />
              <span>–</span>
              <input type="number" min="0" max="2" step="0.1" class=${clsOf('weightMax')}
                     aria-label="最高权重" value=${draft.weightMax} onInput=${onField('weightMax')} />
            </div>
          </div>
          ${(errOf('weightMin') || errOf('weightMax')) && html`<div class="field-err">${errOf('weightMin') || errOf('weightMax')}</div>`}

          <div class="roul-fields">
            <label>
              偏好加权
              <select value=${draft.biasMode || 'off'} onChange=${onField('biasMode')}>
                <option value="off">均匀抽取</option>
                <option value="score">按评分</option>
                <option value="rank">按排名</option>
                <option value="manual">手动倍率</option>
              </select>
            </label>
            <label>
              强度
              <input type="number" min="0" max="3" step="0.1" class=${clsOf('biasStrength')}
                     aria-label="加权强度" value=${draft.biasStrength}
                     onInput=${onField('biasStrength')} disabled=${biasOff} />
            </label>
          </div>
          ${errOf('biasStrength') && html`<div class="field-err">${errOf('biasStrength')}</div>`}

          <hr class="roul-hr" />

          <div class="roul-row roul-sec-head">
            <h3>生成参数</h3>
            <div class="roul-grow"></div>
            <button type="button" class="roul-plain" onClick=${() => setModelModalOpen(true)}>
              底模管理 <${Ico} name="right" />
            </button>
          </div>

          <label class="roul-field">
            <span>底模${modelMissing ? html` <em class="roul-err-inline">· 实例清单中缺失</em>` : ''}</span>
            ${modelsState?.models?.length
              ? html`<select value=${draft.model} onChange=${onField('model')} title=${draft.model}>
                  ${modelsState.models.map((m) => html`<option value=${m}>${m}</option>`)}
                  ${modelsState.models.includes(draft.model)
                    ? null
                    : html`<option value=${draft.model}>${draft.model}（当前实例清单里没有）</option>`}
                </select>`
              : html`<input type="text" spellcheck="false" value=${draft.model} onInput=${onField('model')} title=${draft.model} />`}
          </label>
          ${modelMissing && html`<div class="field-err">当前底模不在「${modelsState.instance?.name || '当前实例'}」清单内，提交可能被 ComfyUI 拒绝</div>`}

          <div class="roul-field">
            <label>图像尺寸 <small>宽 × 高 · px</small></label>
            <div class="roul-row roul-dim-row">
              <input type="number" min="64" max="4096" step="16" class=${clsOf('width')}
                     aria-label="宽" value=${draft.width} onInput=${onField('width')} />
              <button type="button" class="roul-icon-btn" title="交换宽高" aria-label="交换宽高" onClick=${swapDims}>
                <${Ico} name="swap" />
              </button>
              <input type="number" min="64" max="4096" step="16" class=${clsOf('height')}
                     aria-label="高" value=${draft.height} onInput=${onField('height')} />
            </div>
          </div>
          ${(errOf('width') || errOf('height')) && html`<div class="field-err">${errOf('width') || errOf('height')}</div>`}

          <div class="roul-fields roul-even">
            <label>
              步数 Steps
              <input type="number" min="1" max="100" step="1" class=${clsOf('steps')}
                     aria-label="步数" value=${draft.steps} onInput=${onField('steps')} />
            </label>
            <label>
              CFG
              <input type="number" min="0" max="20" step="0.1" class=${clsOf('cfg')}
                     aria-label="CFG" value=${draft.cfg} onInput=${onField('cfg')} />
            </label>
          </div>
          ${(errOf('steps') || errOf('cfg')) && html`<div class="field-err">${errOf('steps') || errOf('cfg')}</div>`}

          <button type="button" class="roul-prompts-btn" onClick=${() => setPromptModalOpen(true)}>
            <${Ico} name="edit" />
            <span>提示词</span>
            <span class="roul-grow"></span>
            <small>
              正 ${(draft.prompt || '').length} / 负 ${(draft.negative || '').length}${workflowCaps && !workflowCaps.negativeSupported ? ' · 仅保存' : ''}
            </small>
            <${Ico} name="right" />
          </button>
        </div>

        <footer class="roul-foot">
          <div class="roul-row">
            <label>生成张数</label>
            <div class="roul-step roul-row">
              <button type="button" aria-label="减少张数" onClick=${() => stepBatch(-1)}>−</button>
              <input type="number" min="1" max="20" step="1" class=${clsOf('batch')}
                     aria-label="生成张数" value=${batchStr}
                     onInput=${(e) => setBatchStr(e.target.value)} />
              <button type="button" aria-label="增加张数" onClick=${() => stepBatch(1)}>+</button>
            </div>
            <span class="roul-grow"></span>
            <button type="button" class="roul-plain" disabled=${busy || emptyPinnedOnly} onClick=${onDrawPreview}>
              只抽不画
            </button>
          </div>
          ${errOf('batch') && html`<div class="field-err" style="margin-top:6px">${errOf('batch')}</div>`}
          <button type="button" class="roul-primary roul-draw-btn" disabled=${busy || emptyPinnedOnly} onClick=${onGenerate}>
            <${Ico} name="dice" />
            <span>${busy ? '生成中…' : '抽卡生成'}</span>
          </button>
        </footer>

        ${promptModalOpen && html`
          <div class="modal-backdrop" onClick=${() => setPromptModalOpen(false)}>
            <div class="inst-modal roul-dlg" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
              <div class="roul-title roul-row">
                <h2>提示词</h2>
                <span class="roul-grow"></span>
                <button type="button" class="roul-icon-btn" aria-label="关闭" onClick=${() => setPromptModalOpen(false)}>
                  <${Ico} name="x" />
                </button>
              </div>
              <div class="roul-dlg-inner">
                <label class="roul-field" style="margin-top:0">
                  <span>正向提示词 <small>${(draft.prompt || '').length} 字符</small></span>
                  <textarea rows="7" spellcheck="false" value=${draft.prompt} onInput=${onField('prompt')}></textarea>
                </label>
                <label class="roul-field">
                  <span>
                    负向提示词 <small>${(draft.negative || '').length} 字符${workflowCaps && !workflowCaps.negativeSupported ? ' · 此工作流仅保存' : ''}</small>
                  </span>
                  ${workflowCaps && !workflowCaps.negativeSupported && html`
                    <div class="neg-cap-note">${workflowCaps.negativeReason}</div>
                  `}
                  <textarea rows="5" spellcheck="false" value=${draft.negative} onInput=${onField('negative')}></textarea>
                </label>
              </div>
              <footer class="roul-foot roul-row" style="justify-content:flex-end">
                <button type="button" class="roul-btn" onClick=${() => setPromptModalOpen(false)}>关闭</button>
                <button type="button" class="roul-primary roul-btn" onClick=${() => { setPromptModalOpen(false); onSave(); }}>保存设置</button>
              </footer>
            </div>
          </div>
        `}

        ${modelModalOpen && html`
          <div class="modal-backdrop" onClick=${() => setModelModalOpen(false)}>
            <div class="inst-modal roul-dlg" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
              <div class="roul-title roul-row">
                <h2>底模管理</h2>
                <span class="roul-grow"></span>
                <button type="button" class="roul-icon-btn" aria-label="关闭" onClick=${() => setModelModalOpen(false)}>
                  <${Ico} name="x" />
                </button>
              </div>
              <div class="roul-dlg-inner">
                <p class="roul-muted">
                  当前实例：${modelsState?.instance?.name || '默认'} · 可用底模 ${modelsState?.models?.length ?? 0} 个
                </p>
                <div class="model-full">${draft.model || '（未选择底模）'}</div>
                ${modelMissing && html`
                  <div class="field-err">当前底模不在该实例清单内，请切换底模或重新读取列表。</div>
                `}
                <div class="roul-row">
                  <button type="button" class="roul-btn" disabled=${!!modelsBusy} onClick=${() => onReloadModels?.()}>
                    <${Ico} name="refresh" /> ${modelsBusy ? '读取中…' : '重新读取'}
                  </button>
                  <button type="button" class="roul-btn" disabled=${!draft.model} onClick=${() => onCopyText(draft.model, '底模名')}>
                    复制全名
                  </button>
                </div>
              </div>
            </div>
          </div>
        `}

        ${drawnResult && html`
          <div class="modal-backdrop" onClick=${() => onClearDrawn && onClearDrawn()}>
            <div class="inst-modal roul-dlg" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
              <div class="roul-title roul-row">
                <h2>本轮抽取结果</h2>
                <span class="roul-grow"></span>
                <button type="button" class="roul-icon-btn" aria-label="关闭" onClick=${() => onClearDrawn && onClearDrawn()}>
                  <${Ico} name="x" />
                </button>
              </div>
              <div class="roul-dlg-inner">
                <div class="roul-drawn-list">
                  ${(drawnResult.loras || []).map((l) => {
                    const isPin = pinnedList.some((p) => p.name === l.name);
                    return html`
                      <div class="roul-row roul-drawn-row" key=${l.name}>
                        <b class="roul-grow roul-ellipsis" title=${l.name}>${l.name}</b>
                        <small>${isPin ? '固定' : '随机'}</small>
                        <span class="roul-chip-w">${fmt(l.weight)}</span>
                      </div>
                    `;
                  })}
                </div>
                <pre class="preview" style="margin:0">${drawnResult.text}</pre>
                <p class="roul-muted">按本次结果生成会沿用此组合。回到主界面点击「抽卡生成」将重新随机抽取。</p>
              </div>
              <footer class="roul-foot roul-row" style="justify-content:flex-end">
                <button type="button" class="roul-btn" onClick=${() => onClearDrawn && onClearDrawn()}>关闭</button>
                <button type="button" class="roul-primary roul-btn"
                        disabled=${busy || !drawnResult.loras?.length}
                        onClick=${() => {
                          const loras = drawnResult.loras;
                          if (onClearDrawn) onClearDrawn();
                          onGenerateDrawn(loras);
                        }}>
                  按本次结果生成
                </button>
              </footer>
            </div>
          </div>
        `}
      </section>
    `;
  }

  return html`
    <aside class=${'panel settings' + (isNarrow && narrowCollapsed ? ' collapsed' : '')}>
      <div class="settings-head">
        <h2>抽卡设置</h2>
        ${isNarrow && html`
          <button type="button" class="fold-btn" aria-label=${narrowCollapsed ? '展开设置' : '折叠设置'}
                  onClick=${onToggleNarrowCollapse}>
            ${narrowCollapsed ? '展开 ▸' : '收起 ▾'}
          </button>
        `}
      </div>

      ${dirtyKeys.length > 0 && html`
        <div class="draft-banner">
          <span>有 ${dirtyKeys.length} 项未保存草稿</span>
          <button type="button" class="btn ghost small" onClick=${onResetDraft}>还原</button>
        </div>
      `}

      ${draft.pinnedOnly && poolCounts.pinned.length === 0 && html`
        <div class="warn-banner">
          <span>固定组为空，无法以「只跑固定」出图</span>
          <button type="button" class="btn ghost small" onClick=${() => onDraftChange('pinnedOnly', false)}>关闭仅固定</button>
        </div>
      `}

      ${filterField}
      <div class="field-row">
        <label>额外随机 LoRA 数量${draft.pinnedOnly ? html`<em class="lbl-note">（当前只跑固定组）</em>` : ''}</label>
        <div class="inline">
          <input type="number" min="1" max="12" step="1" class=${clsOf('countMin')}
                 aria-label="最少随机数量"
                 value=${draft.countMin} onInput=${onField('countMin')}
                 disabled=${!!draft.pinnedOnly} />
          <span class="sep">~</span>
          <input type="number" min="1" max="12" step="1" class=${clsOf('countMax')}
                 aria-label="最多随机数量"
                 value=${draft.countMax} onInput=${onField('countMax')}
                 disabled=${!!draft.pinnedOnly} />
        </div>
        ${(errOf('countMin') || errOf('countMax')) && html`<div class="field-err">${errOf('countMin') || errOf('countMax')}</div>`}
      </div>

      <div class="field-row">
        <label>全局权重范围（0~2）</label>
        <div class="inline">
          <input type="number" min="0" max="2" step="0.1" class=${clsOf('weightMin')}
                 aria-label="最低权重"
                 value=${draft.weightMin} onInput=${onField('weightMin')} />
          <span class="sep">~</span>
          <input type="number" min="0" max="2" step="0.1" class=${clsOf('weightMax')}
                 aria-label="最高权重"
                 value=${draft.weightMax} onInput=${onField('weightMax')} />
        </div>
        ${(errOf('weightMin') || errOf('weightMax')) && html`<div class="field-err">${errOf('weightMin') || errOf('weightMax')}</div>`}
      </div>

      <div class="field-row">
        <label>偏好加权</label>
        <div class="inline">
          <select value=${draft.biasMode || 'off'} onChange=${onField('biasMode')}>
            <option value="off">关闭（均匀抽）</option>
            <option value="score">按评分</option>
            <option value="rank">按排名</option>
            <option value="manual">按手填倍率</option>
          </select>
        </div>
      </div>

      <div class="field-row">
        <label>加权强度${biasOff ? html`<em class="lbl-note">（偏好关闭时不生效）</em>` : html`<em class="lbl-note">（指数，1 保持原倍率）</em>`}</label>
        <div class="inline">
          <input type="number" min="0" max="3" step="0.1" class=${clsOf('biasStrength')}
                 aria-label="加权强度"
                 value=${draft.biasStrength} onInput=${onField('biasStrength')}
                 disabled=${biasOff} />
          <span class="sep">次方</span>
        </div>
        ${errOf('biasStrength') && html`<div class="field-err">${errOf('biasStrength')}</div>`}
      </div>

      <div class="field-row">
        <label>待生成尺寸（宽 × 高）</label>
        <div class="inline">
          <input type="number" min="64" max="4096" step="16" class=${clsOf('width')}
                 aria-label="宽度"
                 value=${draft.width} onInput=${onField('width')} />
          <span class="sep">×</span>
          <input type="number" min="64" max="4096" step="16" class=${clsOf('height')}
                 aria-label="高度"
                 value=${draft.height} onInput=${onField('height')} />
        </div>
        ${(errOf('width') || errOf('height')) && html`<div class="field-err">${errOf('width') || errOf('height')}</div>`}
      </div>

      <div class="field-row">
        <label>steps（1~100） / cfg（0~20）</label>
        <div class="inline">
          <input type="number" min="1" max="100" step="1" class=${clsOf('steps')}
                 aria-label="步数"
                 value=${draft.steps} onInput=${onField('steps')} />
          <input type="number" min="0" max="20" step="0.1" class=${clsOf('cfg')}
                 aria-label="CFG"
                 value=${draft.cfg} onInput=${onField('cfg')} />
        </div>
        ${(errOf('steps') || errOf('cfg')) && html`<div class="field-err">${errOf('steps') || errOf('cfg')}</div>`}
      </div>

      <div class="field-row stack">
        <label>
          底模
          ${modelsState?.models?.length
            ? html`<em class=${'lbl-note ' + (modelMissing ? 'warn' : '')}>
                ${modelsState.instance?.name || ''} 上有 ${modelsState.models.length} 个${modelMissing ? ' · 当前不在清单里' : ''}
              </em>`
            : ''}
        </label>
        ${modelsState?.models?.length
          ? html`<select value=${draft.model} onChange=${onField('model')} title=${draft.model}>
              ${modelsState.models.map((m) => html`<option value=${m}>${m}</option>`)}
              ${modelsState.models.includes(draft.model)
                ? null
                : html`<option value=${draft.model}>${draft.model}（当前实例清单里没有）</option>`}
            </select>`
          : html`<input type="text" spellcheck="false" value=${draft.model} onInput=${onField('model')} title=${draft.model} />`}
        <div class="model-tools">
          <button type="button" class="btn ghost small" onClick=${() => onReloadModels?.()} disabled=${!!modelsBusy}>
            ${modelsBusy ? '读取中…' : '读底模'}
          </button>
          <button type="button" class="btn ghost small" onClick=${() => setShowFullModel((v) => !v)} disabled=${!draft.model}>
            ${showFullModel ? '收起全名' : '看全名'}
          </button>
          <button type="button" class="btn ghost small" onClick=${() => onCopyText(draft.model, '底模名')} disabled=${!draft.model}>
            复制
          </button>
        </div>
        ${showFullModel && draft.model && html`<div class="model-full">${draft.model}</div>`}
        ${modelMissing && html`<div class="field-err">当前底模不在「${modelsState.instance?.name || '当前实例'}」清单内，提交可能被 ComfyUI 拒绝</div>`}
      </div>

      <details class="prompt-details">
        <summary>正向提示词（${(draft.prompt || '').length} 字符）</summary>
        <textarea rows="10" spellcheck="false" value=${draft.prompt} onInput=${onField('prompt')}></textarea>
      </details>

      <details class="prompt-details">
        <summary>
          负向提示词（${(draft.negative || '').length} 字符）${workflowCaps && !workflowCaps.negativeSupported ? ' · 仅保存' : ''}
        </summary>
        ${workflowCaps && !workflowCaps.negativeSupported && html`
          <div class="neg-cap-note">${workflowCaps.negativeReason}</div>
        `}
        <textarea rows="6" spellcheck="false" value=${draft.negative} onInput=${onField('negative')}></textarea>
      </details>

      <div class="settings-actions">
        <button type="button" class="btn ghost" onClick=${onSave}>保存设置</button>
        <button type="button" class="btn ghost" onClick=${onDrawPreview}>只抽不画</button>
      </div>

      ${drawnResult && html`
        <pre class="preview">${drawnResult.text}</pre>
        <div class="preview-actions">
          <button type="button" class="btn small" disabled=${busy || !drawnResult.loras?.length}
                  onClick=${() => onGenerateDrawn(drawnResult.loras)}>
            按本次结果生成
          </button>
          <span class="preset-hint">直接再次点「抽卡生成」会重新随机</span>
        </div>
      `}

      <div class="generate-box">
        <div class="batch-row">
          <label>生成张数</label>
          <input type="number" min="1" max="20" step="1" class=${clsOf('batch')}
                 aria-label="生成张数"
                 value=${batchStr}
                 onInput=${(e) => setBatchStr(e.target.value)} />
        </div>
        ${errOf('batch') && html`<div class="field-err" style="margin:-6px 0 8px">${errOf('batch')}</div>`}
        <button type="button" class="btn big" disabled=${busy} onClick=${onGenerate}>
          ${busy ? '生成中…' : '抽卡生成'}
        </button>
      </div>
    </aside>
  `;
}

/* ------------------------------------------------------------------ */
/* 图库（01 / 05 / 13 / 14）                                           */
/* ------------------------------------------------------------------ */

function GalleryCard({ record, onOpen, onSavePreset, onFavorite, multiMode, selected, onToggleSelect, fitMode, isEmbedDesktop }) {
  const scored = typeof record.score === 'number';
  const [imgErr, setImgErr] = useState(false);
  const [retryKey, setRetryKey] = useState(0);

  useEffect(() => { setImgErr(false); }, [record.image, retryKey]);

  const handleActivate = () => {
    if (multiMode) {
      onToggleSelect && onToggleSelect(record.id);
      return;
    }
    onOpen(record.id);
  };
  const onKeyDown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      handleActivate();
    }
  };
  const dimTip = record.width && record.height ? `#${record.id} · 实际尺寸 ${record.width}×${record.height}` : `#${record.id}`;

  if (isEmbedDesktop) {
    return html`
      <div class=${'roul-tile ' + (multiMode && selected ? 'chosen ' : '') + (scored ? 'scored' : 'unscored')}
           tabIndex="0"
           role="button"
           aria-label=${`${dimTip}，${scored ? record.score + ' 分' : '未打分'}${multiMode ? (selected ? '，已选中' : '，未选中') : ''}`}
           aria-pressed=${multiMode ? String(!!selected) : undefined}
           title=${dimTip}
           onClick=${handleActivate}
           onKeyDown=${onKeyDown}>
        ${imgErr
          ? html`<div class="card-img-err">
              <span>图片加载失败</span>
              <button type="button" class="roul-btn" onClick=${(e) => { e.stopPropagation(); setRetryKey((k) => k + 1); }}>重试</button>
            </div>`
          : html`<img key=${retryKey}
                      class=${'roul-tile-img' + (fitMode === 'contain' ? ' fit-contain' : '')}
                      src=${record.image}
                      loading="lazy"
                      decoding="async"
                      alt=${dimTip}
                      onError=${() => setImgErr(true)} />`}
        ${multiMode
          ? html`<button type="button" class=${'roul-tile-btn roul-tile-fav' + (selected ? ' on' : '')}
                         aria-label=${selected ? '取消选中' : '选中'}
                         onClick=${(e) => { e.stopPropagation(); onToggleSelect && onToggleSelect(record.id); }}>
                   <${Ico} name="checksq" />
                 </button>`
          : html`
              <button type="button" class=${'roul-tile-btn roul-tile-fav' + (record.favorite ? ' liked' : '')}
                      aria-label=${record.favorite ? '取消收藏' : '收藏'}
                      title=${record.favorite ? '取消收藏' : '收藏'}
                      onClick=${(e) => { e.stopPropagation(); onFavorite && onFavorite(record.id, !record.favorite); }}>
                <${Ico} name="star" />
              </button>
              <div class="roul-row roul-tile-overlay">
                <button type="button" class="roul-tile-btn"
                        title="将这张图的 LoRA 串存为画风预设"
                        aria-label="存为画风预设"
                        onClick=${(e) => {
                          e.stopPropagation();
                          onSavePreset && onSavePreset({ record, loras: record.loras || [] });
                        }}>
                  <${Ico} name="bookmark" /><span>存预设</span>
                </button>
                <button type="button" class=${'roul-tile-btn roul-tile-score' + (scored ? ' rated' : '')}
                        aria-label=${scored ? `评分 ${record.score}` : '未打分'}
                        onClick=${(e) => { e.stopPropagation(); onOpen(record.id); }}>
                  ${scored ? html`<${Ico} name="star" />${Number(record.score).toFixed(1)}` : '未打分'}
                </button>
              </div>
            `}
      </div>
    `;
  }

  return html`
    <div class="card ${scored ? 'scored' : 'unscored'} ${multiMode ? 'selecting' : ''} ${selected ? 'selected' : ''}"
         tabIndex="0"
         role="button"
         aria-label=${`${dimTip}，${scored ? record.score + ' 分' : '未打分'}${multiMode ? (selected ? '，已选中' : '，未选中') : ''}`}
         aria-pressed=${multiMode ? String(!!selected) : undefined}
         title=${dimTip}
         onClick=${handleActivate}
         onKeyDown=${onKeyDown}>
      ${imgErr
        ? html`<div class="card-img-err">
            <span>图片加载失败</span>
            <button type="button" class="btn ghost small" onClick=${(e) => { e.stopPropagation(); setRetryKey((k) => k + 1); }}>重试</button>
          </div>`
        : html`<img key=${retryKey}
                    class=${'card-img' + (fitMode === 'contain' ? ' fit-contain' : '')}
                    src=${record.image}
                    loading="lazy"
                    decoding="async"
                    alt=${dimTip}
                    onError=${() => setImgErr(true)} />`}
      ${multiMode && html`<span class="card-check ${selected ? 'on' : ''}">${selected ? '✓' : ''}</span>`}
      ${record.favorite && html`<span class="card-fav" title="已收藏">★</span>`}
      ${!multiMode && html`
        <button type="button" class="card-save-preset"
                title="将这张图的 LoRA 串存为画风预设"
                onClick=${(e) => {
                  e.stopPropagation();
                  onSavePreset && onSavePreset({ record, loras: record.loras || [] });
                }}>
          存预设
        </button>
      `}
      <div class="card-score ${scored ? '' : 'is-unscored'}">
        ${scored ? html`<span class="score-num">${record.score}</span>` : html`<span class="score-none">未打分</span>`}
      </div>
    </div>
  `;
}

// 筛选 + 排序：图库和大图翻页共用同一套口径
function applyFilters(records, filters) {
  let out = records.slice();

  if (filters.status === 'unscored') out = out.filter((r) => typeof r.score !== 'number');
  if (filters.status === 'scored') out = out.filter((r) => typeof r.score === 'number');
  if (filters.status === 'fav') out = out.filter((r) => r.favorite);

  const minW = Number(filters.minWeight);
  const need = Array.isArray(filters.loraSet) ? filters.loraSet.filter(Boolean) : [];
  if (need.length) {
    out = out.filter((r) => {
      const rows = r.loras || [];
      const have = new Set(rows.map((l) => l.name));
      if (!need.every((n) => have.has(n))) return false;
      if (minW > 0) {
        const wMap = new Map(rows.map((l) => [l.name, Number(l.weight)]));
        return need.every((n) => (wMap.get(n) || 0) >= minW);
      }
      return true;
    });
  }
  if (filters.lora) {
    out = out.filter((r) =>
      (r.loras || []).some((l) => l.name === filters.lora && (!minW || Number(l.weight) >= minW))
    );
  } else if (minW > 0) {
    out = out.filter((r) => (r.loras || []).some((l) => Number(l.weight) >= minW));
  }

  const sc = (r) => (typeof r.score === 'number' ? r.score : -1);
  if (filters.sort === 'new') out.sort((a, b) => b.id - a.id);
  if (filters.sort === 'scoreDesc') out.sort((a, b) => sc(b) - sc(a) || b.id - a.id);
  if (filters.sort === 'scoreLow') out.sort((a, b) => sc(a) - sc(b) || b.id - a.id);
  if (filters.sort === 'unscored') {
    out.sort((a, b) => {
      const au = typeof a.score === 'number' ? 1 : 0;
      const bu = typeof b.score === 'number' ? 1 : 0;
      return au - bu || b.id - a.id;
    });
  }

  return out;
}

function Gallery({
  records, filters, setFilters, onOpen, onSavePreset, onFavorite, onDeleteMany,
  loras, cols, chosenCols, setCols, fitMode, setFitMode,
  isEmbedDesktop, onOpenRank, showRankBtnRef, activeJob, jobBusy, activeInstanceName, onStopJob,
}) {
  const list = useMemo(() => applyFilters(records, filters), [records, filters]);
  const [multiMode, setMultiMode] = useState(false);
  const [selIds, setSelIds] = useState([]);
  const [deleting, setDeleting] = useState(false);

  // 01：仅当筛选条件本身变化时清理不可见选中项（排序和滚动绝不清选）
  const filterKey = useMemo(() => JSON.stringify({
    status: filters.status,
    lora: filters.lora,
    loraSet: filters.loraSet || [],
    minWeight: filters.minWeight,
  }), [filters.status, filters.lora, filters.loraSet, filters.minWeight]);

  useEffect(() => {
    const visibleIds = new Set(list.map((r) => r.id));
    setSelIds((prev) => {
      const next = prev.filter((id) => visibleIds.has(id));
      return next.length === prev.length ? prev : next;
    });
  }, [filterKey, records]);

  const visibleIdSet = useMemo(() => new Set(list.map((r) => r.id)), [list]);
  const visibleSelIds = useMemo(() => selIds.filter((id) => visibleIdSet.has(id)), [selIds, visibleIdSet]);
  const selSet = useMemo(() => new Set(visibleSelIds), [visibleSelIds]);
  const allShownSelected = list.length > 0 && list.every((r) => selSet.has(r.id));

  const toggleSelect = (id) => {
    setSelIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };
  const toggleAllShown = () => {
    if (allShownSelected) {
      setSelIds((prev) => prev.filter((id) => !visibleIdSet.has(id)));
    } else {
      setSelIds((prev) => [...new Set([...prev, ...list.map((r) => r.id)])]);
    }
  };
  const exitMulti = () => {
    setMultiMode(false);
    setSelIds([]);
  };
  const doBatchDelete = async () => {
    // 01：冻结当前可见交集 ID；部分失败时保留失败项供重试
    const frozenIds = visibleSelIds.slice();
    if (!frozenIds.length || deleting || !onDeleteMany) return;
    setDeleting(true);
    try {
      const result = await onDeleteMany(frozenIds);
      if (!result || result.cancelled) return;
      if (result.failedIds && result.failedIds.length > 0) {
        setSelIds(result.failedIds);
      } else {
        exitMulti();
      }
    } finally {
      setDeleting(false);
    }
  };

  const setF = (key) => (e) => setFilters((f) => ({ ...f, [key]: e.target.value }));

  const need = Array.isArray(filters.loraSet) ? filters.loraSet.filter(Boolean) : [];
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerQ, setPickerQ] = useState('');
  const pickerRef = useRef(null);

  const countMap = useMemo(() => {
    const m = new Map();
    records.forEach((r) => (r.loras || []).forEach((l) => m.set(l.name, (m.get(l.name) || 0) + 1)));
    return m;
  }, [records]);

  const pickerAll = useMemo(() => {
    const names = new Set((loras || []).map((l) => (typeof l === 'string' ? l : l.name)));
    countMap.forEach((_, n) => names.add(n));
    return Array.from(names)
      .filter(Boolean)
      .map((n) => ({ name: n, n: countMap.get(n) || 0 }))
      .sort((a, b) => b.n - a.n || a.name.localeCompare(b.name));
  }, [loras, countMap]);

  const pickerRows = useMemo(() => {
    const q = pickerQ.trim().toLowerCase();
    const rows = q ? pickerAll.filter((l) => l.name.toLowerCase().includes(q)) : pickerAll;
    return rows.slice().sort((a, b) => (need.includes(b.name) ? 1 : 0) - (need.includes(a.name) ? 1 : 0));
  }, [pickerAll, pickerQ, need]);

  const toggleLora = useCallback((name) => {
    setFilters((f) => {
      const cur = Array.isArray(f.loraSet) ? f.loraSet : [];
      const has = cur.includes(name);
      return { ...f, lora: '', loraSet: has ? cur.filter((x) => x !== name) : [...cur, name] };
    });
  }, [setFilters]);

  useEffect(() => {
    if (!pickerOpen) return;
    const onDown = (e) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target)) setPickerOpen(false);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        setPickerOpen(false);
      }
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [pickerOpen]);

  const unscoredCount = records.filter((r) => typeof r.score !== 'number').length;
  const favCount = records.filter((r) => r.favorite).length;

  if (isEmbedDesktop) {
    const hasActiveFilter = need.length > 0 || !!filters.lora || (Number(filters.minWeight) > 0);
    const statusTabs = [
      ['all', '全部'],
      ['unscored', '未打分'],
      ['scored', '已打分'],
      ['fav', '收藏'],
    ];
    return html`
      <section class="roul-panel roul-history" id="history">
        <div class="roul-row roul-ghead">
          <button type="button" id="roulShowRank" ref=${showRankBtnRef} class="roul-btn roul-soft"
                  onClick=${() => onOpenRank && onOpenRank()} title="打开 LoRA 排行">
            <${Ico} name="rank" /> 排行
          </button>
          <h2>出图记录</h2>
          <b class="roul-counter">${list.length}</b>
          <span class="roul-grow"></span>
          <div class="roul-row roul-status-tabs" role="tablist" aria-label="记录状态筛选">
            ${statusTabs.map(([val, label]) => html`
              <button type="button" key=${val} role="tab"
                      aria-selected=${String(filters.status === val)}
                      class=${'roul-status-btn' + (filters.status === val ? ' active' : '')}
                      onClick=${() => setFilters((f) => ({ ...f, status: val }))}>
                ${val === 'fav' ? html`<${Ico} name="star" /> ${label}` : label}
              </button>
            `)}
          </div>
          <i class="roul-sep"></i>
          <button type="button"
                  class=${'roul-btn' + (multiMode ? ' active' : '')}
                  title="开启多选，可批量移除记录（保留磁盘原图）"
                  disabled=${!multiMode && list.length === 0}
                  onClick=${() => (multiMode ? exitMulti() : setMultiMode(true))}>
            <${Ico} name="checksq" /> 多选
          </button>
        </div>

        <div class="roul-row roul-toolbar">
          <select aria-label="排序" value=${filters.sort} onChange=${setF('sort')}>
            <option value="new">最新生成</option>
            <option value="scoreDesc">评分从高到低</option>
            <option value="scoreLow">评分从低到高</option>
            <option value="unscored">未打分优先</option>
          </select>

          <button type="button" class=${'roul-btn' + (hasActiveFilter ? ' active' : '')}
                  onClick=${() => setPickerOpen(true)}>
            <${Ico} name="filter" /> 筛选${need.length ? ` (${need.length})` : ''}
          </button>

          <button type="button" class="roul-plain roul-alt"
                  onClick=${() => {
                    setFilters({ sort: 'new', status: 'all', lora: '', loraSet: [], minWeight: '' });
                    setPickerQ('');
                    setPickerOpen(false);
                  }}>
            <${Ico} name="refresh" /> 重置
          </button>

          <span class="roul-grow"></span>

          <button type="button" class="roul-btn" title="切换缩略图完整显示或填充裁切"
                  onClick=${() => setFitMode(fitMode === 'contain' ? 'cover' : 'contain')}>
            <${Ico} name="expand" /> ${fitMode === 'contain' ? '完整显示' : '填充裁切'}
          </button>

          <select aria-label="每行张数" value=${String(chosenCols ?? cols)}
                  onChange=${(e) => setCols(Number(e.target.value))}
                  title=${chosenCols !== cols ? `偏好 ${chosenCols} 列，当前视口生效 ${cols} 列` : `当前 ${cols} 列`}>
            ${[2, 3, 4, 5, 6, 7, 8].map((n) => html`
              <option value=${n}>${n === chosenCols && chosenCols !== cols ? `偏好 ${n} · 当前 ${cols}` : `每行 ${n} 张`}</option>
            `)}
          </select>
        </div>

        ${(need.length > 0 || Number(filters.minWeight) > 0) && html`
          <div class="roul-row roul-bar roul-filter-chips">
            <small>已筛选：</small>
            ${need.map((n) => html`
              <button type="button" key=${n} class="roul-pin-chip" title=${`移除筛选：${n}`}
                      onClick=${() => setFilters((f) => ({ ...f, loraSet: (f.loraSet || []).filter((x) => x !== n) }))}>
                <span class="roul-ellipsis">${n}</span>
                <${Ico} name="x" />
              </button>
            `)}
            ${Number(filters.minWeight) > 0 && html`
              <button type="button" class="roul-pin-chip" title="清除最低权重筛选"
                      onClick=${() => setFilters((f) => ({ ...f, minWeight: '' }))}>
                权重 ≥ ${filters.minWeight} <${Ico} name="x" />
              </button>
            `}
          </div>
        `}

        ${multiMode && html`
          <div class="roul-row roul-bar">
            <b>已选 ${visibleSelIds.length} 张</b>
            <button type="button" class="roul-btn" onClick=${toggleAllShown} disabled=${list.length === 0}>
              ${allShownSelected ? '取消全选' : `全选当前结果 (${list.length})`}
            </button>
            <span class="roul-grow"></span>
            <button type="button" class="roul-btn roul-danger"
                    disabled=${visibleSelIds.length === 0 || deleting}
                    onClick=${doBatchDelete}>
              ${deleting ? '移除中…' : `移除记录 (${visibleSelIds.length})`}
            </button>
            <button type="button" class="roul-btn" onClick=${exitMulti} disabled=${deleting}>取消</button>
          </div>
        `}

        ${jobBusy && activeJob && html`
          <div class="roul-row roul-bar roul-job-bar">
            <span class="roul-live"><i></i>${activeJob.label || '生成批次'}</span>
            <b>${activeJob.done} / ${activeJob.total}</b>
            <progress value=${activeJob.total ? activeJob.done / activeJob.total : 0} max="1"></progress>
            <small class="roul-ellipsis" title="批次执行期间实例与参数已冻结，下一批使用新设置">
              ${activeJob.instanceName || activeInstanceName || '默认'} · 参数已冻结
            </small>
            <button type="button" class="roul-btn" disabled=${activeJob.stopMode === 'after-current'}
                    onClick=${() => onStopJob && onStopJob('after-current')}>
              ${activeJob.stopMode === 'after-current' ? '等待当前张…' : '停止后续'}
            </button>
            <button type="button" class="roul-btn roul-danger" onClick=${() => onStopJob && onStopJob('interrupt')}>
              中断当前
            </button>
          </div>
        `}

        <div class=${'roul-scroll roul-gallery-grid' + (fitMode === 'contain' ? ' roul-fit-full' : '')}
             id="gallery" data-cols=${cols} style=${{ '--cols': cols }}>
          ${list.length === 0
            ? html`<div class="roul-empty">
                <div>没有符合条件的记录</div>
                ${(hasActiveFilter || filters.status !== 'all') && html`
                  <button type="button" class="roul-btn" style="margin:12px auto 0"
                          onClick=${() => setFilters({ sort: 'new', status: 'all', lora: '', loraSet: [], minWeight: '' })}>
                    重置筛选
                  </button>
                `}
              </div>`
            : list.map((r) => html`<${GalleryCard}
                key=${r.id}
                record=${r}
                onOpen=${onOpen}
                onSavePreset=${onSavePreset}
                onFavorite=${onFavorite}
                multiMode=${multiMode}
                selected=${selSet.has(r.id)}
                onToggleSelect=${toggleSelect}
                fitMode=${fitMode}
                isEmbedDesktop=${true}
              />`)}
        </div>

        ${pickerOpen && html`
          <div class="modal-backdrop" onClick=${() => setPickerOpen(false)}>
            <div class="inst-modal roul-dlg" role="dialog" aria-modal="true" ref=${pickerRef}
                 onClick=${(e) => e.stopPropagation()}>
              <div class="roul-title roul-row">
                <h2>筛选记录</h2>
                <span class="roul-grow"></span>
                <button type="button" class="roul-icon-btn" aria-label="关闭" onClick=${() => setPickerOpen(false)}>
                  <${Ico} name="x" />
                </button>
              </div>
              <div class="roul-dlg-inner">
                <p class="roul-muted">同时包含选中的所有 LoRA，且各自达到最低权重阈值。</p>
                <div class="roul-search roul-row">
                  <${Ico} name="search" />
                  <input type="text" placeholder="搜索 LoRA 名…" value=${pickerQ}
                         onInput=${(e) => setPickerQ(e.target.value)} />
                </div>
                <div class="roul-picker-list">
                  ${pickerRows.length === 0
                    ? html`<div class="roul-empty" style="padding:20px 0">没有匹配的 LoRA</div>`
                    : pickerRows.map((l) => html`
                        <label class=${'roul-row roul-picker-row' + (need.includes(l.name) ? ' on' : '')} key=${l.name}>
                          <input type="checkbox" checked=${need.includes(l.name)} onChange=${() => toggleLora(l.name)} />
                          <span class="roul-grow roul-ellipsis" title=${l.name}>${l.name}</span>
                          <small>${l.n} 张</small>
                        </label>
                      `)}
                </div>
                <label class="roul-field" style="margin-top:0">
                  <span>最低权重 ≥ <small>0 – 2，留空不限</small></span>
                  <input type="number" step="0.1" min="0" max="2" placeholder="不限"
                         value=${filters.minWeight} onInput=${setF('minWeight')} />
                </label>
              </div>
              <footer class="roul-foot roul-row" style="justify-content:flex-end">
                <small style="margin-right:auto">已选 ${need.length} / ${pickerAll.length}</small>
                <button type="button" class="roul-btn"
                        onClick=${() => setFilters((f) => ({ ...f, loraSet: [], lora: '', minWeight: '' }))}>清空</button>
                <button type="button" class="roul-primary roul-btn" onClick=${() => setPickerOpen(false)}>完成</button>
              </footer>
            </div>
          </div>
        `}
      </section>
    `;
  }

  return html`
    <section class="gallery">
      <div class="toolbar">
        <div class="tool-group">
          <label>排序</label>
          <select value=${filters.sort} onChange=${setF('sort')}>
            <option value="new">最新</option>
            <option value="scoreDesc">分数高 → 低</option>
            <option value="scoreLow">分数低 → 高</option>
            <option value="unscored">未打分优先</option>
          </select>
        </div>

        <div class="tool-group">
          <label>状态</label>
          <select value=${filters.status} onChange=${setF('status')}>
            <option value="all">全部 (${records.length})</option>
            <option value="unscored">未打分 (${unscoredCount})</option>
            <option value="scored">已打分 (${records.length - unscoredCount})</option>
            <option value="fav">★ 收藏 (${favCount})</option>
          </select>
        </div>

        <div class="tool-group">
          <label>包含</label>
          <div class="lora-picker" ref=${pickerRef}>
            <button type="button" class="picker-btn ${need.length ? 'on' : ''}"
              onClick=${() => setPickerOpen((v) => !v)}>
              <span class="picker-btn-label">
                ${need.length ? `已选 ${need.length} 个` : '不限'}
              </span>
              <span class="picker-caret">▾</span>
            </button>
            ${pickerOpen && html`
              <div class="picker-pop">
                <input class="picker-search" type="text" placeholder="搜索 LoRA 名…"
                  value=${pickerQ} onInput=${(e) => setPickerQ(e.target.value)} />
                <div class="picker-list">
                  ${pickerRows.length === 0
                    ? html`<div class="picker-empty">没有匹配的 LoRA</div>`
                    : pickerRows.map((l) => html`
                      <label class="picker-row ${need.includes(l.name) ? 'on' : ''}">
                        <input type="checkbox" checked=${need.includes(l.name)}
                          onChange=${() => toggleLora(l.name)} />
                        <span class="picker-name" title=${l.name}>${l.name}</span>
                        ${typeof l.n === 'number' ? html`<em class="picker-count">${l.n}</em>` : ''}
                      </label>`)}
                </div>
                <div class="picker-foot">
                  <span class="picker-sum">${need.length} / ${pickerAll.length}</span>
                  <button type="button" class="btn ghost small"
                    onClick=${() => setFilters((f) => ({ ...f, loraSet: [], lora: '' }))}>清空</button>
                  <button type="button" class="btn small"
                    onClick=${() => setPickerOpen(false)}>完成</button>
                </div>
              </div>`}
          </div>
        </div>

        <div class="tool-group">
          <label>权重 ≥</label>
          <input type="number" step="0.1" min="0" max="2" placeholder="不限"
                 value=${filters.minWeight} onInput=${setF('minWeight')} />
        </div>

        ${filters.loraSet?.length
          ? html`<div class="tool-group tool-set">
              <label>组合</label>
              ${filters.loraSet.map((n) => html`
                <em class="set-chip" title=${n}
                    onClick=${() => setFilters((f) => ({ ...f, loraSet: f.loraSet.filter((x) => x !== n) }))}>
                  ${n}<b>×</b>
                </em>`)}
            </div>`
          : ''}

        <div class="tool-group">
          <label>每行</label>
          <select value=${String(chosenCols ?? cols)} onChange=${(e) => setCols(Number(e.target.value))}
                  title=${chosenCols !== cols ? `偏好 ${chosenCols} 列，当前视口生效 ${cols} 列` : `当前 ${cols} 列`}>
            ${[2, 3, 4, 5, 6, 7, 8].map((n) => html`
              <option value=${n}>${n === chosenCols && chosenCols !== cols ? `偏好 ${n}，当前 ${cols}` : `${n} 张`}</option>
            `)}
          </select>
        </div>

        <button type="button" class="btn ghost small"
                title="切换缩略图完整显示或填充裁切"
                onClick=${() => setFitMode(fitMode === 'contain' ? 'cover' : 'contain')}>
          ${fitMode === 'contain' ? '完整显示' : '填充裁切'}
        </button>

        <button type="button" class="btn ghost small"
          onClick=${() => {
            setFilters({ sort: 'new', status: 'all', lora: '', loraSet: [], minWeight: '' });
            setPickerQ('');
            setPickerOpen(false);
          }}>
          重置
        </button>

        ${!multiMode
          ? html`<button type="button" class="btn ghost small multi-btn"
                         title="开启多选，可批量移除记录（保留磁盘原图）"
                         disabled=${list.length === 0}
                         onClick=${() => setMultiMode(true)}>
                   多选
                 </button>`
          : html`
              <button type="button" class="btn ghost small" onClick=${toggleAllShown} disabled=${list.length === 0}>
                ${allShownSelected ? '取消全选' : `全选 (${list.length})`}
              </button>
              <button type="button" class="btn small danger-btn"
                      disabled=${visibleSelIds.length === 0 || deleting}
                      onClick=${doBatchDelete}>
                ${deleting ? '删除中…' : `删除 (${visibleSelIds.length})`}
              </button>
              <button type="button" class="btn ghost small" onClick=${exitMulti} disabled=${deleting}>
                取消
              </button>
            `}
      </div>

      ${list.length === 0
        ? html`<div class="empty-state">没有符合条件的记录</div>`
        : html`<div class="grid" data-cols=${cols} style=${{ '--cols': cols }}>
            ${list.map((r) => html`<${GalleryCard}
              key=${r.id}
              record=${r}
              onOpen=${onOpen}
              onSavePreset=${onSavePreset}
              multiMode=${multiMode}
              selected=${selSet.has(r.id)}
              onToggleSelect=${toggleSelect}
              fitMode=${fitMode}
            />`)}
          </div>`}
    </section>
  `;
}

/* ------------------------------------------------------------------ */
/* 排行缩略图（10 单击放大 + 13 真实路径回退 + 失败重试）                */
/* ------------------------------------------------------------------ */

function RankThumb({ name, prev, busy, editing, onShowTip, onHideTip, onZoom, onGenerate, rankBadge }) {
  const derivedThumb = prev
    ? (prev.thumb || (prev.image?.startsWith('/images/preview-sync-')
        ? '/images/thumbs/' + prev.image.slice('/images/'.length).replace(/\.[^.]+$/, '.jpg')
        : prev.image))
    : '';
  const [stage, setStage] = useState(0); // 0=derived, 1=fallback prev.image, 2=failed
  const [retrySeq, setRetrySeq] = useState(0);

  useEffect(() => { setStage(0); }, [prev?.image, prev?.thumb, retrySeq]);

  const activeSrc = !prev ? '' : (stage === 0 ? derivedThumb : stage === 1 ? prev.image : '');

  const onImgError = () => {
    if (stage === 0 && prev?.image && prev.image !== derivedThumb) {
      setStage(1);
    } else {
      setStage(2);
    }
  };

  const handleClick = (e) => {
    e.stopPropagation();
    if (busy) return;
    if (stage === 2) {
      setRetrySeq((k) => k + 1);
      return;
    }
    if (prev && activeSrc) {
      onZoom(name, prev);
    } else {
      onGenerate(name);
    }
  };

  return html`
    <div class="rank-thumb ${activeSrc ? 'has' : 'is-empty'}"
         tabIndex="0"
         role="button"
         aria-label=${activeSrc ? `放大查看 ${name} 预览图` : stage === 2 ? `重试加载 ${name} 预览图` : `生成 ${name} 预览图`}
         title=${activeSrc ? '悬停预览 · 点击放大（重新生成请点右侧 ⟳）' : stage === 2 ? '加载失败，点击重试' : '无预览图，点击生成'}
         onMouseEnter=${(e) => !editing && activeSrc && onShowTip(name, e)}
         onMouseLeave=${onHideTip}
         onClick=${handleClick}
         onKeyDown=${(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); handleClick(e); } }}>
      ${busy
        ? html`<span class="spinner"></span>`
        : stage === 2
          ? html`<span class="thumb-retry">加载失败<br/>点重试</span>`
          : activeSrc
            ? html`<img key=${`${stage}-${retrySeq}`} src=${activeSrc} alt=${name} loading="lazy" decoding="async" onError=${onImgError} />`
            : html`<span class="thumb-miss">无图</span>`}
      ${rankBadge != null && html`<em class="roul-rank-badge">${String(rankBadge).padStart(2, '0')}</em>`}
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* 排行（右侧固定：03 / 05 / 09 / 10 / 13 / 14）                        */
/* ------------------------------------------------------------------ */

function RankingPanel({
  stats,
  statsVersion,
  loras,
  previews,
  previewBusy,
  previewBatch,
  draft,
  poolCounts,
  onToggle,
  onBulk,
  onEnableTop,
  onPreview,
  onZoomPreview,
  onShowTip,
  onHideTip,
  onMakeMissing,
  onStopMissing,
  onRetryMissingFailed,
  onRange,
  onRangeReset,
  onBias,
  onPin,
  onClearPins,
  onPinCombo,
  onSearchCombo,
  onSetPinnedOnly,
  collapsed,
  onToggleCollapse,
  isEmbedDesktop,
  onToast,
}) {

  const [search, setSearch] = useState(()=>window.frameMemory?.get("search")??'');
  const [minSample, setMinSample] = useState(()=>window.frameMemory?.get("minSample")??'0');
  const [topN, setTopN] = useState('5');
  const [editName, setEditName] = useState(null);
  const [rMin, setRMin] = useState('');
  const [rMax, setRMax] = useState('');
  const [biasName, setBiasName] = useState(null);
  const [biasVal, setBiasVal] = useState('');
  const [comboSize, setComboSize] = useState(2);
  const [comboMinN, setComboMinN] = useState(1);
  const [comboData, setComboData] = useState(null);
  const [viewTab, setViewTab] = useState(()=>window.frameMemory?.get("viewTab")??'single');
  useEffect(()=>{for(const [k,v] of Object.entries({search,minSample,viewTab}))window.frameMemory?.update(k,v)},[search,minSample,viewTab]);
  const [openCombo, setOpenCombo] = useState(null);
  const [batchModalOpen, setBatchModalOpen] = useState(false);
  const [batchAction, setBatchAction] = useState('enable');
  const [thumbModalOpen, setThumbModalOpen] = useState(false);
  const [thumbScope, setThumbScope] = useState('scoped');
  const comboSeq = useRef(0);

  useEffect(() => {
    if (!batchModalOpen && !thumbModalOpen) return;
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (batchModalOpen) setBatchModalOpen(false);
        else if (thumbModalOpen) setThumbModalOpen(false);
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [batchModalOpen, thumbModalOpen]);

  const loraMap = useMemo(() => {
    const m = new Map();
    for (const l of loras) m.set(l.name, l);
    return m;
  }, [loras]);

  const hideTip = () => onHideTip && onHideTip();

  // 09：评分/编辑/删除/生成变更（statsVersion）时自动失效刷新组合排行，带序号防旧响应覆盖
  useEffect(() => {
    if (viewTab !== 'combo') return;
    const seq = ++comboSeq.current;
    api(`/api/combos?size=${comboSize}&minN=${comboMinN}&limit=30`)
      .then((r) => { if (seq === comboSeq.current) setComboData(r); })
      .catch((e) => { if (seq === comboSeq.current) setComboData({ error: e.message, combos: [] }); });
  }, [viewTab, comboSize, comboMinN, statsVersion]);

  const minNVal = Math.max(0, Number(minSample) || 0);
  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return stats.filter((s) => {
      if (q && !s.name.toLowerCase().includes(q)) return false;
      if (minNVal > 0 && (s.n || 0) < minNVal) return false;
      return true;
    });
  }, [stats, search, minNVal]);

  const hasFilter = !!(search.trim() || minNVal > 0);
  const scopedNames = useMemo(() => rows.map((r) => r.name), [rows]);

  // 10：按钮与执行器共享同一套候选 ID 计算口径（排除 missing 与正在生成的项）
  const busySet = useMemo(() => new Set(previewBusy), [previewBusy]);
  const missingScopedNames = useMemo(() => rows
    .filter((s) => {
      const m = loraMap.get(s.name);
      return m && !m.missing && !previews?.[s.name] && !busySet.has(s.name);
    })
    .map((s) => s.name), [rows, loraMap, previews, busySet]);

  const missingAllNames = useMemo(() => stats
    .filter((s) => {
      const m = loraMap.get(s.name);
      return m && !m.missing && !previews?.[s.name] && !busySet.has(s.name);
    })
    .map((s) => s.name), [stats, loraMap, previews, busySet]);

  const maxAvg = 5;
  const pinnedList = poolCounts.pinned;

  if (isEmbedDesktop) {
    const scopeNames = hasFilter ? scopedNames : null;
    const scopeDesc = hasFilter ? `当前筛选命中的 ${rows.length} 个单项` : `全部 ${stats.length} 个单项`;
    const runBatchModal = () => {
      setBatchModalOpen(false);
      if (batchAction === 'enable') onBulk(true, scopeNames);
      else if (batchAction === 'disable') onBulk(false, scopeNames);
      else onEnableTop(topN, scopeNames);
    };
    const openThumbAction = () => {
      if (previewBatch.running) return;
      if (hasFilter && missingAllNames.length > missingScopedNames.length) {
        setThumbScope(missingScopedNames.length ? 'scoped' : 'all');
        setThumbModalOpen(true);
      } else if (missingScopedNames.length > 0) {
        onMakeMissing(missingScopedNames, hasFilter ? '当前命中' : '全部');
      } else if (missingAllNames.length > 0) {
        onMakeMissing(missingAllNames, '全部');
      } else {
        onToast && onToast('所有可用 LoRA 均已有预览图', 'ok');
      }
    };

    return html`
      <section class="roul-panel roul-pool" id="pool">
        <div class="roul-title roul-row">
          <${Ico} name="rank" />
          <h2>LoRA 排行</h2>
          <div class="roul-grow"></div>
          <button type="button" class="roul-icon-btn" title="收起排行" aria-label="收起排行" onClick=${onToggleCollapse}>
            <${Ico} name="fold" />
          </button>
        </div>

        <div class="roul-ptop">
          <div class="roul-tabs roul-row" role="tablist" aria-label="排行视图">
            <button type="button" role="tab" aria-selected=${String(viewTab === 'single')}
                    class=${viewTab === 'single' ? 'active' : ''} onClick=${() => setViewTab('single')}>单个</button>
            <button type="button" role="tab" aria-selected=${String(viewTab === 'combo')}
                    class=${viewTab === 'combo' ? 'active' : ''} onClick=${() => setViewTab('combo')}>组合</button>
          </div>

          ${viewTab === 'single'
            ? html`
                <div class="roul-row roul-pctrl">
                  <div class="roul-search roul-row">
                    <${Ico} name="search" />
                    <input type="text" placeholder="搜索 LoRA" aria-label="搜索 LoRA"
                           value=${search} onInput=${(e) => setSearch(e.target.value)} />
                  </div>
                  <select aria-label="样本数" style="width:102px;flex:none"
                          value=${minSample} onChange=${(e) => setMinSample(e.target.value)}>
                    <option value="0">全部样本</option>
                    <option value="1">≥ 1 次</option>
                    <option value="3">≥ 3 次</option>
                    <option value="5">≥ 5 次</option>
                  </select>
                </div>
              `
            : html`
                <div class="roul-row roul-pctrl">
                  <select aria-label="组合件数" class="roul-grow"
                          value=${comboSize} onChange=${(e) => setComboSize(Number(e.target.value))}>
                    <option value="2">2 件组合</option>
                    <option value="3">3 件组合</option>
                    <option value="4">4 件组合</option>
                  </select>
                  <label style="white-space:nowrap">样本 ≥</label>
                  <input type="number" min="1" max="50" step="1" style="width:66px;flex:none"
                         aria-label="组合最低样本数" value=${comboMinN}
                         onInput=${(e) => setComboMinN(Math.max(1, Number(e.target.value) || 1))} />
                </div>
              `}

          <div class="roul-row roul-psub">
            <span>
              可随机 <b>${poolCounts.randomPool.length}</b> · 固定 <b>${pinnedList.length}</b>
              ${previewBusy.length ? html` · 预览中 <b>${previewBusy.length}</b>` : ''}
              ${poolCounts.missing.length ? html` · <em class="roul-err-inline">缺失 ${poolCounts.missing.length}</em>` : ''}
            </span>
            <span class="roul-grow"></span>
            ${viewTab === 'single' && html`
              <button type="button" class="roul-plain" onClick=${() => setBatchModalOpen(true)}>
                批量管理 <${Ico} name="down" />
              </button>
            `}
          </div>

          ${(previewBatch.running || previewBatch.failed.length > 0) && html`
            <div class="rank-batch-bar" style="margin-bottom:8px">
              <span>
                补图 ${previewBatch.done}/${previewBatch.total} · 成 ${previewBatch.succeeded} · 败 ${previewBatch.failed.length}
                ${previewBatch.skipped ? ` · 跳 ${previewBatch.skipped}` : ''}
              </span>
              <div class="preset-foot-btns">
                ${previewBatch.running && html`
                  <button type="button" class="roul-plain" onClick=${onStopMissing}>停止后续</button>
                `}
                ${!previewBatch.running && previewBatch.failed.length > 0 && html`
                  <button type="button" class="roul-plain" onClick=${onRetryMissingFailed}>重试失败 (${previewBatch.failed.length})</button>
                `}
              </div>
            </div>
          `}
        </div>

        <div class="roul-scroll roul-rank-list" id="list">
          ${viewTab === 'single'
            ? (rows.length === 0
                ? html`<div class="roul-empty">没有匹配的 LoRA</div>`
                : rows.map((s, i) => {
                    const meta = loraMap.get(s.name);
                    const isMissing = !!meta?.missing;
                    const isPinned = !!meta?.pinned;
                    const on = !isMissing && meta?.enabled !== false;
                    const prev = previews?.[s.name];
                    const busy = busySet.has(s.name);
                    const custom = meta && (meta.weightMin !== undefined || meta.weightMax !== undefined);
                    const lo = meta?.weightMin ?? draft?.weightMin ?? 0.3;
                    const hi = meta?.weightMax ?? draft?.weightMax ?? 1;
                    const editing = editName === s.name;
                    const statusLabel = isMissing ? '缺失' : isPinned ? '已固定' : on ? '已启用' : '未启用';
                    return html`
                      <div class=${'roul-item ' + (isPinned ? 'pin ' : (!on ? 'off ' : '')) + (editing || biasName === s.name ? 'editing' : '')}
                           key=${s.name}
                           onClick=${() => {
                             if (isMissing) return onToast && onToast('磁盘文件缺失，不可加入随机池', 'err');
                             if (isPinned) return onToast && onToast('取消固定后可调整随机池');
                             onToggle(s.name, !on);
                           }}>
                        <div class="roul-row roul-item-body">
                          <${RankThumb}
                            name=${s.name}
                            prev=${prev}
                            busy=${busy}
                            editing=${editing}
                            rankBadge=${i + 1}
                            onShowTip=${onShowTip}
                            onHideTip=${onHideTip}
                            onZoom=${onZoomPreview}
                            onGenerate=${onPreview}
                          />
                          <div class="roul-grow">
                            <div class="roul-row roul-cap">
                              <b class="roul-grow roul-ellipsis" title=${s.name}>${s.name}</b>
                              ${s.n > 0
                                ? html`<span class="roul-row roul-rating"><${Ico} name="star" />${fmt(s.weightedAvg, 1)}</span>`
                                : html`<small>—</small>`}
                            </div>
                            <div class="roul-row roul-info">
                              <span class=${custom ? 'custom' : ''} title="权重区间">${lo} – ${hi}</span>
                              <span>${s.n} 次评分${s.n > 0 && s.n < 3 ? ' · 样本少' : ''}</span>
                              ${isMissing && html`<em class="roul-err-inline">缺失</em>`}
                            </div>
                            <div class="roul-row roul-ops">
                              <button type="button" class=${isPinned ? 'active' : ''}
                                      disabled=${isMissing && !isPinned}
                                      aria-label=${isPinned ? `取消固定 ${s.name}` : `固定 ${s.name}`}
                                      aria-pressed=${String(isPinned)}
                                      title=${isPinned ? '取消固定' : '固定（必进结果，不进随机池）'}
                                      onClick=${(e) => { e.stopPropagation(); hideTip(); onPin(s.name, !isPinned); }}>
                                <${Ico} name="pin" />
                              </button>
                              <button type="button" class=${(meta?.bias || biasName === s.name) ? 'active' : ''}
                                      aria-label=${`设置 ${s.name} 手动偏好倍率`}
                                      aria-pressed=${String(biasName === s.name)}
                                      title=${meta?.bias ? `偏好倍率 ${meta.bias}×` : '设置手动偏好倍率'}
                                      onClick=${(e) => {
                                        e.stopPropagation();
                                        hideTip();
                                        if (biasName === s.name) return setBiasName(null);
                                        setEditName(null);
                                        setBiasName(s.name);
                                        setBiasVal(String(meta?.bias ?? ''));
                                      }}>
                                <${Ico} name="scale" />
                              </button>
                              <button type="button" class=${(custom || editing) ? 'active' : ''}
                                      aria-label=${`设置 ${s.name} 单独权重区间`}
                                      aria-pressed=${String(editing)}
                                      title="设置单独权重区间"
                                      onClick=${(e) => {
                                        e.stopPropagation();
                                        hideTip();
                                        if (editing) return setEditName(null);
                                        setBiasName(null);
                                        setEditName(s.name);
                                        setRMin(String(meta?.weightMin ?? ''));
                                        setRMax(String(meta?.weightMax ?? ''));
                                      }}>
                                <${Ico} name="sliders" />
                              </button>
                              <button type="button" disabled=${busy || isMissing}
                                      aria-label=${prev ? `重建 ${s.name} 预览图` : `生成 ${s.name} 预览图`}
                                      title=${prev ? '重建预览图' : '生成预览图'}
                                      onClick=${(e) => { e.stopPropagation(); onPreview(s.name); }}>
                                <${Ico} name="refresh" />
                              </button>
                              <span class=${'roul-grow roul-state-txt ' + (isMissing ? 'err' : isPinned ? 'pin' : on ? 'on' : 'off')}>
                                ${statusLabel}
                              </span>
                            </div>
                          </div>
                        </div>

                        ${biasName === s.name && html`
                          <div class="range-editor" onClick=${(e) => e.stopPropagation()}>
                            <span class="range-label">倍率 (0.1~10)</span>
                            <input type="number" min="0.1" max="10" step="0.1" value=${biasVal}
                                   placeholder="1" onInput=${(e) => setBiasVal(e.target.value)} />
                            <button type="button" class="roul-btn"
                                    onClick=${() => { onBias(s.name, biasVal === '' ? null : biasVal); setBiasName(null); }}>保存</button>
                            <button type="button" class="roul-plain roul-alt"
                                    onClick=${() => { onBias(s.name, null); setBiasName(null); }}>复位</button>
                          </div>
                        `}
                        ${editing && html`
                          <div class="range-editor" onClick=${(e) => e.stopPropagation()}>
                            <span class="range-label">区间</span>
                            <input type="number" min="0" max="2" step="0.05" value=${rMin}
                                   placeholder=${String(draft?.weightMin ?? '')}
                                   onInput=${(e) => setRMin(e.target.value)} />
                            <span>–</span>
                            <input type="number" min="0" max="2" step="0.05" value=${rMax}
                                   placeholder=${String(draft?.weightMax ?? '')}
                                   onInput=${(e) => setRMax(e.target.value)} />
                            <button type="button" class="roul-btn"
                                    onClick=${() => { onRange(s.name, rMin === '' ? null : rMin, rMax === '' ? null : rMax); setEditName(null); }}>保存</button>
                            <button type="button" class="roul-plain roul-alt"
                                    onClick=${() => { onRange(s.name, null, null); setEditName(null); }}>跟随全局</button>
                          </div>
                        `}
                      </div>
                    `;
                  }))
            : (comboData?.error
                ? html`<div class="roul-empty">读组合失败：${comboData.error}</div>`
                : !comboData
                  ? html`<div class="roul-empty">加载中…</div>`
                  : !comboData.combos?.length
                    ? html`<div class="roul-empty">还没有满足条件的组合，多抽几张再打分</div>`
                    : html`
                        ${comboData.combos.map((c, idx) => {
                          const rangeOf = (n) => {
                            const meta = loraMap.get(n);
                            const lo = meta?.weightMin ?? draft?.weightMin ?? 0.3;
                            const hi = meta?.weightMax ?? draft?.weightMax ?? 1;
                            return `${fmt(lo, 1)}–${fmt(hi, 1)}`;
                          };
                          return html`
                            <div class="roul-item roul-combo" key=${c.key}>
                              <div class="roul-row">
                                <b class="roul-grow">组合 ${idx + 1}</b>
                                <small>${c.n} 次评分${c.best >= 5 ? ' · 满分' : ''}</small>
                                <span class="roul-row roul-rating"><${Ico} name="star" />${fmt(c.shrunk, 1)}</span>
                              </div>
                              <div class="roul-combo-members">
                                ${c.names.map((n) => html`
                                  <div class="roul-row roul-combo-mem" key=${n}>
                                    <span class="roul-grow roul-ellipsis" title=${n}>${n}</span>
                                    <small>${rangeOf(n)}</small>
                                  </div>
                                `)}
                              </div>
                              <small class="roul-combo-note">
                                ${draft?.pinnedOnly ? '固定本组将只跑这组（不额外随机）' : `固定本组后额外随机 ${draft?.countMin ?? 1}–${draft?.countMax ?? 1} 个`}
                              </small>
                              <div class="roul-row roul-combo-acts">
                                <button type="button" class="roul-btn"
                                        onClick=${() => onPinCombo(c.names, true, !draft?.pinnedOnly, false)}>固定本组</button>
                                <button type="button" class="roul-btn roul-soft"
                                        title="仅固定本组并立即生成 1 张"
                                        onClick=${() => onPinCombo(c.names, true, false, true)}>只跑这组</button>
                                <button type="button" class="roul-btn"
                                        title="在图库中筛选同时包含这组 LoRA 的图片"
                                        onClick=${() => onSearchCombo(c.names)}>搜这组图</button>
                              </div>
                            </div>
                          `;
                        })}
                        <p class="roul-muted" style="text-align:center;padding:6px 4px 10px">
                          均分已按全局 ${fmt(comboData?.globalAvg ?? 0)} 收缩 · 评分后自动刷新
                        </p>
                      `)}
        </div>

        <footer class="roul-foot roul-row roul-pool-foot">
          <button type="button" class="roul-plain" disabled=${previewBatch.running} onClick=${openThumbAction}>
            <${Ico} name="image" />
            <span>
              ${previewBatch.running
                ? `补图中 ${previewBatch.done}/${previewBatch.total}`
                : `补齐预览图${missingAllNames.length ? ` (${missingAllNames.length})` : ''}`}
            </span>
          </button>
          <span class="roul-grow"></span>
          <button type="button" class="roul-plain roul-alt" onClick=${onRangeReset}>跟随全局权重</button>
        </footer>

        ${batchModalOpen && html`
          <div class="modal-backdrop" onClick=${() => setBatchModalOpen(false)}>
            <div class="inst-modal roul-dlg" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
              <div class="roul-title roul-row">
                <h2>批量管理</h2>
                <span class="roul-grow"></span>
                <button type="button" class="roul-icon-btn" aria-label="关闭" onClick=${() => setBatchModalOpen(false)}>
                  <${Ico} name="x" />
                </button>
              </div>
              <div class="roul-dlg-inner">
                <p class="roul-muted">将作用于「${scopeDesc}」，已固定项不受禁用影响。</p>
                <select value=${batchAction} onChange=${(e) => setBatchAction(e.target.value)}>
                  <option value="enable">${hasFilter ? `启用当前命中 (${rows.length})` : '启用全部'}</option>
                  <option value="disable">${hasFilter ? `禁用当前命中 (${rows.length})` : '禁用全部'}</option>
                  <option value="top">${hasFilter ? '只启用当前命中前 N 名' : '只启用全部前 N 名'}</option>
                </select>
                ${batchAction === 'top' && html`
                  <label class="roul-field" style="margin-top:0">
                    <span>保留前 N 名（1–200）</span>
                    <input type="number" min="1" max="200" step="1" value=${topN}
                           onInput=${(e) => setTopN(e.target.value)} />
                  </label>
                `}
              </div>
              <footer class="roul-foot roul-row" style="justify-content:flex-end">
                <button type="button" class="roul-btn" onClick=${() => setBatchModalOpen(false)}>取消</button>
                <button type="button" class="roul-primary roul-btn" onClick=${runBatchModal}>应用</button>
              </footer>
            </div>
          </div>
        `}

        ${thumbModalOpen && html`
          <div class="modal-backdrop" onClick=${() => setThumbModalOpen(false)}>
            <div class="inst-modal roul-dlg" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
              <div class="roul-title roul-row">
                <h2>补齐缺失预览图</h2>
                <span class="roul-grow"></span>
                <button type="button" class="roul-icon-btn" aria-label="关闭" onClick=${() => setThumbModalOpen(false)}>
                  <${Ico} name="x" />
                </button>
              </div>
              <div class="roul-dlg-inner">
                <select value=${thumbScope} onChange=${(e) => setThumbScope(e.target.value)}>
                  <option value="scoped" disabled=${missingScopedNames.length === 0}>当前筛选命中缺失 (${missingScopedNames.length})</option>
                  <option value="all">全部缺失 (${missingAllNames.length})</option>
                </select>
                <p class="roul-muted">生成中可随时点「停止后续」，结束后可仅重试失败项。</p>
              </div>
              <footer class="roul-foot roul-row" style="justify-content:flex-end">
                <button type="button" class="roul-btn" onClick=${() => setThumbModalOpen(false)}>取消</button>
                <button type="button" class="roul-primary roul-btn"
                        onClick=${() => {
                          setThumbModalOpen(false);
                          if (thumbScope === 'scoped') onMakeMissing(missingScopedNames, '当前命中');
                          else onMakeMissing(missingAllNames, '全部');
                        }}>开始补图</button>
              </footer>
            </div>
          </div>
        `}
      </section>
    `;
  }

  return html`
    <aside class=${'panel ranking' + (collapsed ? ' collapsed' : '')}>
      <div class="ranking-head">
        <h2>${collapsed ? '固定 LoRA' : viewTab === 'combo' ? '组合排行' : 'LoRA 排行'}</h2>
        <span class="pool-info">
          ${collapsed
            ? html`${pinnedList.length} 个固定`
            : html`${previewBusy.length ? html`预览中 ${previewBusy.length} · ` : ''}固定 ${pinnedList.length} · 可随机 ${poolCounts.randomPool.length}`}
        </span>
        <button type="button" class="fold-btn" aria-label=${collapsed ? '展开完整排行' : '折叠成只显示固定 LoRA'}
                title=${collapsed ? '展开完整排行' : '折叠成只显示固定 LoRA'}
                onClick=${onToggleCollapse}>${collapsed ? '▸' : '▾'}</button>
      </div>

      <div class="pool-breakdown">
        固定 ${pinnedList.length} · 可随机 ${poolCounts.randomPool.length} · 本轮 ${poolCounts.roundLabel}
        ${poolCounts.missing.length > 0 ? html` · <span class="rank-missing-tag">失效 ${poolCounts.missing.length}</span>` : ''}
      </div>

      <div class="pin-dock">
        <div class="pin-head">
          <h3>固定 LoRA <span class="pin-count">${pinnedList.length}</span></h3>
          <button type="button" class="btn ghost small" onClick=${onClearPins} disabled=${!pinnedList.length}>全部取消</button>
        </div>

        ${pinnedList.length
          ? html`<div class="pin-list">
              ${pinnedList.map((p) => html`
                <span class="pin-chip" title="点一下取消固定" onClick=${() => onPin(p.name, false)}>
                  ${p.name}<b>×</b>
                </span>
              `)}
            </div>`
          : html`<p class="pin-empty">还没固定。点排行里的 📌 钉住，固定项必定出现且不进随机池。</p>`}

        <label class="pin-check ${pinnedList.length ? '' : 'off'}">
          <input type="checkbox" checked=${!!draft?.pinnedOnly}
                 disabled=${!pinnedList.length && !draft?.pinnedOnly}
                 onChange=${(e) => onSetPinnedOnly(e.target.checked)} />
          只跑固定的，不加随机
        </label>

        ${pinnedList.length
          ? (draft?.pinnedOnly
              ? html`<p class="pin-tip only">当前：<b>只跑这几个</b>，共 ${pinnedList.length} 个</p>`
              : html`<p class="pin-tip">额外再随机抽 ${poolCounts.extraLo === poolCounts.extraHi ? poolCounts.extraLo : `${poolCounts.extraLo}~${poolCounts.extraHi}`} 个，本轮合计 ${poolCounts.roundLabel} 个</p>`)
          : ''}
      </div>

      <div class="view-tabs">
        <button type="button" class=${'view-tab ' + (viewTab === 'single' ? 'active on' : '')}
                onClick=${() => setViewTab('single')}>单个</button>
        <button type="button" class=${'view-tab ' + (viewTab === 'combo' ? 'active on' : '')}
                onClick=${() => setViewTab('combo')}>组合</button>
      </div>

      ${viewTab === 'single' && html`
        <div class="ranking-tools">
          <div class="mini-row">
            <input type="text" placeholder="搜索名称…" value=${search}
                   onInput=${(e) => setSearch(e.target.value)} />
            <select style="width:94px;flex:none" aria-label="最低样本数过滤"
                    value=${minSample} onChange=${(e) => setMinSample(e.target.value)}>
              <option value="0">全部样本</option>
              <option value="1">≥1 次</option>
              <option value="3">≥3 次</option>
              <option value="5">≥5 次</option>
            </select>
          </div>
          <div class="mini-row">
            <button type="button" class="btn ghost small"
                    onClick=${() => onBulk(true, hasFilter ? scopedNames : null)}>
              ${hasFilter ? `启用命中 (${rows.length})` : '全启用'}
            </button>
            <button type="button" class="btn ghost small"
                    onClick=${() => onBulk(false, hasFilter ? scopedNames : null)}>
              ${hasFilter ? `禁用命中 (${rows.length})` : '全禁用'}
            </button>
          </div>
          <div class="mini-row">
            <input type="number" min="1" max="200" step="1"
                   placeholder=${hasFilter ? `命中内前 N 名` : '只启用前 N 名'}
                   value=${topN}
                   onInput=${(e) => setTopN(e.target.value)} />
            <button type="button" class="btn ghost small"
                    onClick=${() => onEnableTop(topN, hasFilter ? scopedNames : null)}>应用</button>
          </div>
          <div class="mini-row">
            <button type="button" class="btn ghost small"
                    disabled=${previewBatch.running || missingScopedNames.length === 0}
                    onClick=${() => onMakeMissing(missingScopedNames, hasFilter ? '当前命中' : '全部')}>
              ${previewBatch.running
                ? `补图中 ${previewBatch.done}/${previewBatch.total}…`
                : `${hasFilter ? '补齐命中缺失预览图' : '补齐缺失预览图'}${missingScopedNames.length ? ` (${missingScopedNames.length})` : ''}`}
            </button>
            ${hasFilter && missingAllNames.length > missingScopedNames.length && !previewBatch.running && html`
              <button type="button" class="btn ghost small" style="flex:none"
                      onClick=${() => onMakeMissing(missingAllNames, '全部')}>
                补齐全部 (${missingAllNames.length})
              </button>
            `}
          </div>

          ${(previewBatch.running || previewBatch.failed.length > 0) && html`
            <div class="rank-batch-bar">
              <span>
                成功 ${previewBatch.succeeded} · 失败 ${previewBatch.failed.length}
                ${previewBatch.skipped ? ` · 跳过 ${previewBatch.skipped}` : ''}
                ${previewBatch.running ? ` · 剩 ${Math.max(0, previewBatch.total - previewBatch.done)}` : ''}
              </span>
              <div class="preset-foot-btns">
                ${previewBatch.running && html`
                  <button type="button" class="btn ghost small" onClick=${onStopMissing}>停止后续</button>
                `}
                ${!previewBatch.running && previewBatch.failed.length > 0 && html`
                  <button type="button" class="btn ghost small" onClick=${onRetryMissingFailed}>
                    重试失败 (${previewBatch.failed.length})
                  </button>
                `}
              </div>
            </div>
          `}
        </div>

        <div class="ranking-list">
          ${rows.map((s, i) => {
            const meta = loraMap.get(s.name);
            const isMissing = !!meta?.missing;
            const on = !isMissing && meta?.enabled !== false;
            const prev = previews?.[s.name];
            const busy = busySet.has(s.name);
            const barW = Math.max(2, (s.weightedAvg / maxAvg) * 42);
            const custom = meta && (meta.weightMin !== undefined || meta.weightMax !== undefined);
            const lo = meta?.weightMin ?? draft?.weightMin ?? 0.3;
            const hi = meta?.weightMax ?? draft?.weightMax ?? 1;
            const editing = editName === s.name;
            return html`
              <div class="rank-item rank-card ${on ? '' : 'off'} ${editing ? 'editing' : ''}" key=${s.name}>
                <div class="rank-row-wrap">
                  <${RankThumb}
                    name=${s.name}
                    prev=${prev}
                    busy=${busy}
                    editing=${editing}
                    onShowTip=${onShowTip}
                    onHideTip=${onHideTip}
                    onZoom=${onZoomPreview}
                    onGenerate=${onPreview}
                  />
                  <div class="rank-main">
                    <div class="rank-row ${on ? '' : 'off'}"
                         title=${isMissing ? '磁盘文件缺失，不可加入随机池' : on ? '点击移出随机池' : '点击加入随机池'}
                         onClick=${() => !isMissing && onToggle(s.name, !on)}>
                      <div class="rank-title-line">
                        <span class="rank-idx">${i + 1}</span>
                        <span class="rank-name" title=${s.name}>${s.name}</span>
                        ${isMissing && html`<span class="rank-missing-tag">缺失</span>`}
                      </div>
                      <div class="rank-meta-line">
                        <em class=${'range-chip ' + (custom ? 'custom' : '')}
                            title="这个 LoRA 单独使用的权重区间">${lo}~${hi}</em>
                        <span class="rank-score">
                          <span class="score-bar" style=${{ width: barW + 'px' }}></span>
                          ${s.n > 0 ? `${fmt(s.weightedAvg)} 分 · ${s.n} 次` : '0 次'}
                        </span>
                        ${s.n > 0 && s.n < 3 && html`<span class="rank-low-sample" title="评分次数较少">样本少</span>`}
                      </div>
                    </div>
                    <div class="rank-actions">
                      <button type="button" class="prev-btn ${meta?.pinned ? 'has pinned' : ''}"
                              disabled=${isMissing && !meta?.pinned}
                              aria-label=${meta?.pinned ? `取消固定 ${s.name}` : `固定 ${s.name}`}
                              aria-pressed=${String(!!meta?.pinned)}
                              title=${meta?.pinned ? '已固定，点一下取消' : '固定：必进结果，不进随机池'}
                              onClick=${(e) => {
                                e.stopPropagation();
                                hideTip();
                                onPin(s.name, !meta?.pinned);
                              }}>📌</button>
                      <button type="button" class="prev-btn ${meta?.bias ? 'has' : ''}"
                              aria-label=${`设置 ${s.name} 手动偏好倍率`}
                              aria-pressed=${String(biasName === s.name)}
                              title="手动偏好倍率（手动加权模式下生效）"
                              onClick=${(e) => {
                                e.stopPropagation();
                                hideTip();
                                if (biasName === s.name) return setBiasName(null);
                                setBiasName(s.name);
                                setBiasVal(String(meta?.bias ?? ''));
                              }}>⚖</button>
                      <button type="button" class="prev-btn ${custom ? 'has' : ''}"
                              aria-label=${`设置 ${s.name} 单独权重区间`}
                              aria-pressed=${String(editing)}
                              title="单独设置权重区间"
                              onClick=${(e) => {
                                e.stopPropagation();
                                hideTip();
                                if (editing) return setEditName(null);
                                setEditName(s.name);
                                setRMin(String(meta?.weightMin ?? ''));
                                setRMax(String(meta?.weightMax ?? ''));
                              }}>⇅</button>
                      <button type="button" class="prev-btn ${prev ? 'has' : ''}" disabled=${busy || isMissing}
                              aria-label=${prev ? `重新生成 ${s.name} 预览图` : `生成 ${s.name} 预览图`}
                              title=${prev ? '重新生成预览图' : '生成预览图'}
                              onClick=${(e) => {
                                e.stopPropagation();
                                onPreview(s.name);
                              }}>
                        ${busy ? html`<span class="spinner"></span>` : prev ? '⟳' : '▣'}
                      </button>
                    </div>
                  </div>
                </div>
                ${biasName === s.name && html`
                  <div class="range-editor" onClick=${(e) => e.stopPropagation()}>
                    <span class="range-label">偏好倍率 (0.1~10)</span>
                    <input type="number" min="0.1" max="10" step="0.1" value=${biasVal}
                           placeholder="1"
                           onInput=${(e) => setBiasVal(e.target.value)} />
                    <button type="button" class="btn ghost small"
                            onClick=${() => {
                              onBias(s.name, biasVal === '' ? null : biasVal);
                              setBiasName(null);
                            }}>保存</button>
                    <button type="button" class="btn ghost small"
                            onClick=${() => {
                              onBias(s.name, null);
                              setBiasName(null);
                            }}>复位</button>
                  </div>
                `}
                ${editing && html`
                  <div class="range-editor" onClick=${(e) => e.stopPropagation()}>
                    <span class="range-label">下限</span>
                    <input type="number" min="0" max="2" step="0.05" value=${rMin}
                           placeholder=${String(draft?.weightMin ?? '')}
                           onInput=${(e) => setRMin(e.target.value)} />
                    <span class="range-label">上限</span>
                    <input type="number" min="0" max="2" step="0.05" value=${rMax}
                           placeholder=${String(draft?.weightMax ?? '')}
                           onInput=${(e) => setRMax(e.target.value)} />
                    <button type="button" class="btn ghost small"
                            onClick=${() => {
                              onRange(s.name, rMin === '' ? null : rMin, rMax === '' ? null : rMax);
                              setEditName(null);
                            }}>保存</button>
                    <button type="button" class="btn ghost small"
                            onClick=${() => {
                              onRange(s.name, null, null);
                              setEditName(null);
                            }}>跟随全局</button>
                  </div>
                `}
              </div>
            `;
          })}
        </div>

        <p class="ranking-tip">
          点击行切换随机池 · 点击缩略图放大 · ⟳ 重生成预览 · 缺失 ${missingAllNames.length}
        </p>
        <div class="mini-row" style="margin-top:6px">
          <button type="button" class="btn ghost small" onClick=${onRangeReset}>全部跟随全局权重</button>
        </div>
      `}

      ${viewTab === 'combo' && html`
        <div class="combo-block">
          <div class="mini-row">
            <label class="combo-label">件数</label>
            <select value=${comboSize} onChange=${(e) => setComboSize(Number(e.target.value))}>
              <option value="2">2 件</option>
              <option value="3">3 件</option>
              <option value="4">4 件</option>
            </select>
            <label class="combo-label">样本≥</label>
            <input type="number" min="1" max="50" step="1" value=${comboMinN}
                   onInput=${(e) => setComboMinN(Math.max(1, Number(e.target.value) || 1))} />
          </div>

          ${comboData?.error
            ? html`<p class="combo-empty">读组合失败：${comboData.error}</p>`
            : !comboData
            ? html`<p class="combo-empty">加载中…</p>`
            : !comboData.combos?.length
            ? html`<p class="combo-empty">还没有满足条件的组合，多抽几张再打分</p>`
            : html`<div class="combo-list combo-list-full">
                ${comboData.combos.map((c, idx) => {
                  const opened = openCombo === c.key;
                  const rangeOf = (n) => {
                    const meta = loraMap.get(n);
                    const lo = meta?.weightMin ?? draft?.weightMin ?? 0.3;
                    const hi = meta?.weightMax ?? draft?.weightMax ?? 1;
                    return `${fmt(lo)}~${fmt(hi)}`;
                  };
                  return html`
                    <div class="combo-item" key=${c.key}>
                      <div class="combo-row ${opened ? 'open' : ''}" onClick=${() => setOpenCombo(opened ? null : c.key)}>
                        <span class="combo-idx">${idx + 1}</span>
                        <span class="combo-names">
                          ${c.names.map((n) => html`<em class="combo-chip">${n}</em>`)}
                        </span>
                        <span class="combo-score">${fmt(c.shrunk)}</span>
                        <span class="combo-n">${c.n} 次${c.best >= 5 ? ' ★' : ''}</span>
                        <span class="combo-toggle">${opened ? '▾' : '▸'}</span>
                      </div>

                      ${opened && html`
                        <div class="combo-edit" onClick=${(e) => e.stopPropagation()}>
                          <div class="combo-wrows">
                            ${c.names.map((n) => html`
                              <div class="combo-wrow">
                                <span class="combo-wname" title=${n}>${n}</span>
                                <span class="combo-wrange" title="固定后按这个区间抽权重">${rangeOf(n)}</span>
                              </div>
                            `)}
                          </div>

                          <p class="combo-hint">
                            ${draft?.pinnedOnly
                              ? '当前：只跑这组，不加随机'
                              : `当前：固定这组后再随机抽 ${draft?.countMin ?? 2}~${draft?.countMax ?? 4} 个`}
                          </p>

                          <div class="combo-actions">
                            <button type="button" class="btn ghost small"
                                    onClick=${() => onPinCombo(c.names, true, !draft?.pinnedOnly, false)}>
                              一键固定本组
                            </button>
                            <button type="button" class="btn ghost small"
                                    title="仅固定本组并立即生成 1 张"
                                    onClick=${() => onPinCombo(c.names, true, false, true)}>
                              只跑这组
                            </button>
                            <button type="button" class="btn ghost small"
                                    title="在图库里筛出同时包含这几个 LoRA 的图"
                                    onClick=${() => onSearchCombo(c.names)}>
                              搜这组图
                            </button>
                          </div>
                        </div>
                      `}
                    </div>`;
                })}
              </div>`}

          <p class="combo-tip">
            均分已按全局 ${fmt(comboData?.globalAvg ?? 0)} 收缩 · 样本多的更靠前 · ★ = 出过满分 · 评分后自动刷新
          </p>
        </div>
      `}
    </aside>
  `;
}

/* ------------------------------------------------------------------ */
/* 存为画风预设弹窗（04：防静默截断权重 + 冲突显式确认 + 封面分开反馈）   */
/* ------------------------------------------------------------------ */

function SavePresetModal({ draft, onClose, onToast }) {
  const rec = draft?.record;
  const [loras, setLoras] = useState(() => (Array.isArray(draft?.loras) ? draft.loras.map((l) => ({ ...l })) : []));
  const [name, setName] = useState(rec ? `轮盘画风-${rec.id}` : '');
  const [desc, setDesc] = useState(rec ? `来自 LoRA 轮盘 #${rec.id}` : '');
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(null);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  const overRange = useMemo(() => loras.filter((l) => {
    const w = parseStrictNum(l.weight);
    return !Number.isFinite(w) || w < 0 || w > 2;
  }), [loras]);

  const clampOverRange = () => {
    setLoras((prev) => prev.map((l) => {
      const w = parseStrictNum(l.weight);
      const safeW = Number.isFinite(w) ? Math.max(0, Math.min(2, Math.round(w * 100) / 100)) : 1;
      return { ...l, weight: safeW };
    }));
  };

  const doSubmit = async (overwrite = false) => {
    const nm = name.trim();
    if (!nm) return onToast('请输入画风预设名称', 'err');
    if (overRange.length) return onToast('请先将超范围的 LoRA 权重调整到 0~2 之内再保存', 'err');
    if (saving) return;
    setSaving(true);
    try {
      const payload = { name: nm, desc: desc.trim(), recordId: rec?.id, loras };
      if (overwrite && conflict?.existing) {
        payload.overwrite = true;
        payload.targetId = conflict.existing.id;
        payload.expectedUpdated = conflict.existing.updated || '';
      }
      const res = await api('/api/save-preset', { method: 'POST', body: payload });
      if (!res.ok) throw Error(res.error || '未收到保存确认');
      const coverNote = rec?.image
        ? (res.coverCopied ? ' · 封面已保存' : ` · 封面未复制（${res.coverError || '原因未知'}）`)
        : '';
      onToast(
        `已${res.replaced ? '覆盖更新' : '新建'}画风预设「${res.name}」（${res.count} 条 LoRA${coverNote}）`,
        res.coverError ? '' : 'ok'
      );
      onClose();
    } catch (err) {
      if (err.status === 409 && err.data?.existing) {
        setConflict(err.data);
      } else {
        onToast('保存预设失败：' + err.message, 'err');
      }
    } finally {
      setSaving(false);
    }
  };

  return html`
    <div class="modal-backdrop preset-modal-backdrop" onClick=${onClose}>
      <form class="inst-modal preset-save-modal" onClick=${(e) => e.stopPropagation()}
            onSubmit=${(e) => { e.preventDefault(); doSubmit(false); }}>
        <div class="inst-modal-head">
          <h3>保存为画风预设</h3>
          <button type="button" class="close-btn" onClick=${onClose} title="关闭">×</button>
        </div>
        <div class="preset-save-body">
          ${rec?.image && html`
            <div class="preset-save-preview">
              <img src=${rec.image} alt=${'#' + rec.id} />
              <div class="preset-save-meta">
                <b>记录 #${rec.id}</b>
                <span>共 ${loras.length} 条 LoRA（主菜单预设权重支持 0~2）</span>
              </div>
            </div>
          `}

          ${overRange.length > 0 && html`
            <div class="preset-warn-box err">
              <div>
                以下 ${overRange.length} 条权重超出主菜单预设支持范围（0~2），禁止静默截断：
                ${overRange.map((l) => `${l.name} (${l.weight} → 建议 ${Math.max(0, Math.min(2, Number(l.weight) || 0))})`).join('、')}
              </div>
              <div class="preset-warn-actions">
                <button type="button" class="btn ghost small" onClick=${clampOverRange}>调整越界项到 0~2</button>
              </div>
            </div>
          `}

          ${conflict && html`
            <div class="preset-warn-box">
              <div>
                ${conflict.error || `已存在同名预设「${conflict.existing?.name}」`}
                （已有 ${conflict.existing?.count ?? '?'} 条 LoRA${conflict.existing?.hasManualPrompt ? ' · 含手写触发词，覆盖时会自动保留' : ''}）。
              </div>
              <div class="preset-warn-actions">
                <button type="button" class="btn small danger-btn" disabled=${saving}
                        onClick=${() => doSubmit(true)}>
                  明确覆盖「${conflict.existing?.name}」
                </button>
                <button type="button" class="btn ghost small" onClick=${() => setConflict(null)}>
                  修改名称另存
                </button>
              </div>
            </div>
          `}

          <label class="preset-field">
            <span>预设名称（自定义）</span>
            <input type="text" value=${name} autofocus
                   placeholder="例如：晚霞薄涂、冷白写实..."
                   onInput=${(e) => { setName(e.target.value); setConflict(null); }} />
          </label>
          <label class="preset-field">
            <span>备注（可选）</span>
            <input type="text" value=${desc}
                   placeholder="可填写适用底模或画风说明"
                   onInput=${(e) => setDesc(e.target.value)} />
          </label>
          <div class="preset-chain-preview">
            ${loras.map((l, idx) => {
              const w = parseStrictNum(l.weight);
              const over = !Number.isFinite(w) || w < 0 || w > 2;
              return html`
                <span class=${'preset-chain-chip' + (over ? ' over' : '')} key=${`${l.name}-${idx}`}>
                  ${l.name}
                  <input type="number" min="0" max="2" step="0.05" style="width:52px;padding:1px 4px;margin-left:4px;font-size:11px"
                         value=${l.weight}
                         onInput=${(e) => setLoras((prev) => prev.map((it, i) => (i === idx ? { ...it, weight: e.target.value } : it)))} />
                </span>
              `;
            })}
          </div>
          <div class="preset-save-foot">
            <span class="preset-hint">默认按新建保存；同名需手动确认覆盖</span>
            <div class="preset-foot-btns">
              <button type="button" class="btn ghost small" onClick=${onClose}>取消</button>
              <button type="submit" class="btn small" disabled=${saving || !name.trim() || !loras.length || overRange.length > 0}>
                ${saving ? '保存中…' : '新建预设'}
              </button>
            </div>
          </div>
        </div>
      </form>
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* 实例设置弹窗（05 .empty-state + 顶层 Esc）                           */
/* ------------------------------------------------------------------ */

function InstancesModal({ onClose, onSaved, onToast }) {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState('');
  const testVersion = useRef(0);
  const [results, setResults] = useState({});

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        onClose?.();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  useEffect(() => {
    api('/api/instances/edit')
      .then((r) => setRows(r.instances || []))
      .catch((e) => onToast?.(e.message, 'err'))
      .finally(() => setLoading(false));
  }, []);

  const setField = (i, key) => (e) => {
    const v = e.target.value;
    if (key === 'url') {
      testVersion.current++;
      setTesting('');
      setResults((r) => ({ ...r, [i]: null }));
    }
    setRows((list) => list.map((it, idx) => (idx === i ? { ...it, [key]: v } : it)));
  };

  const addRow = () => setRows((list) => [...list, { id: '', name: '', url: '' }]);

  const delRow = (i) => {
    testVersion.current++;
    setTesting('');
    setRows((list) => list.filter((_, idx) => idx !== i));
    setResults({});
  };

  const testRow = async (i) => {
    const row = rows[i];
    if (!row) return;
    const key = String(i);
    const version = ++testVersion.current;
    setTesting(key);
    setResults((r) => ({ ...r, [key]: null }));
    try {
      const res = await api('/api/instances/test', { method: 'POST', body: { url: row.url } });
      if (version === testVersion.current) setResults((r) => ({ ...r, [key]: res }));
    } catch (e) {
      if (version === testVersion.current) setResults((r) => ({ ...r, [key]: { ok: false, error: e.message } }));
    } finally {
      if (version === testVersion.current) setTesting('');
    }
  };

  const save = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const res = await api('/api/instances/replace', { method: 'POST', body: { list: rows } });
      onToast?.('实例已保存', 'ok');
      onSaved?.(res);
      onClose?.();
    } catch (e) {
      onToast?.(e.message, 'err');
    } finally {
      setSaving(false);
    }
  };

  return html`
    <div class="modal-backdrop" onClick=${(e) => e.target === e.currentTarget && onClose?.()}>
      <div class="inst-modal">
        <div class="modal-head">
          <div>
            <h3>实例设置</h3>
            <div class="modal-time">每行填名称和地址；地址只在编辑框里显示，列表和记录里不会带出去。</div>
          </div>
          <button type="button" class="close-btn" onClick=${() => onClose?.()}>×</button>
        </div>

        ${loading
          ? html`<div class="empty-state">读取中…</div>`
          : html`<div class="inst-rows">
              ${rows.map((row, i) => {
                const key = String(i);
                const r = results[key];
                return html`<div class="inst-edit-row" key=${i}>
                  <input class="inst-name-input" type="text" placeholder="名称，例如 云端"
                         value=${row.name} onInput=${setField(i, 'name')} />
                  <input class="inst-url-input" type="text" spellcheck="false" placeholder="http://127.0.0.1:8188"
                         value=${row.url} onInput=${setField(i, 'url')} />
                  <button type="button" class="btn ghost small" onClick=${() => testRow(i)} disabled=${!!testing}>
                    ${testing === key ? '测试中…' : '测'}
                  </button>
                  <button type="button" class="btn ghost small danger" onClick=${() => delRow(i)}
                          disabled=${rows.length <= 1} title=${rows.length <= 1 ? '至少留一条' : '删掉这条'}>删</button>
                  <div class="inst-row-result ${r ? (r.ok ? 'ok' : 'bad') : ''}">
                    ${!r ? '' : r.ok
                      ? `${r.ms}ms · ComfyUI ${r.version || '?'}` + (r.models?.length ? ` · 底模 ${r.models.length} 个` : '')
                      : r.error}
                  </div>
                </div>`;
              })}
            </div>`}

        <div class="inst-modal-foot">
          <button type="button" class="btn ghost small" onClick=${addRow}>+ 加一条</button>
          <div class="spacer"></div>
          <button type="button" class="btn ghost small" onClick=${() => onClose?.()}>取消</button>
          <button type="button" class="btn small" onClick=${save} disabled=${saving || loading}>
            ${saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* 详情弹窗（05 / 06 / 07 / 08 / 09 / 14）                             */
/* ------------------------------------------------------------------ */

function RecordModal({
  record,
  index,
  total,
  onPrev,
  onNext,
  hasPrev,
  hasNext,
  loras,
  previews,
  workflowCaps,
  hasHigherModal,
  onClose,
  onScore,
  onLorasChange,
  onDelete,
  onFavorite,
  onShowTip,
  onHideTip,
  onOpenNew,
  onReroll,
  onSavePreset,
  onToast,
  onRefresh,
  askConfirm,
  isEmbedDesktop,
}) {
  // 08：默认编辑副本，绝不悄悄改写历史统计依据
  const [items, setItems] = useState(() => (record.loras || []).map((l) => ({ name: l.name, weight: String(l.weight) })));
  const [addName, setAddName] = useState('');
  const [addOpen, setAddOpen] = useState(false);
  const [rerollMode, setRerollMode] = useState('record');
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);
  const [rerolling, setRerolling] = useState('');
  const [promptText, setPromptText] = useState(record.prompt || '');
  const [promptLoading, setPromptLoading] = useState(!record.prompt);

  useEffect(() => {
    setItems((record.loras || []).map((l) => ({ name: l.name, weight: String(l.weight) })));
  }, [record.id, record.loras]);

  const isEditedCopy = useMemo(() => {
    const orig = record.loras || [];
    if (items.length !== orig.length) return true;
    return items.some((it, i) => it.name !== orig[i].name || Number(it.weight) !== Number(orig[i].weight));
  }, [items, record.loras]);

  useEffect(() => {
    let alive = true;
    const cached = record.prompt || '';
    setPromptText(cached);
    setPromptLoading(!cached);
    if (cached) return () => { alive = false; };
    api(`/api/records/${record.id}/prompt`)
      .then((r) => { if (alive) setPromptText(r.prompt || ''); })
      .catch(() => { if (alive) setPromptText(''); })
      .finally(() => { if (alive) setPromptLoading(false); });
    return () => { alive = false; };
  }, [record.id]);

  // 14：只响应最上层弹窗 Esc，且输入框与下拉框内方向键绝不触发翻图
  useEffect(() => {
    const onKey = (e) => {
      if (hasHigherModal) return;
      const t = e.target;
      const inControl = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);
      if (e.key === 'Escape') { e.preventDefault(); onClose(); return; }
      if (inControl) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); if (hasPrev) onPrev(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); if (hasNext) onNext(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [hasHigherModal, hasPrev, hasNext, onPrev, onNext, onClose]);

  const parseEditedItems = () => {
    const out = [];
    for (const it of items) {
      const w = parseStrictNum(it.weight);
      if (!Number.isFinite(w) || w < 0 || w > 3) {
        onToast(`LoRA「${it.name}」的权重应为 0~3 的数值`, 'err');
        return null;
      }
      out.push({ name: it.name, weight: Math.round(w * 100) / 100 });
    }
    return out;
  };

  const doReroll = async (mode, useCopyLoras = false) => {
    if (rerolling) return;
    let lorasOverride = null;
    if (useCopyLoras) {
      lorasOverride = parseEditedItems();
      if (!lorasOverride || !lorasOverride.length) {
        if (lorasOverride) onToast('修改后的 LoRA 组合为空，无法生成', 'err');
        return;
      }
    }
    setRerolling(mode + (useCopyLoras ? ':copy' : ''));
    try {
      const rec = await onReroll(record.id, mode, lorasOverride);
      await onRefresh();
      onOpenNew(rec.id);
    } catch (e) {
      onToast(e.message, 'err');
    } finally {
      setRerolling('');
    }
  };

  const commitHistoryOverwrite = async () => {
    const parsed = parseEditedItems();
    if (!parsed) return;
    const ans = await askConfirm({
      title: '纠正历史记录的 LoRA 组合',
      message: `此操作会覆写记录 #${record.id} 的 LoRA 列表，并重新影响排行榜统计（首次修改会自动保留原始快照）。确定继续吗？`,
      okText: '确认覆写历史',
      danger: true,
    });
    if (ans !== 'ok') return;
    setSaving(true);
    try {
      await onLorasChange(record.id, parsed);
    } catch {
      setItems((record.loras || []).map((l) => ({ name: l.name, weight: String(l.weight) })));
    } finally {
      setSaving(false);
    }
  };

  const copyPrompt = async () => {
    if (!promptText) return;
    const ok = await copyText(promptText);
    onToast(ok ? '已复制提示词' : '自动复制被拦截，请手动选中复制', ok ? 'ok' : 'err');
  };

  const copyLoras = async () => {
    const parsed = parseEditedItems();
    if (!parsed) return;
    const ok = await copyText(formatLoraWLr(parsed));
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } else {
      onToast('自动复制被拦截，请手动复制', 'err');
    }
  };

  const available = loras.filter((l) => !items.some((x) => x.name === l.name));
  const scored = typeof record.score === 'number';
  const showIndex = index >= 0 ? `${index + 1} / ${total}` : `— / ${total}`;

  if (isEmbedDesktop) {
    const modelShort = (record.model || '—').split(/[\\/]/).pop().replace(/\.[^.]+$/, '');
    const metaSummary = [
      modelShort,
      record.width && record.height ? `${record.width} × ${record.height}` : '',
      record.steps != null ? `${record.steps} 步` : '',
      record.cfg != null ? `CFG ${record.cfg}` : '',
      record.elapsedMs ? `${Math.round(record.elapsedMs / 1000)}s` : '',
    ].filter(Boolean).join('　·　');

    return html`
      <div class="modal-backdrop" onClick=${onClose}>
        <div class="roul-detail-modal" role="dialog" aria-modal="true" aria-label=${`记录详情 #${record.id}`}
             onClick=${(e) => e.stopPropagation()}>
          <div class="roul-title roul-row">
            <h2>记录详情　<small style="font-size:13px;font-weight:500">${showIndex}</small></h2>
            <small class="roul-muted" style="margin-left:6px">#${record.id} · ${fmtTime(record.createdAt)}${record.instance ? ` · ${record.instance}` : ''}</small>
            <span class="roul-grow"></span>
            <button type="button" class="roul-icon-btn" aria-label="关闭" title="关闭 (Esc)" onClick=${onClose}>
              <${Ico} name="x" />
            </button>
          </div>

          <div class="roul-viewer">
            <div class="roul-viewer-art">
              <img src=${record.image} alt=${'#' + record.id} />
            </div>

            <div class="roul-viewer-body roul-scroll">
              <div class="roul-row">
                ${hasPrev && html`<button type="button" class="roul-btn" title="上一张 (←)" onClick=${onPrev}>← 上一张</button>`}
                ${hasNext && html`<button type="button" class="roul-btn" title="下一张 (→)" onClick=${onNext}>下一张 →</button>`}
                <span class="roul-grow"></span>
                <button type="button" class=${'roul-btn' + (record.favorite ? ' roul-fav-on' : '')}
                        aria-label=${record.favorite ? '取消收藏' : '收藏'}
                        onClick=${() => onFavorite(record.id, !record.favorite)}>
                  <${Ico} name="star" /> ${record.favorite ? '已收藏' : '收藏'}
                </button>
              </div>

              <div class="roul-dsec">
                <div class="roul-row"><b>画面评分</b><span class="roul-grow"></span><small>${scored ? `${record.score} 分` : '未打分'}</small></div>
                <div class="roul-row roul-rates">
                  ${SCORE_STEPS.map((s) => html`
                    <button type="button" key=${s} class=${'roul-btn' + (record.score === s ? ' active' : '')}
                            onClick=${() => onScore(record.id, s)}>${s}</button>
                  `)}
                  <button type="button" class="roul-btn" onClick=${() => onScore(record.id, null)}>清除</button>
                </div>
              </div>

              <div class="roul-dsec">
                <div class="roul-row">
                  <b>LoRA 与权重${isEditedCopy ? html` <small style="color:var(--accent)">（已编辑副本）</small>` : ''}</b>
                  ${saving && html`<small>保存中…</small>`}
                </div>
                <div class="roul-dlora-list">
                  ${items.map((l) => html`
                    <div class="roul-row roul-dlora-row" key=${l.name}
                         onMouseEnter=${(e) => onShowTip(l.name, e)}
                         onMouseLeave=${onHideTip}>
                      <span class="roul-grow roul-ellipsis" title=${l.name}>
                        ${previews?.[l.name] ? html`<i class="has-prev" title="有预览图">●</i> ` : null}
                        ${l.name}
                      </span>
                      <input type="number" min="0" max="3" step="0.05" value=${l.weight}
                             aria-label=${`${l.name} 权重`}
                             onInput=${(e) => setItems((prev) => prev.map((x) => (x.name === l.name ? { ...x, weight: e.target.value } : x)))} />
                      <button type="button" class="roul-icon-btn" aria-label=${`从副本移除 ${l.name}`} title="从副本移除"
                              onClick=${() => setItems((prev) => prev.filter((x) => x.name !== l.name))}>
                        <${Ico} name="x" />
                      </button>
                    </div>
                  `)}
                </div>

                ${addOpen && html`
                  <div class="roul-row" style="margin-top:6px">
                    <select class="roul-grow" value=${addName} onChange=${(e) => setAddName(e.target.value)}>
                      <option value="">选择要添加到副本的 LoRA…</option>
                      ${available.map((l) => html`<option value=${l.name}>${l.name}</option>`)}
                    </select>
                    <button type="button" class="roul-btn roul-soft" disabled=${!addName}
                            onClick=${() => {
                              if (!addName || items.some((l) => l.name === addName)) return;
                              setItems((prev) => [...prev, { name: addName, weight: '0.6' }]);
                              setAddName('');
                              setAddOpen(false);
                            }}>加入</button>
                  </div>
                `}

                <div class="roul-row" style="margin-top:8px;flex-wrap:wrap">
                  <button type="button" class="roul-btn" onClick=${() => setAddOpen((v) => !v)}>添加 LoRA</button>
                  <button type="button" class="roul-btn" onClick=${copyLoras} title="复制为 WeiLin 格式 <wlr:名称:权重:1:1>">
                    ${copied ? '✓ 已复制' : '复制串'}
                  </button>
                  <button type="button" class="roul-btn roul-soft"
                          onClick=${() => {
                            const parsed = parseEditedItems();
                            if (parsed && onSavePreset) onSavePreset({ record, loras: parsed });
                          }}>存为预设</button>
                </div>

                <details class="roul-param-fold">
                  <summary title=${record.model || ''}>${metaSummary || '查看详细参数与提示词'}</summary>
                  <div class="roul-param-body">
                    <div class="meta-grid">
                      <span>seed</span><b>${record.seed ?? '—'}</b>
                      <span>steps</span><b>${record.steps ?? '—'}</b>
                      <span>cfg</span><b>${record.cfg ?? '—'}</b>
                      <span>尺寸</span><b>${record.width ? record.width + '×' + record.height : '—'}</b>
                      <span>耗时</span><b>${record.elapsedMs ? Math.round(record.elapsedMs / 1000) + 's' : '—'}</b>
                      <span>底模</span><b class="roul-ellipsis" title=${record.model || ''}>${record.model || '—'}</b>
                      <span>负向生效</span><b>${record.negativeApplied === false ? '零负向（仅保存）' : (record.negativeApplied === true ? '已注入' : '未标记')}</b>
                    </div>
                    ${record.note && html`<div class="modal-note" style="margin-top:8px">${record.note}</div>`}
                    <div class="roul-row" style="margin-top:10px">
                      <small>正面提示词</small>
                      <span class="roul-grow"></span>
                      ${!promptLoading && promptText && html`<button type="button" class="roul-plain" onClick=${copyPrompt}>复制提示词</button>`}
                    </div>
                    ${promptLoading
                      ? html`<p class="roul-muted">读取中…</p>`
                      : promptText
                        ? html`<pre class="prompt-text">${promptText}</pre>`
                        : html`<p class="roul-muted">未找到该记录的提示词</p>`}
                    ${record.negative && html`
                      <div class="neg-cap-note">
                        记录负向：${record.negative}${record.negativeApplied === false ? '（该图生成时工作流为零负向，仅保存原文）' : ''}
                      </div>
                    `}
                  </div>
                </details>

                ${isEditedCopy && html`
                  <div class="roul-row" style="margin-top:10px;flex-wrap:wrap">
                    <button type="button" class="roul-primary roul-btn" disabled=${!!rerolling}
                            onClick=${() => doReroll(rerollMode, true)}>
                      ${rerolling ? '生成中…' : '用副本生成'}
                    </button>
                    <button type="button" class="roul-btn" disabled=${saving} onClick=${commitHistoryOverwrite}>覆写历史记录</button>
                    <button type="button" class="roul-plain roul-alt"
                            onClick=${() => setItems((record.loras || []).map((l) => ({ name: l.name, weight: String(l.weight) })))}>
                      放弃修改
                    </button>
                  </div>
                `}
              </div>

              <hr class="roul-hr" />

              <div class="roul-dsec">
                <div class="roul-row">
                  <b>换种子再生成</b>
                  ${rerolling && html`<small>生成中…</small>`}
                </div>
                <select aria-label="换种子提示词模式" value=${rerollMode} onChange=${(e) => setRerollMode(e.target.value)}>
                  <option value="record">使用原提示词</option>
                  <option value="current-pos">当前正向 + 原图负向</option>
                  <option value="current-both">当前正负向</option>
                </select>
                <button type="button" class="roul-btn" style="width:100%" disabled=${!!rerolling}
                        onClick=${() => doReroll(rerollMode, false)}>
                  ${rerolling ? '重新生成中…' : '重新生成'}
                </button>
              </div>

              <div class="roul-row" style="margin-top:auto;padding-top:8px">
                <button type="button" class="roul-plain roul-danger" onClick=${() => onDelete(record.id)}>
                  移除这条记录（保留原图）
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  return html`
    <div class="modal-backdrop" onClick=${onClose}>
      <div class="modal" role="dialog" aria-modal="true" onClick=${(e) => e.stopPropagation()}>
        <div class="modal-left">
          <button type="button" class="nav-btn nav-prev" disabled=${!hasPrev}
                  aria-label="上一张" title="上一张（←）" onClick=${() => hasPrev && onPrev()}>‹</button>
          <img src=${record.image} alt=${'#' + record.id} />
          <button type="button" class="nav-btn nav-next" disabled=${!hasNext}
                  aria-label="下一张" title="下一张（→）" onClick=${() => hasNext && onNext()}>›</button>
          ${total > 0 && html`<span class="nav-count">${showIndex}</span>`}
        </div>

        <div class="modal-right">
          <header class="modal-head">
            <div>
              <h3>记录 #${record.id}</h3>
              <span class="modal-time">${fmtTime(record.createdAt)}${record.instance ? ` · ${record.instance}` : ''}</span>
            </div>
            <div class="modal-head-actions">
              <button type="button" class="fav-btn ${record.favorite ? 'on' : ''}"
                      aria-label=${record.favorite ? '取消收藏' : '收藏这张'}
                      title=${record.favorite ? '取消收藏' : '收藏这张'}
                      onClick=${() => onFavorite(record.id, !record.favorite)}>
                ${record.favorite ? '★' : '☆'}
              </button>
              <button type="button" class="close-btn" aria-label="关闭" onClick=${onClose} title="关闭">×</button>
            </div>
          </header>

          <div class="modal-section">
            <label class="section-label">评分</label>
            <div class="score-row">
              ${SCORE_STEPS.map((s) => html`
                <button type="button" class="score-btn ${record.score === s ? 'active' : ''}"
                        onClick=${() => onScore(record.id, s)}>${s}</button>
              `)}
              <button type="button" class="score-btn clear" onClick=${() => onScore(record.id, null)}>清除</button>
              <span class="cur-score">${scored ? record.score + ' 分' : '未打分'}</span>
            </div>
          </div>

          <div class="modal-section">
            <label class="section-label">
              LoRA 与权重${isEditedCopy ? '（已编辑副本）' : ''}
              ${saving ? html`<span class="saving">保存中…</span>` : ''}
              <button type="button" class="copy-btn ${copied ? 'done' : ''}" onClick=${copyLoras}
                      title="复制为 WeiLin 格式 <wlr:名称:权重:1:1>">
                ${copied ? '✓ 已复制' : '复制 lora 串'}
              </button>
              <button type="button" class="copy-btn preset-save-btn"
                      onClick=${() => {
                        const parsed = parseEditedItems();
                        if (parsed && onSavePreset) onSavePreset({ record, loras: parsed });
                      }}
                      title="把当前列表保存到画风预设库">
                存为预设
              </button>
            </label>
            <div class="lora-edit-list">
              ${items.map((l) => html`
                <div class="lora-edit-row" key=${l.name}
                     onMouseEnter=${(e) => onShowTip(l.name, e)}
                     onMouseLeave=${onHideTip}>
                  <span class="lora-edit-name" title=${l.name}>
                    ${previews?.[l.name] ? html`<i class="has-prev" title="有预览图">●</i>` : null}
                    ${l.name}
                  </span>
                  <input type="number" min="0" max="3" step="0.1" value=${l.weight}
                         onInput=${(e) => setItems((prev) => prev.map((x) => (x.name === l.name ? { ...x, weight: e.target.value } : x)))} />
                  <button type="button" class="del-btn" aria-label=${`从副本移除 ${l.name}`}
                          onClick=${() => setItems((prev) => prev.filter((x) => x.name !== l.name))} title="从副本移除">×</button>
                </div>
              `)}
            </div>

            <div class="add-lora-row">
              <select value=${addName} onChange=${(e) => setAddName(e.target.value)}>
                <option value="">+ 添加 LoRA 到副本…</option>
                ${available.map((l) => html`<option value=${l.name}>${l.name}</option>`)}
              </select>
              <button type="button" class="btn ghost small" disabled=${!addName}
                      onClick=${() => {
                        if (!addName || items.some((l) => l.name === addName)) return;
                        setItems((prev) => [...prev, { name: addName, weight: '0.6' }]);
                        setAddName('');
                      }}>添加</button>
            </div>

            ${isEditedCopy && html`
              <div class="edit-copy-bar">
                <button type="button" class="btn small" disabled=${!!rerolling}
                        onClick=${() => doReroll('record', true)}>
                  用修改后的组合生成
                </button>
                <button type="button" class="btn ghost small" disabled=${saving}
                        onClick=${commitHistoryOverwrite}>
                  覆写历史记录
                </button>
                <button type="button" class="btn ghost small"
                        onClick=${() => setItems((record.loras || []).map((l) => ({ name: l.name, weight: String(l.weight) })))}>
                  放弃修改
                </button>
              </div>
            `}
          </div>

          <div class="modal-section">
            <label class="section-label">参数</label>
            <div class="meta-grid">
              <span>seed</span><b>${record.seed ?? '—'}</b>
              <span>steps</span><b>${record.steps ?? '—'}</b>
              <span>cfg</span><b>${record.cfg ?? '—'}</b>
              <span>尺寸</span><b>${record.width ? record.width + '×' + record.height : '—'}</b>
              <span>耗时</span><b>${record.elapsedMs ? Math.round(record.elapsedMs / 1000) + 's' : '—'}</b>
              <span>底模</span><b class="ellipsis" title=${record.model || ''}>${record.model || '—'}</b>
              <span>负向生效</span><b>${record.negativeApplied === false ? '零负向（未注入采样器）' : (record.negativeApplied === true ? '已注入' : '历史记录未标记')}</b>
            </div>
          </div>

          ${record.note && html`<div class="modal-note">${record.note}</div>`}

          <div class="modal-section prompt-sec">
            <label class="section-label">
              正面提示词
              ${promptLoading && html`<span class="saving">读取中…</span>`}
              ${!promptLoading && promptText && html`<button type="button" class="copy-btn" onClick=${copyPrompt}>复制提示词</button>`}
            </label>
            ${promptLoading
              ? html`<p class="prompt-empty">读取中…</p>`
              : promptText
                ? html`<pre class="prompt-text">${promptText}</pre>`
                : html`<p class="prompt-empty">这张图的提示词找不到了（记录里没存，ComfyUI 历史也可能清了）</p>`}
            ${record.negative && html`
              <div class="neg-cap-note">
                记录负向：${record.negative}${record.negativeApplied === false ? '（该图生成时工作流为零负向，仅保存原文）' : ''}
              </div>
            `}
          </div>

          <div class="modal-section reroll-sec">
            <label class="section-label">换个种子再跑一张
              ${rerolling && html`<span class="saving">生成中…</span>`}
            </label>
            <p class="reroll-hint">
              精确保留原图权重、步数、CFG（含 0）、尺寸和底模，只换随机种子
              ${workflowCaps && !workflowCaps.negativeSupported ? '（当前工作流零负向，负向仅记录）' : ''}
            </p>
            <div class="reroll-actions">
              <button type="button" class="btn ghost small" disabled=${!!rerolling}
                      title="用这张图生成时的正负向提示词"
                      onClick=${() => doReroll('record', false)}>以原提示词生成</button>
              <button type="button" class="btn ghost small" disabled=${!!rerolling}
                      title="使用左侧草稿的正向提示词 + 原图负向"
                      onClick=${() => doReroll('current-pos', false)}>用当前正向生成</button>
              <button type="button" class="btn ghost small" disabled=${!!rerolling}
                      title="使用左侧草稿的正向 + 负向提示词"
                      onClick=${() => doReroll('current-both', false)}>用当前正负向生成</button>
            </div>
          </div>

          <div class="modal-foot">
            <button type="button" class="btn ghost danger" onClick=${() => onDelete(record.id)}>移除这条记录（保留原图）</button>
          </div>
        </div>
      </div>
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* App（草稿提升 / 异步批次 / 断点恢复 / 智能翻页 / 补图控制）            */
/* ------------------------------------------------------------------ */

function parseHashId() {
  const m = location.hash.match(/^#r(\d+)$/);
  return m ? Number(m[1]) : null;
}

function App() {
  const [data, setData] = useState(null);
  const [savedSettings, setSavedSettings] = useState(null);
  const [draft, setDraft] = useState(() => settingsToDraft({}));
  const [batchStr, setBatchStr] = useState('1');
  const [fieldErrors, setFieldErrors] = useState({});
  const [drawnResult, setDrawnResult] = useState(null);
  const [statsVersion, setStatsVersion] = useState(0);

  const [toast, setToast] = useState(null);
  const [activeJob, setActiveJob] = useState(null);
  const [openId, setOpenId] = useState(parseHashId);
  const [filters, setFilters] = useState(window.frameMemory?.get('filters')||{
    sort: 'new',
    status: 'all',
    lora: '',
    loraSet: [],
    minWeight: '',
  });
  const [health, setHealth] = useState(null);
  const [probing, setProbing] = useState(false);
  const [modelsState, setModelsState] = useState(null);
  const [modelsBusy, setModelsBusy] = useState(false);
  const [instOpen, setInstOpen] = useState(false);
  const [presetDraft, setPresetDraft] = useState(null);
  const [zoomPreview, setZoomPreview] = useState(null);
  const [confirmDlg, setConfirmDlg] = useState(null);
  const confirmResolver = useRef(null);
  const [probeMap, setProbeMap] = useState({});
  const [tip, setTip] = useState(null);
  const [previewBusy, setPreviewBusy] = useState([]);
  const [previewBatch, setPreviewBatch] = useState({ running: false, total: 0, done: 0, succeeded: 0, skipped: 0, failed: [] });
  const previewStopRef = useRef(false);

  const [cols, setColsState] = useState(() => {
    try {
      const v = Number(localStorage.getItem('gallery.cols'));
      return v >= 2 && v <= 8 ? v : 4;
    } catch { return 4; }
  });
  const [fitMode, setFitModeState] = useState(() => {
    try { return localStorage.getItem('gallery.fit') === 'contain' ? 'contain' : 'cover'; }
    catch { return 'cover'; }
  });
  const setFitMode = useCallback((m) => {
    setFitModeState(m);
    try { localStorage.setItem('gallery.fit', m); } catch {}
  }, []);

  const [vw, setVw] = useState(() => (typeof window === 'undefined' ? 1600 : window.innerWidth));
  useEffect(() => {
    const onResize = () => setVw(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const isMobileUa = useMemo(() => (typeof navigator !== 'undefined' && /Android|iPhone|iPod|Mobile|SeraphMobile/i.test(navigator.userAgent || '')), []);
  const isEmbedHost = useMemo(() => (typeof window !== 'undefined' && Boolean(window.__ROULETTE_EMBED__ || document.documentElement.dataset.roulEmbed === 'astrbot')), []);
  const isEmbedDesktop = isEmbedHost && !isMobileUa && vw >= 1000;
  const isDrawerMode = isEmbedDesktop && vw < 1530;
  const [rankDrawerOpen, setRankDrawerOpen] = useState(false);
  const showRankBtnRef = useRef(null);

  useEffect(() => {
    document.documentElement.classList.toggle('roul-embed-desktop', isEmbedDesktop);
    return () => document.documentElement.classList.remove('roul-embed-desktop');
  }, [isEmbedDesktop]);

  useEffect(() => {
    if (!isDrawerMode) setRankDrawerOpen(false);
  }, [isDrawerMode]);

  const closeRankDrawer = useCallback(() => {
    setRankDrawerOpen(false);
    requestAnimationFrame(() => showRankBtnRef.current?.focus());
  }, []);

  const isNarrow = vw <= 1100;
  const effCols = useMemo(() => {
    if (vw <= 780) return Math.min(cols, 2);
    if (vw <= 1500) return Math.min(cols, 3);
    return cols;
  }, [cols, vw]);
  const setCols = useCallback((n) => {
    const v = Math.min(8, Math.max(2, Number(n) || 4));
    setColsState(v);
    try { localStorage.setItem('gallery.cols', String(v)); } catch {}
  }, []);

  const [rankCollapsed, setRankCollapsed] = useState(() => {
    try { return localStorage.getItem('rank.collapsed') === '1'; } catch { return false; }
  });
  const [settingsCollapsed, setSettingsCollapsed] = useState(()=>window.frameMemory?.get("settingsCollapsed")??false);
  const toggleRankCollapsed = useCallback(() => {
    setRankCollapsed((v) => {
      const nv = !v;
      try { localStorage.setItem('rank.collapsed', nv ? '1' : '0'); } catch {}
      return nv;
    });
  }, []);

  const toastTimer = useRef(null);
  const showToast = useCallback((msg, kind = '') => {
    setToast({ msg, kind });
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), kind === 'err' ? 6000 : 3000);
  }, []);

  const askConfirm = useCallback((cfg) => new Promise((resolve) => {
    if (confirmResolver.current) {
      const prev = confirmResolver.current;
      confirmResolver.current = null;
      prev('cancel');
    }
    confirmResolver.current = resolve;
    setConfirmDlg(cfg);
  }), []);
  const resolveConfirm = useCallback((val) => {
    const fn = confirmResolver.current;
    confirmResolver.current = null;
    setConfirmDlg(null);
    if (fn) fn(val);
  }, []);

  // 06：计算未保存草稿字段，刷新时绝不冲掉用户未保存的草稿
  const dirtyKeys = useMemo(() => {
    if (!savedSettings) return [];
    const base = settingsToDraft(savedSettings);
    return SETTINGS_KEYS.filter((k) => draft[k] !== base[k]);
  }, [draft, savedSettings]);

  const draftRef = useRef(draft);
  const savedRef = useRef(savedSettings);
  const batchStrRef = useRef(batchStr);
  const deletedIdsRef = useRef(new Set());
  const deskInit=useRef(false);
  useEffect(()=>{
    if(!window.frameMemory||!savedSettings||!data)return;
    const patch=Object.fromEntries(dirtyKeys.map(k=>[k,draft[k]]));
    window.frameMemory.update('draft',{instance:data.activeInstance||'',patch,batch:batchStr});
    window.frameMemory.update('filters',filters);
    window.frameMemory.update('settingsCollapsed',settingsCollapsed);
  },[dirtyKeys,draft,batchStr,filters,settingsCollapsed,savedSettings,data]);
  const recordMutInflightRef = useRef(new Set());
  const startingBatchRef = useRef(false);
  useEffect(() => { draftRef.current = draft; }, [draft]);
  useEffect(() => { savedRef.current = savedSettings; }, [savedSettings]);
  useEffect(() => { batchStrRef.current = batchStr; }, [batchStr]);

  const markDeletedIds = useCallback((ids) => {
    const set = deletedIdsRef.current;
    for (const id of ids) set.add(id);
    if (set.size > 500) {
      for (const old of set) {
        set.delete(old);
        if (set.size <= 300) break;
      }
    }
  }, []);

  const updateBatchStr = useCallback((v) => {
    const s = String(v ?? '');
    batchStrRef.current = s;
    setBatchStr(s);
    setFieldErrors((p) => { if (!p.batch) return p; const c = { ...p }; delete c.batch; return c; });
  }, []);

  const syncSettingsPreservingDraft = useCallback((nextSaved, forceAll = false) => {
    const prevBase = savedRef.current ? settingsToDraft(savedRef.current) : null;
    const nextBase = settingsToDraft(nextSaved);
    savedRef.current = nextSaved;
    setSavedSettings(nextSaved);
    if (forceAll || !prevBase) {
      draftRef.current = nextBase;
      setDraft(nextBase);
      if (nextSaved?.batch != null) {
        batchStrRef.current = String(nextSaved.batch);
        setBatchStr(String(nextSaved.batch));
      }
      return;
    }
    setDraft((cur) => {
      const merged = { ...cur };
      for (const k of SETTINGS_KEYS) {
        if (cur[k] === prevBase[k]) merged[k] = nextBase[k];
      }
      draftRef.current = merged;
      return merged;
    });
  }, []);

  const onDraftChange = useCallback((key, value) => {
    draftRef.current = { ...draftRef.current, [key]: value };
    setDraft((prev) => ({ ...prev, [key]: value }));
    setFieldErrors((prev) => {
      if (!prev[key]) return prev;
      const copy = { ...prev };
      delete copy[key];
      return copy;
    });
  }, []);

  const onResetDraft = useCallback(() => {
    if (!savedSettings) return;
    setDraft(settingsToDraft(savedSettings));
    setFieldErrors({});
    showToast('已还原为已保存设置', 'ok');
  }, [savedSettings, showToast]);

  const refresh = useCallback(async (forceDraft = false) => {
    const d = await api('/api/state');
    setData(d);
    syncSettingsPreservingDraft(d.settings, forceDraft);
    if(!deskInit.current&&window.frameMemory){deskInit.current=true;const cached=window.frameMemory.get('draft');if(cached&&cached.instance===(d.activeInstance||'')){setDraft(old=>({...old,...cached.patch}));setBatchStr(cached.batch)}}
    if (d.activeJob && (d.activeJob.status === 'running' || d.activeJob.status === 'stopping')) {
      setActiveJob(d.activeJob);
    }
    return d;
  }, [syncSettingsPreservingDraft]);

  const reloadModels = useCallback(async () => {
    if (modelsBusy) return;
    setModelsBusy(true);
    try {
      const res = await api('/api/models');
      setModelsState(res);
      if (res.error) showToast(res.error, 'err');
    } catch (e) {
      showToast('读底模失败：' + e.message, 'err');
    } finally {
      setModelsBusy(false);
    }
  }, [modelsBusy, showToast]);

  useEffect(() => {
    refresh(true)
      .then(() => reloadModels())
      .catch((e) => showToast('加载失败: ' + e.message, 'err'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 健康检查轮询
  useEffect(() => {
    let busyH = false, stopped = false;
    const stop = () => { stopped = true; clearInterval(t); };
    const expired = (ev) => {
      if (ev.source === window.parent && ev.data?.type === 'seraph-auth-expired') stop();
    };
    const check = async () => {
      if (busyH || stopped) return;
      busyH = true;
      try {
        const h = await api('/api/health');
        if (!stopped) setHealth(h);
      } catch {
        if (!stopped) setHealth({ ok: false });
      } finally { busyH = false; }
    };
    const t = setInterval(check, 30000);
    window.addEventListener('message', expired);
    check();
    return () => { stop(); window.removeEventListener('message', expired); };
  }, []);

  // 12：异步批次任务轮询与断点恢复（绝不触发 120s 桥接超时）
  const jobBusy = !!(activeJob && (activeJob.status === 'running' || activeJob.status === 'stopping'));
  useEffect(() => {
    if (!activeJob || (activeJob.status !== 'running' && activeJob.status !== 'stopping')) return;
    let alive = true;
    const poll = async () => {
      try {
        const res = await api(`/api/jobs/${encodeURIComponent(activeJob.id)}`);
        if (!alive || !res.job) return;
        const job = res.job;
        setActiveJob(job);
        if (job.records?.length) {
          setData((d) => {
            if (!d) return d;
            const seen = new Set(d.records.map((r) => r.id));
            const added = job.records.filter((r) => !seen.has(r.id) && !deletedIdsRef.current.has(r.id));
            if (!added.length && !res.stats) return d;
            return {
              ...d,
              records: added.length ? [...d.records, ...added] : d.records,
              stats: res.stats || d.stats,
            };
          });
        }
        if (job.status !== 'running' && job.status !== 'stopping') {
          setStatsVersion((v) => v + 1);
          if (job.status === 'done') {
            showToast(`生成完成：共 ${job.done}/${job.total} 张`, 'ok');
          } else if (job.status === 'stopped') {
            showToast(`已停止批次：已完成 ${job.done}/${job.total} 张`, 'ok');
          } else if (job.status === 'partial') {
            showToast(`部分完成：成功 ${job.done}/${job.total} 张，错误：${job.errors?.[0] || ''}`, 'err');
          } else {
            showToast(`生成失败：${job.errors?.[0] || '未知错误'}`, 'err');
          }
          refresh(false).catch(() => {});
        }
      } catch {
        /* 断线继续下轮重查，保持「结果待确认」而非假解除忙碌 */
      }
    };
    const timer = setInterval(poll, 1500);
    poll();
    return () => { alive = false; clearInterval(timer); };
  }, [activeJob?.id, activeJob?.status, refresh, showToast]);

  const stopActiveJob = useCallback(async (mode) => {
    if (!activeJob) return;
    try {
      const res = await api(`/api/jobs/${encodeURIComponent(activeJob.id)}/stop`, {
        method: 'POST',
        body: { mode },
      });
      if (res.job) setActiveJob(res.job);
      showToast(mode === 'interrupt' ? '已发送中断指令给当前任务' : '将在当前这一张完成后停止后续生成', 'ok');
    } catch (e) {
      showToast('停止失败：' + e.message, 'err');
    }
  }, [activeJob, showToast]);

  const switchInstance = useCallback(async (id) => {
    const prev = data?.activeInstance;
    try {
      const res = await api('/api/instances/active', { method: 'POST', body: { id } });
      setData((d) => ({ ...d, activeInstance: res.active, comfy: res.instance }));
      showToast(`切到「${res.instance?.name || id}」了`, 'ok');
      const h = await api('/api/health').catch(() => ({ ok: false }));
      setHealth(h);
      const m = await api('/api/models').catch(() => null);
      if (m) setModelsState(m);
    } catch (e) {
      setData((d) => ({ ...d, activeInstance: prev }));
      showToast(e.message, 'err');
    }
  }, [data?.activeInstance, showToast]);

  const probeAll = useCallback(async () => {
    if (probing) return;
    setProbing(true);
    try {
      const res = await api('/api/instances/probe', { method: 'POST', body: {} });
      const map = {};
      for (const row of res.items || []) map[row.id] = row;
      setProbeMap(map);
      const ok = (res.items || []).filter((r) => r.ok).length;
      showToast(`探活完成：${ok}/${(res.items || []).length} 个能连上`, 'ok');
    } catch (e) {
      showToast('探活失败：' + e.message, 'err');
    } finally {
      setProbing(false);
    }
  }, [probing, showToast]);

  // 02 + 06：保存设置（强校验，失败发出 0 请求）
  const saveSettings = useCallback(async () => {
    const v = validateDraftSettings(draftRef.current, batchStrRef.current, false);
    if (!v.ok) {
      setFieldErrors(v.errors);
      return showToast(v.error, 'err');
    }
    setFieldErrors({});
    try {
      const res = await api('/api/settings', { method: 'POST', body: v.settings });
      setData((d) => ({ ...d, settings: res.settings }));
      syncSettingsPreservingDraft(res.settings, true);
      showToast('设置已保存', 'ok');
    } catch (e) {
      if (e.data?.fields) setFieldErrors(e.data.fields);
      showToast(e.message, 'err');
    }
  }, [syncSettingsPreservingDraft, showToast]);

  // 06：「只抽不画」仅传草稿临时参数，绝不改全局已保存设置
  const drawPreview = useCallback(async () => {
    const v = validateDraftSettings(draftRef.current, batchStrRef.current, false);
    if (!v.ok) {
      setFieldErrors(v.errors);
      return showToast(v.error, 'err');
    }
    setFieldErrors({});
    try {
      const res = await api('/api/draw', { method: 'POST', body: { settings: v.settings } });
      setDrawnResult({
        loras: res.loras || [],
        text: (res.loras || []).map((l) => `${l.name} → ${l.weight}`).join('\n') + '\n\n' + (res.loraData || ''),
      });
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const startBatch = useCallback(async ({ count, settings, saveFlag = true, lorasOverride = null, label = '' }) => {
    if (jobBusy || startingBatchRef.current) return showToast('已有正在执行的生成批次，请先等待或停止', 'err');
    startingBatchRef.current = true;
    const clientBatchId = 'b_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
    try {
      const res = await api('/api/jobs/start', {
        method: 'POST',
        body: {
          count,
          settings,
          saveSettings: saveFlag,
          clientBatchId,
          lorasOverride,
          label,
        },
      });
      if (res.settings) {
        setData((d) => ({ ...d, settings: res.settings }));
        if (saveFlag) syncSettingsPreservingDraft(res.settings, true);
      }
      setActiveJob(res.job);
    } catch (e) {
      if (e.data?.fields) setFieldErrors(e.data.fields);
      showToast('启动生成失败：' + e.message, 'err');
    } finally {
      startingBatchRef.current = false;
    }
  }, [jobBusy, syncSettingsPreservingDraft, showToast]);

  // 02 + 03 + 12：抽卡生成前严格校验张数、参数与池
  const generate = useCallback(async () => {
    const v = validateDraftSettings(draftRef.current, batchStrRef.current, true);
    if (!v.ok) {
      setFieldErrors(v.errors);
      return showToast(v.error, 'err');
    }
    setFieldErrors({});
    const counts = computePoolCounts(data?.loras, v.settings);
    if (v.settings.pinnedOnly && !counts.pinned.length) {
      return showToast('当前固定组为空（或文件已缺失），请先固定可用 LoRA 或关闭「只跑固定的」', 'err');
    }
    if (!v.settings.pinnedOnly && !counts.randomPool.length && !counts.pinned.length) {
      return showToast('随机池和固定组都为空，请先启用或固定至少一个可用 LoRA', 'err');
    }
    await startBatch({
      count: v.batch,
      settings: { ...v.settings, batch: v.batch },
      saveFlag: true,
      label: `抽卡生成 ${v.batch} 张`,
    });
  }, [data?.loras, startBatch, showToast]);

  const generateDrawn = useCallback(async (drawnLoras) => {
    if (!Array.isArray(drawnLoras) || !drawnLoras.length) return;
    const v = validateDraftSettings(draftRef.current, '1', false);
    if (!v.ok) {
      setFieldErrors(v.errors);
      return showToast(v.error, 'err');
    }
    setFieldErrors({});
    await startBatch({
      count: 1,
      settings: v.settings,
      saveFlag: false,
      lorasOverride: drawnLoras,
      label: '按抽卡结果生成 1 张',
    });
  }, [startBatch, showToast]);

  // 09：筛选中评分 / 取消收藏后智能翻页
  const openRecordById = useCallback((id) => {
    const scrollY = window.scrollY;
    setOpenId(id);
    try {
      const url = id ? `#r${id}` : location.pathname + location.search;
      history.replaceState(null, '', url);
    } catch {}
    window.scrollTo(0, scrollY);
    requestAnimationFrame(() => window.scrollTo(0, scrollY));
  }, []);

  const navList = useMemo(
    () => (data ? applyFilters(data.records, filters) : []),
    [data, filters]
  );

  const advanceAfterFilterChange = useCallback((updatedRecords, targetId, prevNavIds) => {
    if (openId !== targetId) return;
    const nextNav = applyFilters(updatedRecords, filters);
    if (nextNav.some((r) => r.id === targetId)) return; // 仍在筛选结果中，保持定位
    if (!nextNav.length) {
      openRecordById(null);
      showToast('当前筛选已全部处理完成', 'ok');
      return;
    }
    const prevIdx = prevNavIds.indexOf(targetId);
    const nextIds = new Set(nextNav.map((r) => r.id));
    // 优先找原下一条，再找原上一条
    let pick = null;
    for (let i = prevIdx + 1; i < prevNavIds.length; i++) {
      if (nextIds.has(prevNavIds[i])) { pick = prevNavIds[i]; break; }
    }
    if (pick == null) {
      for (let i = prevIdx - 1; i >= 0; i--) {
        if (nextIds.has(prevNavIds[i])) { pick = prevNavIds[i]; break; }
      }
    }
    openRecordById(pick != null ? pick : nextNav[0].id);
  }, [filters, openId, openRecordById, showToast]);

  const score = useCallback(async (id, value) => {
    const mutKey = `score:${id}`;
    if (recordMutInflightRef.current.has(mutKey)) return;
    recordMutInflightRef.current.add(mutKey);
    const prevNavIds = navList.map((r) => r.id);
    try {
      const res = await api(`/api/records/${id}/score`, { method: 'POST', body: { score: value } });
      let nextRecords = null;
      setData((d) => {
        if (!d) return d;
        nextRecords = d.records.map((r) => (r.id === id ? res.record : r));
        return { ...d, records: nextRecords, stats: res.stats };
      });
      setStatsVersion((v) => v + 1);
      if (nextRecords) advanceAfterFilterChange(nextRecords, id, prevNavIds);
    } catch (e) {
      showToast(e.message, 'err');
    } finally {
      recordMutInflightRef.current.delete(mutKey);
    }
  }, [navList, advanceAfterFilterChange, showToast]);

  const favorite = useCallback(async (id, value) => {
    const mutKey = `fav:${id}`;
    if (recordMutInflightRef.current.has(mutKey)) return;
    recordMutInflightRef.current.add(mutKey);
    const prevNavIds = navList.map((r) => r.id);
    try {
      const res = await api(`/api/records/${id}/favorite`, { method: 'POST', body: { favorite: value } });
      let nextRecords = null;
      setData((d) => {
        if (!d) return d;
        nextRecords = d.records.map((r) => (r.id === id ? res.record : r));
        return { ...d, records: nextRecords };
      });
      if (nextRecords) advanceAfterFilterChange(nextRecords, id, prevNavIds);
    } catch (e) {
      showToast(e.message, 'err');
    } finally {
      recordMutInflightRef.current.delete(mutKey);
    }
  }, [navList, advanceAfterFilterChange, showToast]);

  const changeLoras = useCallback(async (id, loras) => {
    try {
      const res = await api(`/api/records/${id}/loras`, { method: 'POST', body: { loras } });
      setData((d) => ({
        ...d,
        records: d.records.map((r) => (r.id === id ? res.record : r)),
        stats: res.stats,
      }));
      setStatsVersion((v) => v + 1);
      showToast(`已覆写记录 #${id} 的 LoRA 列表`, 'ok');
    } catch (e) {
      showToast(e.message, 'err');
      throw e;
    }
  }, [showToast]);

  const deleteRecord = useCallback(async (id) => {
    const ans = await askConfirm({
      title: '移除记录',
      message: `确定移除记录 #${id}？\n仅删除记录索引，磁盘原图文件会保留。`,
      okText: '确认移除',
      danger: true,
    });
    if (ans !== 'ok') return;
    try {
      const res = await api(`/api/records/${id}`, { method: 'DELETE' });
      markDeletedIds([id]);
      setData((d) => ({
        ...d,
        records: d.records.filter((r) => r.id !== id),
        stats: res.stats,
      }));
      setStatsVersion((v) => v + 1);
      openRecordById(null);
      showToast('已移除 1 条记录（原图已保留）', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [askConfirm, markDeletedIds, openRecordById, showToast]);

  // 01：批量删除冻结可见交集，部分失败显示成功/失败数并保留失败项重试
  const deleteManyRecords = useCallback(async (ids) => {
    const frozen = Array.isArray(ids) ? [...new Set(ids)] : [];
    if (!frozen.length) return { cancelled: true, okCount: 0, failedIds: [] };
    const ans = await askConfirm({
      title: '批量移除记录',
      message: `确定移除当前筛选下已选中的 ${frozen.length} 条记录？\n仅移除记录索引，保留磁盘原图，移除后索引无法恢复。`,
      okText: `移除 ${frozen.length} 条记录`,
      danger: true,
    });
    if (ans !== 'ok') return { cancelled: true, okCount: 0, failedIds: frozen };

    let lastStats = null;
    const deletedSet = new Set();
    const failedIds = [];
    for (const id of frozen) {
      try {
        const res = await api(`/api/records/${id}`, { method: 'DELETE' });
        deletedSet.add(id);
        if (res?.stats) lastStats = res.stats;
      } catch {
        failedIds.push(id);
      }
    }
    if (deletedSet.size) {
      markDeletedIds(deletedSet);
      setData((d) => ({
        ...d,
        records: d.records.filter((r) => !deletedSet.has(r.id)),
        stats: lastStats || d.stats,
      }));
      setStatsVersion((v) => v + 1);
      if (deletedSet.has(openId)) openRecordById(null);
    }
    if (failedIds.length) {
      showToast(`已移除 ${deletedSet.size} 条记录，失败 ${failedIds.length} 条（已保留失败项供重试）`, 'err');
    } else {
      showToast(`已移除 ${deletedSet.size} 条记录（原图已保留）`, 'ok');
    }
    return { cancelled: false, okCount: deletedSet.size, failedIds };
  }, [askConfirm, markDeletedIds, openId, openRecordById, showToast]);

  const toggleLora = useCallback(async (name, enabled) => {
    setData((d) => ({
      ...d,
      loras: d.loras.map((l) => (l.name === name ? { ...l, enabled } : l)),
    }));
    try {
      await api('/api/loras/toggle', { method: 'POST', body: { name, enabled } });
    } catch (e) {
      showToast(e.message, 'err');
      refresh(false).catch(() => {});
    }
  }, [showToast, refresh]);

  const bulk = useCallback(async (enabled, names = null) => {
    try {
      const res = await api('/api/loras/enable-all', { method: 'POST', body: { enabled, ...(names ? { names } : {}) } });
      setData((d) => ({ ...d, loras: res.loras }));
      showToast(names ? `已对当前命中 ${names.length} 项执行${enabled ? '启用' : '禁用'}` : (enabled ? '已全部启用' : '已全部禁用'), 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const setRange = useCallback(async (name, weightMin, weightMax) => {
    try {
      const res = await api('/api/loras/range', { method: 'POST', body: { name, weightMin, weightMax } });
      setData((d) => ({ ...d, loras: d.loras.map((l) => (l.name === name ? res.lora : l)) }));
      showToast(
        weightMin === null && weightMax === null
          ? '已恢复跟随全局权重'
          : `权重区间：${res.lora.weightMin ?? '全局'} ~ ${res.lora.weightMax ?? '全局'}`,
        'ok'
      );
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const setBias = useCallback(async (name, bias) => {
    try {
      const res = await api('/api/loras/bias', { method: 'POST', body: { name, bias } });
      setData((d) => ({ ...d, loras: d.loras.map((l) => (l.name === name ? res.lora : l)) }));
      showToast(bias === null ? '已复位为 1 倍' : `偏好倍率：${res.lora.bias}`, 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  // 03 + 06：固定开关仅同步 pinnedOnly 字段，绝不覆盖左侧未保存草稿
  const syncPinnedOnlyField = useCallback((nextSettings) => {
    if (!nextSettings) return;
    setData((d) => (d ? { ...d, settings: nextSettings } : d));
    setSavedSettings((prev) => (prev ? { ...prev, pinnedOnly: !!nextSettings.pinnedOnly } : nextSettings));
    setDraft((prev) => ({ ...prev, pinnedOnly: !!nextSettings.pinnedOnly }));
  }, []);

  const pinLora = useCallback(async (name, pinned) => {
    try {
      const res = await api('/api/loras/pin', { method: 'POST', body: { name, pinned } });
      setData((d) => ({
        ...d,
        loras: res.loras || d.loras.map((l) => (l.name === name ? res.lora : l)),
      }));
      if (res.settings) syncPinnedOnlyField(res.settings);
      if (res.pinnedOnlyAutoCleared) {
        showToast(`已取消固定「${name}」，固定组已空并自动关闭「只跑固定的」`, 'ok');
      } else {
        showToast(pinned ? `已固定：${name}` : `已取消固定：${name}`, 'ok');
      }
    } catch (e) {
      showToast(e.message, 'err');
      refresh(false).catch(() => {});
    }
  }, [syncPinnedOnlyField, showToast, refresh]);

  // 03 + 06：组合固定使用接口返回的新列表校验，缺成员时拒绝且保留原固定组；只跑这组使用草稿参数
  const pinCombo = useCallback(async (names, replace = true, extra = false, runNow = false) => {
    try {
      const wantPinnedOnly = !extra;
      const res = await api('/api/loras/pin-combo', {
        method: 'POST',
        body: { names, replace, pinnedOnly: wantPinnedOnly },
      });
      setData((d) => ({ ...d, loras: res.loras }));
      if (res.settings) syncPinnedOnlyField(res.settings);
      showToast(`已固定 ${res.pinned.length} 个${extra ? '（会再加随机）' : '（只跑这组）'}`, 'ok');
      if (runNow) {
        const nextDraft = { ...draftRef.current, pinnedOnly: wantPinnedOnly };
        const v = validateDraftSettings(nextDraft, '1', false);
        if (!v.ok) {
          setFieldErrors(v.errors);
          return showToast('组合已固定，但当前设置存在非法项未能启动生成：' + v.error, 'err');
        }
        await startBatch({
          count: 1,
          settings: v.settings,
          saveFlag: false,
          label: '只跑固定组合 1 张',
        });
      }
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [syncPinnedOnlyField, startBatch, showToast]);

  // 06：切「只跑固定的」只更新 pinnedOnly 字段，左侧未保存草稿丝毫不动
  const setPinnedOnly = useCallback(async (on) => {
    try {
      const res = await api('/api/settings', { method: 'POST', body: { pinnedOnly: !!on } });
      syncPinnedOnlyField(res.settings);
      showToast(on ? '只跑固定组，不加随机' : '固定组 + 随机', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [syncPinnedOnlyField, showToast]);

  // 06 + 08：重跑支持传入左侧当前草稿正向/负向与副本 LoRA，回退差异明确提示
  const runReroll = useCallback(async (recordId, mode, lorasOverride = null) => {
    if (jobBusy) throw new Error('正在生成中，等当前批次完成后再来');
    const curDraft = draftRef.current;
    const body = { promptMode: mode };
    if (mode === 'current-pos' || mode === 'current' || mode === 'current-both') {
      body.prompt = curDraft.prompt;
    }
    if (mode === 'current-both') {
      body.negative = curDraft.negative;
    }
    if (Array.isArray(lorasOverride) && lorasOverride.length) {
      body.loras = lorasOverride;
    }
    const res = await api(`/api/records/${recordId}/reroll`, { method: 'POST', body });
    setData((d) => ({ ...d, records: [...d.records, res.record] }));
    setStatsVersion((v) => v + 1);
    const fbNote = res.fallbacks?.length ? `（${res.fallbacks.join('；')}）` : '';
    showToast(`已生成 #${res.record.id}（种子 ${res.record.seed}）${fbNote}`, 'ok');
    return res.record;
  }, [jobBusy, showToast]);

  const searchCombo = useCallback((names) => {
    setFilters((f) => ({ ...f, loraSet: names.slice(), lora: '' }));
    showToast(`已筛选含这 ${names.length} 个 LoRA 的图`, 'ok');
  }, [showToast]);

  const clearPins = useCallback(async () => {
    const ans = await askConfirm({
      title: '清空固定组',
      message: '确定取消所有固定 LoRA？若当前勾选了「只跑固定的」将同步退出。',
      okText: '全部取消',
    });
    if (ans !== 'ok') return;
    try {
      const res = await api('/api/loras/pin-clear', { method: 'POST' });
      setData((d) => ({ ...d, loras: res.loras || d.loras.map((l) => ({ ...l, pinned: undefined })) }));
      if (res.settings) syncPinnedOnlyField(res.settings);
      showToast(res.pinnedOnlyAutoCleared ? '已清空固定项并退出「只跑固定的」' : '已清空固定项', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [askConfirm, syncPinnedOnlyField, showToast]);

  const resetRanges = useCallback(async () => {
    const ans = await askConfirm({
      title: '重置权重区间',
      message: '把所有 LoRA 的自定义权重区间清空，全部恢复跟随全局？',
      okText: '确认重置',
    });
    if (ans !== 'ok') return;
    try {
      const res = await api('/api/loras/range-reset', { method: 'POST' });
      setData((d) => ({ ...d, loras: res.loras }));
      showToast('已全部跟随全局权重', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [askConfirm, showToast]);

  const enableTop = useCallback(async (rawLimit, names = null) => {
    const n = parseStrictNum(rawLimit);
    if (!Number.isInteger(n) || n < 1 || n > 200) {
      return showToast('前 N 名请输入 1~200 的整数', 'err');
    }
    try {
      const res = await api('/api/loras/enable-top', {
        method: 'POST',
        body: { limit: n, ...(names ? { names } : {}) },
      });
      setData((d) => ({ ...d, loras: res.loras }));
      showToast(names ? `已在当前命中项中启用前 ${n} 名` : `已只启用前 ${n} 名`, 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const syncLoras = useCallback(async () => {
    try {
      const res = await api('/api/loras/sync', { method: 'POST' });
      setData((d) => ({ ...d, loras: res.loras }));
      if (res.settings) syncPinnedOnlyField(res.settings);
      const srcLabel = res.source === 'menu' ? '（已同步 LoRA 界面）' : res.source === 'local' ? '（本地目录直扫）' : '';
      const pLabel = res.previewsSynced ? ` · 补图 ${res.previewsSynced}` : '';
      const clearNote = res.pinnedOnlyAutoCleared ? ' · 固定项已失效，已退出仅固定模式' : '';
      if (!res.loras.length && res.settings?.loraPrefix) {
        showToast('未匹配到 LoRA，请在抽卡设置中调整「同步筛选」，保存后再同步', 'err');
      } else {
        showToast(`已同步 ${res.loras.length} 个 LoRA${srcLabel}${pLabel}${clearNote}`, 'ok');
      }
      refresh(false).catch(() => {});
    } catch (e) {
      showToast('同步失败: ' + e.message, 'err');
    }
  }, [syncPinnedOnlyField, showToast, refresh]);

  const showTip = useCallback((name, e) => {
    const r = e.currentTarget.getBoundingClientRect();
    setTip({ name, left: r.left, top: r.top, width: r.width, height: r.height });
  }, []);
  const hideTip = useCallback(() => setTip(null), []);

  // 10：并发按实例+名称去重，返回成功布尔供批量汇总
  const previewInflightRef = useRef(new Set());
  const makePreview = useCallback(async (name, weight = 1, silent = false) => {
    const instKey = `${data?.activeInstance || 'default'}::${name}`;
    if (previewInflightRef.current.has(instKey)) return { ok: false, skipped: true };
    previewInflightRef.current.add(instKey);
    setPreviewBusy((list) => (list.includes(name) ? list : [...list, name]));
    hideTip();
    try {
      const res = await api(`/api/previews/${encodeURIComponent(name)}`, {
        method: 'POST',
        body: { weight },
      });
      setData((d) => ({ ...d, previews: { ...(d.previews || {}), [name]: res.preview } }));
      if (!silent) showToast(`预览图已生成: ${name}`, 'ok');
      return { ok: true, skipped: false };
    } catch (e) {
      if (!silent) showToast(`生成预览失败 (${name}): ` + e.message, 'err');
      return { ok: false, skipped: false, error: e.message };
    } finally {
      previewInflightRef.current.delete(instKey);
      setPreviewBusy((list) => list.filter((n) => n !== name));
    }
  }, [data?.activeInstance, hideTip, showToast]);

  // 10：冻结候选快照，统计成功/失败/跳过，支持停止与仅重试失败项
  const runMissingBatch = useCallback(async (namesSnapshot, scopeLabel) => {
    const frozen = [...new Set(namesSnapshot || [])];
    if (!frozen.length) return showToast('没有需要补齐预览图的 LoRA', 'ok');
    const ans = await askConfirm({
      title: `补齐预览图（${scopeLabel}）`,
      message: `将为「${scopeLabel}」中的 ${frozen.length} 个缺失预览图 LoRA 依次生成预览（预计约 ${Math.ceil((frozen.length * 28) / 60)} 分钟）。期间可随时点「停止后续」。继续？`,
      okText: `开始补图 (${frozen.length})`,
    });
    if (ans !== 'ok') return;

    previewStopRef.current = false;
    setPreviewBatch({ running: true, total: frozen.length, done: 0, succeeded: 0, skipped: 0, failed: [] });
    let succeeded = 0, skipped = 0, done = 0;
    const failed = [];
    try {
      for (const name of frozen) {
        if (previewStopRef.current) break;
        const r = await makePreview(name, 1, true);
        done += 1;
        if (r.ok) succeeded += 1;
        else if (r.skipped) skipped += 1;
        else failed.push(name);
        setPreviewBatch({ running: true, total: frozen.length, done, succeeded, skipped, failed: failed.slice() });
      }
      const stopped = previewStopRef.current && done < frozen.length;
      if (stopped) {
        showToast(`补图已停止：成功 ${succeeded}，失败 ${failed.length}，跳过 ${skipped}`, 'ok');
      } else if (succeeded === 0 && failed.length > 0) {
        showToast(`预览图补齐全部失败（${failed.length} 项）`, 'err');
      } else if (failed.length > 0) {
        showToast(`预览图部分完成：成功 ${succeeded}，失败 ${failed.length}（可点重试失败）`, 'err');
      } else {
        showToast(`预览图补齐完成：成功 ${succeeded}${skipped ? `，跳过 ${skipped}` : ''}`, 'ok');
      }
    } finally {
      setPreviewBatch({ running: false, total: frozen.length, done, succeeded, skipped, failed });
    }
  }, [askConfirm, makePreview, showToast]);

  const stopMissingBatch = useCallback(() => {
    previewStopRef.current = true;
    showToast('将在当前预览图完成后停止后续补图', 'ok');
  }, [showToast]);

  const retryMissingFailed = useCallback(() => {
    if (!previewBatch.failed.length || previewBatch.running) return;
    runMissingBatch(previewBatch.failed, '失败项重试');
  }, [previewBatch.failed, previewBatch.running, runMissingBatch]);

  const handleCopyText = useCallback(async (text, label) => {
    const ok = await copyText(text);
    showToast(ok ? `已复制${label}` : `复制${label}失败`, ok ? 'ok' : 'err');
  }, [showToast]);

  const poolCounts = useMemo(() => computePoolCounts(data?.loras, draft), [data?.loras, draft]);

  const navIdx = openId == null ? -1 : navList.findIndex((r) => r.id === openId);
  const navPrev = navIdx > 0 ? navList[navIdx - 1] : null;
  const navNext = navIdx >= 0 && navIdx < navList.length - 1 ? navList[navIdx + 1] : null;
  const goPrev = useCallback(() => { if (navPrev) openRecordById(navPrev.id); }, [navPrev, openRecordById]);
  const goNext = useCallback(() => { if (navNext) openRecordById(navNext.id); }, [navNext, openRecordById]);

  if (!data) {
    return html`<div class="loading">加载中…</div><${Toast} toast=${toast} />`;
  }

  const openRecord = data.records.find((r) => r.id === openId);
  const hasHigherOverRecord = !!(confirmDlg || presetDraft || instOpen || zoomPreview);

  useEffect(() => {
    if (!isDrawerMode || !rankDrawerOpen) return;
    const onKey = (e) => {
      if (e.key === 'Escape' && !openRecord && !hasHigherOverRecord) {
        e.preventDefault();
        closeRankDrawer();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isDrawerMode, rankDrawerOpen, openRecord, hasHigherOverRecord, closeRankDrawer]);

  const handleOpenRank = useCallback(() => {
    if (isDrawerMode) setRankDrawerOpen(true);
    else if (rankCollapsed) toggleRankCollapsed();
  }, [isDrawerMode, rankCollapsed, toggleRankCollapsed]);

  const handleCloseRank = useCallback(() => {
    if (isDrawerMode) closeRankDrawer();
    else toggleRankCollapsed();
  }, [isDrawerMode, closeRankDrawer, toggleRankCollapsed]);

  const handleSearchCombo = useCallback((names) => {
    searchCombo(names);
    if (isDrawerMode) closeRankDrawer();
  }, [searchCombo, isDrawerMode, closeRankDrawer]);

  if (isEmbedDesktop) {
    const activeInst = (data.instances || []).find((x) => x.id === data.activeInstance);
    const activeProbe = probeMap[data.activeInstance];
    const healthOk = !!health?.ok;
    const healthText = probing ? '探活中' : (healthOk ? '已连接' : health ? '已断开' : '连接中');
    const healthTitle = health?.error || activeProbe?.error || (healthOk ? `已连接 ${activeInst?.name || ''}` : 'ComfyUI 未连通');
    const mainCls = 'roul-main'
      + (!isDrawerMode && rankCollapsed ? ' folded' : '')
      + (isDrawerMode && rankDrawerOpen ? ' overlay-open' : '');

    return html`
      <div class="roul-shell">
        <header class="roul-row roul-header">
          <div class="roul-sig"><${Ico} name="dice" /></div>
          <h1>LoRA 轮盘</h1>
          <span class=${'roul-live ' + (probing ? 'probing' : healthOk ? 'ok' : health ? 'bad' : '')} title=${healthTitle}>
            <i></i>${healthText}
          </span>
          <div class="roul-grow"></div>
          <label for="roulHostSel">实例</label>
          <select id="roulHostSel"
                  value=${data.activeInstance}
                  onChange=${(e) => switchInstance(e.currentTarget.value)}
                  disabled=${jobBusy}
                  title=${jobBusy ? '批次生成期间已锁定实例' : '切换 ComfyUI 实例'}>
            ${(data.instances || []).map((it) => html`
              <option value=${it.id}>
                ${(probeMap[it.id]?.ok ? '● ' : probeMap[it.id] ? '○ ' : '') + it.name}
              </option>
            `)}
          </select>
          <button type="button" class="roul-btn" onClick=${probeAll} disabled=${probing}>
            <${Ico} name="pulse" /> ${probing ? '探活中…' : '探活'}
          </button>
          <button type="button" class="roul-btn" onClick=${() => setInstOpen(true)} disabled=${jobBusy} title="增删改实例地址">
            <${Ico} name="settings" /> 实例管理
          </button>
          <button type="button" class="roul-btn roul-soft" onClick=${syncLoras} disabled=${jobBusy}>
            <${Ico} name="refresh" /> 同步 LoRA
          </button>
        </header>

        <main class=${mainCls}>
          <${SettingsPanel}
            draft=${draft}
            batchStr=${batchStr}
            setBatchStr=${updateBatchStr}
            dirtyKeys=${dirtyKeys}
            fieldErrors=${fieldErrors}
            onDraftChange=${onDraftChange}
            onResetDraft=${onResetDraft}
            onSave=${saveSettings}
            onDrawPreview=${drawPreview}
            onGenerate=${generate}
            onGenerateDrawn=${generateDrawn}
            drawnResult=${drawnResult}
            onClearDrawn=${() => setDrawnResult(null)}
            busy=${jobBusy}
            modelsState=${modelsState}
            modelsBusy=${modelsBusy}
            onReloadModels=${reloadModels}
            workflowCaps=${data.workflowCaps}
            poolCounts=${poolCounts}
            onCopyText=${handleCopyText}
            narrowCollapsed=${settingsCollapsed}
            onToggleNarrowCollapse=${() => setSettingsCollapsed((v) => !v)}
            isNarrow=${false}
            isEmbedDesktop=${true}
            onPin=${pinLora}
            onClearPins=${clearPins}
            onSetPinnedOnly=${setPinnedOnly}
          />

          <div class="roul-scrim" hidden=${!(isDrawerMode && rankDrawerOpen)} onClick=${closeRankDrawer}></div>

          <${RankingPanel}
            stats=${data.stats}
            statsVersion=${statsVersion}
            loras=${data.loras}
            previews=${data.previews || {}}
            previewBusy=${previewBusy}
            previewBatch=${previewBatch}
            draft=${draft}
            poolCounts=${poolCounts}
            onToggle=${toggleLora}
            onBulk=${bulk}
            onEnableTop=${enableTop}
            onRange=${setRange}
            onRangeReset=${resetRanges}
            onBias=${setBias}
            onPin=${pinLora}
            onClearPins=${clearPins}
            onPinCombo=${pinCombo}
            onSearchCombo=${handleSearchCombo}
            onSetPinnedOnly=${setPinnedOnly}
            onPreview=${makePreview}
            onZoomPreview=${(name, preview) => setZoomPreview({ name, preview })}
            onShowTip=${showTip}
            onHideTip=${hideTip}
            onMakeMissing=${runMissingBatch}
            onStopMissing=${stopMissingBatch}
            onRetryMissingFailed=${retryMissingFailed}
            collapsed=${false}
            onToggleCollapse=${handleCloseRank}
            isEmbedDesktop=${true}
            onToast=${showToast}
          />

          <${Gallery}
            records=${data.records}
            filters=${filters}
            setFilters=${setFilters}
            onOpen=${openRecordById}
            onSavePreset=${(d) => setPresetDraft(d)}
            onFavorite=${favorite}
            onDeleteMany=${deleteManyRecords}
            loras=${data.loras}
            cols=${effCols}
            setCols=${setCols}
            chosenCols=${cols}
            fitMode=${fitMode}
            setFitMode=${setFitMode}
            isEmbedDesktop=${true}
            onOpenRank=${handleOpenRank}
            showRankBtnRef=${showRankBtnRef}
            activeJob=${activeJob}
            jobBusy=${jobBusy}
            activeInstanceName=${data.comfy?.name || activeInst?.name || '默认'}
            onStopJob=${stopActiveJob}
          />
        </main>

        ${openRecord && html`
          <${RecordModal}
            record=${openRecord}
            onOpenNew=${openRecordById}
            onToast=${showToast}
            onRefresh=${() => refresh(false)}
            onReroll=${runReroll}
            onSavePreset=${(d) => setPresetDraft(d)}
            workflowCaps=${data.workflowCaps}
            hasHigherModal=${hasHigherOverRecord}
            index=${navIdx}
            total=${navList.length}
            onPrev=${goPrev}
            onNext=${goNext}
            hasPrev=${!!navPrev}
            hasNext=${!!navNext}
            loras=${data.loras}
            previews=${data.previews || {}}
            onClose=${() => openRecordById(null)}
            onScore=${score}
            onLorasChange=${changeLoras}
            onDelete=${deleteRecord}
            onFavorite=${favorite}
            onShowTip=${showTip}
            onHideTip=${hideTip}
            askConfirm=${askConfirm}
            isEmbedDesktop=${true}
          />
        `}

        <${HoverTip} tip=${tip} previews=${data.previews || {}} />

        <${PreviewZoomModal}
          item=${zoomPreview}
          busy=${!!(zoomPreview && previewBusy.includes(zoomPreview.name))}
          onClose=${() => setZoomPreview(null)}
          onRegenerate=${makePreview}
        />

        ${presetDraft && html`
          <${SavePresetModal}
            draft=${presetDraft}
            onClose=${() => setPresetDraft(null)}
            onToast=${showToast}
          />
        `}

        ${instOpen && html`
          <${InstancesModal}
            onClose=${() => setInstOpen(false)}
            onToast=${showToast}
            onSaved=${async (res) => {
              setData((d) => ({
                ...d,
                instances: res.instances || d.instances,
                activeInstance: res.active || d.activeInstance,
              }));
              setProbeMap({});
              const h = await api('/api/health').catch(() => ({ ok: false }));
              setHealth(h);
              const m = await api('/api/models').catch(() => null);
              if (m) setModelsState(m);
            }}
          />
        `}

        <${ConfirmModal} dialog=${confirmDlg} onResolve=${resolveConfirm} />
        <${Toast} toast=${toast} />
      </div>
    `;
  }

  return html`
    <header class="topbar">
      <div class="brand">
        <span class="dot ${health?.ok ? 'ok' : health ? 'bad' : ''}"></span>
        <h1>LoRA Roulette</h1>
        ${jobBusy && html`<span class="progress">生成中 ${activeJob.done}/${activeJob.total}</span>`}
      </div>
      <div class="top-actions">
        <span class="inst-pick">
          <span class="inst-label">实例</span>
          <select
            value=${data.activeInstance}
            onChange=${(e) => switchInstance(e.currentTarget.value)}
            disabled=${jobBusy}
            title=${jobBusy ? '批次生成期间已锁定实例' : '切换 ComfyUI 实例'}
          >
            ${(data.instances || []).map((it) => html`
              <option value=${it.id}>
                ${(probeMap[it.id]?.ok ? '🟢 ' : probeMap[it.id] ? '🔴 ' : '') + it.name}
              </option>
            `)}
          </select>
        </span>
        <button type="button" class="btn ghost small" onClick=${probeAll} disabled=${probing}>
          ${probing ? '探活中…' : '探活'}
        </button>
        <button type="button" class="btn ghost small" onClick=${() => setInstOpen(true)} disabled=${jobBusy} title="增删改实例地址">
          实例…
        </button>
        <button type="button" class="btn ghost small" onClick=${syncLoras} disabled=${jobBusy}>同步 LoRA 列表</button>
      </div>
    </header>

    ${jobBusy && html`
      <div class="job-bar">
        <span class="job-msg">
          <b>${activeJob.label || '生成批次'}</b> · 已完成 ${activeJob.done}/${activeJob.total} 张 · 实例「${activeJob.instanceName || data.comfy?.name || '默认'}」（参数与池已冻结，下一批才用新设置）
        </span>
        <button type="button" class="btn ghost small" disabled=${activeJob.stopMode === 'after-current'}
                onClick=${() => stopActiveJob('after-current')}>
          ${activeJob.stopMode === 'after-current' ? '等待当前张结束…' : '停止后续'}
        </button>
        <button type="button" class="btn small danger-btn" onClick=${() => stopActiveJob('interrupt')}>
          中断当前
        </button>
      </div>
    `}

    <main class=${'layout' + (rankCollapsed ? ' rank-collapsed' : '')}>
      <${SettingsPanel}
        draft=${draft}
        batchStr=${batchStr}
        setBatchStr=${updateBatchStr}
        dirtyKeys=${dirtyKeys}
        fieldErrors=${fieldErrors}
        onDraftChange=${onDraftChange}
        onResetDraft=${onResetDraft}
        onSave=${saveSettings}
        onDrawPreview=${drawPreview}
        onGenerate=${generate}
        onGenerateDrawn=${generateDrawn}
        drawnResult=${drawnResult}
        busy=${jobBusy}
        modelsState=${modelsState}
        modelsBusy=${modelsBusy}
        onReloadModels=${reloadModels}
        workflowCaps=${data.workflowCaps}
        poolCounts=${poolCounts}
        onCopyText=${handleCopyText}
        narrowCollapsed=${settingsCollapsed}
        onToggleNarrowCollapse=${() => setSettingsCollapsed((v) => !v)}
        isNarrow=${isNarrow}
      />

      <${RankingPanel}
        stats=${data.stats}
        statsVersion=${statsVersion}
        loras=${data.loras}
        previews=${data.previews || {}}
        previewBusy=${previewBusy}
        previewBatch=${previewBatch}
        draft=${draft}
        poolCounts=${poolCounts}
        onToggle=${toggleLora}
        onBulk=${bulk}
        onEnableTop=${enableTop}
        onRange=${setRange}
        onRangeReset=${resetRanges}
        onBias=${setBias}
        onPin=${pinLora}
        onClearPins=${clearPins}
        onPinCombo=${pinCombo}
        onSearchCombo=${searchCombo}
        onSetPinnedOnly=${setPinnedOnly}
        onPreview=${makePreview}
        onZoomPreview=${(name, preview) => setZoomPreview({ name, preview })}
        onShowTip=${showTip}
        onHideTip=${hideTip}
        onMakeMissing=${runMissingBatch}
        onStopMissing=${stopMissingBatch}
        onRetryMissingFailed=${retryMissingFailed}
        collapsed=${rankCollapsed}
        onToggleCollapse=${toggleRankCollapsed}
      />

      <${Gallery}
        records=${data.records}
        filters=${filters}
        setFilters=${setFilters}
        onOpen=${openRecordById}
        onSavePreset=${(d) => setPresetDraft(d)}
        onDeleteMany=${deleteManyRecords}
        loras=${data.loras}
        cols=${effCols}
        setCols=${setCols}
        chosenCols=${cols}
        fitMode=${fitMode}
        setFitMode=${setFitMode}
      />
    </main>

    ${openRecord && html`
      <${RecordModal}
        record=${openRecord}
        onOpenNew=${openRecordById}
        onToast=${showToast}
        onRefresh=${() => refresh(false)}
        onReroll=${runReroll}
        onSavePreset=${(d) => setPresetDraft(d)}
        workflowCaps=${data.workflowCaps}
        hasHigherModal=${hasHigherOverRecord}
        index=${navIdx}
        total=${navList.length}
        onPrev=${goPrev}
        onNext=${goNext}
        hasPrev=${!!navPrev}
        hasNext=${!!navNext}
        loras=${data.loras}
        previews=${data.previews || {}}
        onClose=${() => openRecordById(null)}
        onScore=${score}
        onLorasChange=${changeLoras}
        onDelete=${deleteRecord}
        onFavorite=${favorite}
        onShowTip=${showTip}
        onHideTip=${hideTip}
        askConfirm=${askConfirm}
      />
    `}

    <${HoverTip} tip=${tip} previews=${data.previews || {}} />

    <${PreviewZoomModal}
      item=${zoomPreview}
      busy=${!!(zoomPreview && previewBusy.includes(zoomPreview.name))}
      onClose=${() => setZoomPreview(null)}
      onRegenerate=${makePreview}
    />

    ${presetDraft && html`
      <${SavePresetModal}
        draft=${presetDraft}
        onClose=${() => setPresetDraft(null)}
        onToast=${showToast}
      />
    `}

    ${instOpen && html`
      <${InstancesModal}
        onClose=${() => setInstOpen(false)}
        onToast=${showToast}
        onSaved=${async (res) => {
          setData((d) => ({
            ...d,
            instances: res.instances || d.instances,
            activeInstance: res.active || d.activeInstance,
          }));
          setProbeMap({});
          const h = await api('/api/health').catch(() => ({ ok: false }));
          setHealth(h);
          const m = await api('/api/models').catch(() => null);
          if (m) setModelsState(m);
        }}
      />
    `}

    <${ConfirmModal} dialog=${confirmDlg} onResolve=${resolveConfirm} />
    <${Toast} toast=${toast} />
  `;
}

render(html`<${App} />`, document.getElementById('app'));
