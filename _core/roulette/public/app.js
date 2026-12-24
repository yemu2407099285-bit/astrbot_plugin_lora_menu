import { h, render } from 'preact';
import { useState, useEffect, useMemo, useCallback, useRef } from 'preact/hooks';
import htm from 'htm';

const html = htm.bind(h);

/* ------------------------------------------------------------------ */
/* API                                                                 */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { 'content-type': 'application/json' },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  if (res.status === 401 && window === window.top && ['/roulette', '/roulette.html'].includes(location.pathname)) {
    location.replace('/login.html?next=' + encodeURIComponent(location.pathname + location.search));
    throw Error('登录状态已失效');
  }
  const data = await res.json().catch(() => null);
  if (!res.ok || !data || (data.error && data.ok === undefined && !data.instance)) {
    throw new Error(data?.error || `请求失败 ${res.status}`);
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

// 把 [{name,weight}] 拼成 <lora:a:1><lora:b:0.6>
function formatLoraData(loras) {
  return (loras || [])
    .filter((l) => l && l.name)
    .map((l) => `<lora:${l.name}:${Number(Number(l.weight || 0).toFixed(1))}>`)
    .join('');
}

// WeiLin 节点吃的格式：<wlr:名字:权重:1:1>，逗号加空格分隔
function formatLoraWLr(loras) {
  return (loras || [])
    .filter((l) => l && l.name)
    .map(
      (l) =>
        `<wlr:${l.name}:${Number(Number(l.weight || 0).toFixed(1))}:1:1>`
    )
    .join(', ');
}

async function copyText(text) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 落到下面的兼容方案 */
  }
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
/* Toast                                                               */
/* ------------------------------------------------------------------ */

function Toast({ toast }) {
  if (!toast) return null;
  return html`<div class="toast ${toast.kind || ''}">${toast.msg}</div>`;
}

/* ------------------------------------------------------------------ */
/* 悬浮预览                                                            */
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

/* ------------------------------------------------------------------ */
/* 设置面板                                                            */
/* ------------------------------------------------------------------ */

function SettingsPanel({
  settings, onSave, onDrawPreview, busy, onGenerate, preview,
  modelsState, modelsBusy, onReloadModels,
}) {
  const [form, setForm] = useState(settings);
  const [batch, setBatch] = useState(settings.batch ?? 1);

  useEffect(() => setForm(settings), [settings]);

  const set = (key) => (e) => {
    const v = e.target.value;
    setForm((f) => ({ ...f, [key]: e.target.type === 'number' ? Number(v) : v }));
  };

  return html`
    <aside class="panel settings">
      <h2>抽卡设置</h2>

      <div class="field-row">
        <label>LoRA 数量${form.pinnedOnly ? html`<em class="lbl-note">（当前只跑固定组）</em>` : ''}</label>
        <div class="inline">
          <input type="number" min="1" max="12" step="1" value=${form.countMin} onInput=${set('countMin')}
                 disabled=${!!form.pinnedOnly} />
          <span class="sep">~</span>
          <input type="number" min="1" max="12" step="1" value=${form.countMax} onInput=${set('countMax')}
                 disabled=${!!form.pinnedOnly} />
        </div>
      </div>

      <div class="field-row">
        <label>权重范围</label>
        <div class="inline">
          <input type="number" min="0" max="2" step="0.1" value=${form.weightMin} onInput=${set('weightMin')} />
          <span class="sep">~</span>
          <input type="number" min="0" max="2" step="0.1" value=${form.weightMax} onInput=${set('weightMax')} />
        </div>
      </div>

      <div class="field-row">
        <label>偏好加权</label>
        <div class="inline">
          <select value=${form.biasMode || 'off'} onChange=${set('biasMode')}>
            <option value="off">关闭（均匀抽）</option>
            <option value="score">按评分</option>
            <option value="rank">按排名</option>
            <option value="manual">按手填倍率</option>
          </select>
        </div>
      </div>

      <div class="field-row">
        <label>加权强度</label>
        <div class="inline">
          <input type="number" min="0" max="3" step="0.1" value=${form.biasStrength ?? 1} onInput=${set('biasStrength')} />
          <span class="sep">倍</span>
        </div>
      </div>

      <div class="field-row">
        <label>尺寸（宽 × 高）</label>
        <div class="inline">
          <input type="number" min="64" max="4096" step="16" value=${form.width} onInput=${set('width')} />
          <span class="sep">×</span>
          <input type="number" min="64" max="4096" step="16" value=${form.height} onInput=${set('height')} />
        </div>
      </div>

      <div class="field-row">
        <label>steps / cfg</label>
        <div class="inline">
          <input type="number" min="1" max="100" step="1" value=${form.steps} onInput=${set('steps')} />
          <input type="number" min="0" max="20" step="0.1" value=${form.cfg} onInput=${set('cfg')} />
        </div>
      </div>

      <div class="field-row stack">
        <label>
          底模
          ${modelsState?.models?.length
            ? html`<em class=${"lbl-note " + (modelsState.currentOk === false ? "warn" : "")}>
                ${modelsState.instance?.name || ''} 上有 ${modelsState.models.length} 个${modelsState.currentOk === false ? ' · 当前这个不在清单里' : ''}
              </em>`
            : ''}
        </label>
        ${modelsState?.models?.length
          ? html`<select value=${form.model} onChange=${set('model')}>
              ${modelsState.models.map((m) => html`<option value=${m}>${m}</option>`)}
              ${modelsState.models.includes(form.model)
                ? null
                : html`<option value=${form.model}>${form.model}（清单里没有）</option>`}
            </select>`
          : html`<input type="text" spellcheck="false" value=${form.model} onInput=${set('model')} />`}
        <button class="btn ghost small" onClick=${() => onReloadModels?.()} disabled=${!!modelsBusy}>
          ${modelsBusy ? '读取中…' : '读底模'}
        </button>
      </div>

      <details class="prompt-details">
        <summary>正向提示词（${(form.prompt || '').length} 字符）</summary>
        <textarea rows="12" spellcheck="false" value=${form.prompt} onInput=${set('prompt')}></textarea>
      </details>

      <details class="prompt-details">
        <summary>负向提示词（${(form.negative || '').length} 字符）</summary>
        <textarea rows="8" spellcheck="false" value=${form.negative} onInput=${set('negative')}></textarea>
      </details>

      <div class="settings-actions">
        <button class="btn ghost" onClick=${() => onSave(form)}>保存设置</button>
        <button class="btn ghost" onClick=${() => onDrawPreview(form)}>只抽不画</button>
      </div>

      ${preview &&
      html`<pre class="preview">${preview}</pre>`}

      <div class="generate-box">
        <div class="batch-row">
          <label>生成张数</label>
          <input type="number" min="1" max="20" step="1" value=${batch}
                 onInput=${(e) => setBatch(Number(e.target.value) || 1)} />
        </div>
        <button class="btn big" disabled=${busy} onClick=${() => onGenerate(form, batch)}>
          ${busy ? '生成中…' : '抽卡生成'}
        </button>
      </div>
    </aside>
  `;
}

/* ------------------------------------------------------------------ */
/* 图库                                                                */
/* ------------------------------------------------------------------ */

function GalleryCard({ record, onOpen, onSavePreset, multiMode, selected, onToggleSelect }) {
  const scored = typeof record.score === 'number';
  const handleClick = () => {
    if (multiMode) {
      onToggleSelect && onToggleSelect(record.id);
      return;
    }
    onOpen(record.id);
  };
  return html`
    <div class="card ${scored ? 'scored' : 'unscored'} ${multiMode ? 'selecting' : ''} ${selected ? 'selected' : ''}" onClick=${handleClick}>
      <img class="card-img" src=${record.image} loading="lazy" alt=${'#' + record.id} />
      ${multiMode && html`<span class="card-check ${selected ? 'on' : ''}">${selected ? '✓' : ''}</span>`}
      ${record.favorite && html`<span class="card-fav" title="已收藏">★</span>`}
      ${!multiMode && html`
        <button class="card-save-preset"
                title="将这张图的 LoRA 串存为画风预设"
                onClick=${(e) => {
                  e.stopPropagation();
                  onSavePreset && onSavePreset({ record, loras: record.loras || [] });
                }}>
          存预设
        </button>
      `}
      <div class="card-score ${scored ? '' : 'empty'}">
        ${scored ? html`<span class="score-num">${record.score}</span>` : html`<span class="score-none">未打分</span>`}
      </div>
    </div>
  `;
}

// 筛选 + 排序：图库和大图翻页共用同一套口径，避免"看到 12 张却翻出别的图"
function applyFilters(records, filters) {
  let out = records.slice();

  if (filters.status === 'unscored') out = out.filter((r) => typeof r.score !== 'number');
  if (filters.status === 'scored') out = out.filter((r) => typeof r.score === 'number');
  if (filters.status === 'fav') out = out.filter((r) => r.favorite);

  const minW = Number(filters.minWeight);
  // 多选：每张图都必须同时含有全部已选 LoRA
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
      (r.loras || []).some(
        (l) => l.name === filters.lora && (!minW || Number(l.weight) >= minW)
      )
    );
  } else if (minW > 0) {
    out = out.filter((r) => (r.loras || []).some((l) => Number(l.weight) >= minW));
  }

  const sc = (r) => (typeof r.score === 'number' ? r.score : -1);
  if (filters.sort === 'new') out.sort((a, b) => b.id - a.id);
  if (filters.sort === 'scoreDesc') out.sort((a, b) => sc(b) - sc(a) || b.id - a.id);
  if (filters.sort === 'scoreLow') out.sort((a, b) => sc(a) - sc(b) || b.id - a.id);
  if (filters.sort === 'unscored')
    out.sort((a, b) => {
      const au = typeof a.score === 'number' ? 1 : 0;
      const bu = typeof b.score === 'number' ? 1 : 0;
      return au - bu || b.id - a.id;
    });

  return out;
}

function Gallery({ records, filters, setFilters, onOpen, onSavePreset, onDeleteMany, loras, cols, chosenCols, setCols }) {
  const list = useMemo(() => applyFilters(records, filters), [records, filters]);
  const [multiMode, setMultiMode] = useState(false);
  const [selIds, setSelIds] = useState([]);
  const [deleting, setDeleting] = useState(false);

  // 自动清理已不存在的选中 id
  useEffect(() => {
    const alive = new Set(records.map((r) => r.id));
    setSelIds((prev) => {
      const next = prev.filter((id) => alive.has(id));
      return next.length === prev.length ? prev : next;
    });
  }, [records]);

  const selSet = useMemo(() => new Set(selIds), [selIds]);
  const allShownSelected = list.length > 0 && list.every((r) => selSet.has(r.id));

  const toggleSelect = (id) => {
    setSelIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };
  const toggleAllShown = () => {
    if (allShownSelected) {
      const shown = new Set(list.map((r) => r.id));
      setSelIds((prev) => prev.filter((id) => !shown.has(id)));
    } else {
      setSelIds((prev) => [...new Set([...prev, ...list.map((r) => r.id)])]);
    }
  };
  const exitMulti = () => {
    setMultiMode(false);
    setSelIds([]);
  };
  const doBatchDelete = async () => {
    if (!selIds.length || deleting || !onDeleteMany) return;
    setDeleting(true);
    try {
      const ok = await onDeleteMany(selIds);
      if (ok) exitMulti();
    } finally {
      setDeleting(false);
    }
  };

  const setF = (key) => (e) => setFilters((f) => ({ ...f, [key]: e.target.value }));

  const need = Array.isArray(filters.loraSet) ? filters.loraSet.filter(Boolean) : [];
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerQ, setPickerQ] = useState('');
  const pickerRef = useRef(null);

  // 每个 LoRA 的图量，用来在列表里给个参考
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
    // 已选的排前面，免得搜出来还得翻
    return rows.slice().sort((a, b) => (need.includes(b.name) ? 1 : 0) - (need.includes(a.name) ? 1 : 0));
  }, [pickerAll, pickerQ, need]);

  const toggleLora = useCallback((name) => {
    setFilters((f) => {
      const cur = Array.isArray(f.loraSet) ? f.loraSet : [];
      const has = cur.includes(name);
      return { ...f, lora: '', loraSet: has ? cur.filter((x) => x !== name) : [...cur, name] };
    });
  }, [setFilters]);

  // 点外面 / 按 Esc 收起
  useEffect(() => {
    if (!pickerOpen) return;
    const onDown = (e) => {
      if (pickerRef.current && !pickerRef.current.contains(e.target)) setPickerOpen(false);
    };
    const onKey = (e) => { if (e.key === 'Escape') setPickerOpen(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [pickerOpen]);

  const unscoredCount = records.filter((r) => typeof r.score !== 'number').length;
  const favCount = records.filter((r) => r.favorite).length;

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
          <select value=${String(chosenCols ?? cols)} onChange=${(e) => setCols(Number(e.target.value))}>
            ${[2, 3, 4, 5, 6, 7, 8].map((n) => html`<option value=${n}>${n} 张</option>`)}
          </select>
        </div>

        <button class="btn ghost small"
          onClick=${() => {
            setFilters({ sort: 'new', status: 'all', lora: '', loraSet: [], minWeight: '' });
            setPickerQ('');
            setPickerOpen(false);
          }}>
          重置
        </button>

        ${!multiMode
          ? html`<button class="btn ghost small multi-btn"
                         title="开启多选，可批量勾选删除图片"
                         disabled=${list.length === 0}
                         onClick=${() => setMultiMode(true)}>
                   多选
                 </button>`
          : html`
              <button class="btn ghost small" onClick=${toggleAllShown} disabled=${list.length === 0}>
                ${allShownSelected ? '取消全选' : `全选 (${list.length})`}
              </button>
              <button class="btn small danger-btn"
                      disabled=${selIds.length === 0 || deleting}
                      onClick=${doBatchDelete}>
                ${deleting ? '删除中…' : `删除 (${selIds.length})`}
              </button>
              <button class="btn ghost small" onClick=${exitMulti} disabled=${deleting}>
                取消
              </button>
            `}
      </div>

      ${list.length === 0
        ? html`<div class="empty">没有符合条件的记录</div>`
        : html`<div class="grid" data-cols=${cols} style=${{ '--cols': cols }}>
            ${list.map((r) => html`<${GalleryCard}
              key=${r.id}
              record=${r}
              onOpen=${onOpen}
              onSavePreset=${onSavePreset}
              multiMode=${multiMode}
              selected=${selSet.has(r.id)}
              onToggleSelect=${toggleSelect}
            />`)}
          </div>`}
    </section>
  `;
}

/* ------------------------------------------------------------------ */
/* 排行（右侧固定）                                                     */
/* ------------------------------------------------------------------ */

function RankingPanel({
  stats,
  loras,
  previews,
  previewBusy,
  batchRunning,
  settings,
  onToggle,
  onBulk,
  onEnableTop,
  onPreview,
  onShowTip,
  onHideTip,
  onMakeMissing,
  onRange,
  onRangeReset,
  onBias,
  onPin,
  onClearPins,
  onPinCombo,
  onSearchCombo,
  onClearPinnedOnly,
  onSetPinnedOnly,
  collapsed,
  onToggleCollapse,
}) {
  const [search, setSearch] = useState('');
  const [topN, setTopN] = useState('');
  const [editName, setEditName] = useState(null);
  const [rMin, setRMin] = useState('');
  const [rMax, setRMax] = useState('');
  const [biasName, setBiasName] = useState(null);
  const [biasVal, setBiasVal] = useState('');
  const [comboSize, setComboSize] = useState(3);
  const [comboMinN, setComboMinN] = useState(2);
  const [comboData, setComboData] = useState(null);
  const [viewTab, setViewTab] = useState('single');
  const [openCombo, setOpenCombo] = useState(null);   // 展开的 combo key
  // 是否再加随机：统一由设置里的 pinnedOnly 决定（见上方固定区开关）

  const enabledMap = useMemo(() => {
    const m = new Map();
    for (const l of loras) m.set(l.name, l.enabled !== false);
    return m;
  }, [loras]);

  const enabledCount = loras.filter((l) => l.enabled !== false).length;

  const loraMap = useMemo(() => {
    const m = new Map();
    for (const l of loras) m.set(l.name, l);
    return m;
  }, [loras]);

  const pinnedList = useMemo(() => loras.filter((l) => l.pinned === true), [loras]);

  const hideTip = () => onHideTip && onHideTip();

  useEffect(() => {
    if (viewTab !== 'combo') return;
    let alive = true;
    api(`/api/combos?size=${comboSize}&minN=${comboMinN}&limit=30`)
      .then((r) => { if (alive) setComboData(r); })
      .catch((e) => { if (alive) setComboData({ error: e.message, combos: [] }); });
    return () => { alive = false; };
  }, [viewTab, comboSize, comboMinN]);

  const rows = stats.filter(
    (s) => !search || s.name.toLowerCase().includes(search.toLowerCase())
  );

  const maxAvg = 5;
  const missing = rows.filter((s) => !previews?.[s.name]).length;

  return html`
    <aside class=${'panel ranking' + (collapsed ? ' collapsed' : '')}>
      <div class="ranking-head">
        <h2>${collapsed ? '固定 LoRA' : viewTab === 'combo' ? '组合排行' : 'LoRA 排行'}</h2>
        <span class="pool-info">
          ${collapsed
            ? html`${pinnedList.length} 个固定`
            : html`${previewBusy.length ? html`预览中 ${previewBusy.length} · ` : ''}池 ${enabledCount}/${loras.length}`}
        </span>
        <button class="fold-btn" title=${collapsed ? '展开完整排行' : '折叠成只显示固定 LoRA'}
                onClick=${onToggleCollapse}>${collapsed ? '▸' : '▾'}</button>
      </div>

      <div class="pin-dock">
        <div class="pin-head">
          <h3>固定 LoRA <span class="pin-count">${pinnedList.length}</span></h3>
          <button class="btn ghost small" onClick=${onClearPins} disabled=${!pinnedList.length}>全部取消</button>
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
          <input type="checkbox" checked=${!!settings?.pinnedOnly}
                 disabled=${!pinnedList.length}
                 onChange=${(e) => onSetPinnedOnly(e.target.checked)} />
          只跑固定的，不加随机
        </label>

        ${pinnedList.length
          ? (settings?.pinnedOnly
              ? html`<p class="pin-tip only">当前：<b>只跑这几个</b>，共 ${pinnedList.length} 个</p>`
              : html`<p class="pin-tip">额外再随机抽 ${settings?.countMin ?? 2}~${settings?.countMax ?? 4} 个，合计 ${(settings?.countMin ?? 2) + pinnedList.length}~${(settings?.countMax ?? 4) + pinnedList.length} 个</p>`)
          : ''}
      </div>

      <div class="view-tabs">
        <button class=${'view-tab ' + (viewTab === 'single' ? 'on' : '')}
                onClick=${() => setViewTab('single')}>单个</button>
        <button class=${'view-tab ' + (viewTab === 'combo' ? 'on' : '')}
                onClick=${() => setViewTab('combo')}>组合</button>
      </div>

      ${viewTab === 'single' && html`      <div class="ranking-tools">
        <input type="text" placeholder="搜索名称…" value=${search}
               onInput=${(e) => setSearch(e.target.value)} />
        <div class="mini-row">
          <button class="btn ghost small" onClick=${() => onBulk(true)}>全启用</button>
          <button class="btn ghost small" onClick=${() => onBulk(false)}>全禁用</button>
        </div>
        <div class="mini-row">
          <input type="number" min="1" max="200" placeholder="只启用前 N 名" value=${topN}
                 onInput=${(e) => setTopN(e.target.value)} />
          <button class="btn ghost small" onClick=${() => onEnableTop(Number(topN))}>应用</button>
        </div>
        <div class="mini-row">
          <button class="btn ghost small" onClick=${onMakeMissing} disabled=${batchRunning}>
            ${batchRunning ? '批量生成中…' : `补齐缺失预览图${missing ? ` (${missing})` : ''}`}
          </button>
        </div>
      </div>

      <div class="ranking-list">
        ${rows.map((s, i) => {
          const on = enabledMap.get(s.name) !== false;
          const prev = previews?.[s.name];
          const busy = previewBusy.includes(s.name);
          const barW = Math.max(2, (s.weightedAvg / maxAvg) * 48);
          const meta = loraMap.get(s.name);
          const custom =
            meta && (meta.weightMin !== undefined || meta.weightMax !== undefined);
          const lo = meta?.weightMin ?? settings?.weightMin ?? 0.3;
          const hi = meta?.weightMax ?? settings?.weightMax ?? 1;
          const editing = editName === s.name;
          const thumbSrc = prev
            ? (prev.thumb || (prev.image?.startsWith('/images/preview-sync-')
                ? '/images/thumbs/' + prev.image.slice('/images/'.length).replace(/\.[^.]+$/, '.jpg')
                : prev.image))
            : '';
          return html`
            <div class="rank-item rank-card ${on ? '' : 'off'} ${editing ? 'editing' : ''}">
              <div class="rank-row-wrap">
                <div class="rank-thumb ${thumbSrc ? 'has' : 'empty'}"
                     title=${thumbSrc ? '悬停查看大图 / 点击重新生成' : '无预览图，点击生成'}
                     onMouseEnter=${(e) => !editing && thumbSrc && onShowTip(s.name, e)}
                     onMouseLeave=${onHideTip}
                     onClick=${(e) => {
                       e.stopPropagation();
                       if (!busy) onPreview(s.name);
                     }}>
                  ${busy
                    ? html`<span class="spinner"></span>`
                    : thumbSrc
                      ? html`<img src=${thumbSrc} alt=${s.name} loading="lazy" decoding="async" />`
                      : html`<span class="thumb-miss">无图</span>`}
                </div>
                <div class="rank-main">
                  <div class="rank-row ${on ? '' : 'off'}"
                       title=${on ? '点击移出随机池' : '点击加入随机池'}
                       onClick=${() => onToggle(s.name, !on)}>
                    <div class="rank-title-line">
                      <span class="rank-idx">${i + 1}</span>
                      <span class="rank-name" title=${s.name}>${s.name}</span>
                    </div>
                    <div class="rank-meta-line">
                      <em class=${'range-chip ' + (custom ? 'custom' : '')}
                          title="这个 LoRA 单独使用的权重区间">${lo}~${hi}</em>
                      <span class="rank-score">
                        <span class="score-bar" style=${{ width: barW + 'px' }}></span>${fmt(s.weightedAvg)}
                      </span>
                      <span class="rank-n">n=${s.n}</span>
                    </div>
                  </div>
                  <div class="rank-actions">
                    <button class="prev-btn ${meta?.pinned ? 'has pinned' : ''}" title=${meta?.pinned ? '已固定，点一下取消' : '固定：必进结果，不进随机池'}
                            onClick=${(e) => {
                              e.stopPropagation();
                              hideTip();
                              onPin(s.name, !meta?.pinned);
                            }}>📌</button>
                    <button class="prev-btn ${meta?.bias ? 'has' : ''}" title="手动偏好倍率（手动加权模式下生效）"
                            onClick=${(e) => {
                              e.stopPropagation();
                              hideTip();
                              if (biasName === s.name) return setBiasName(null);
                              setBiasName(s.name);
                              setBiasVal(String(meta?.bias ?? ''));
                            }}>⚖</button>
                    <button class="prev-btn ${custom ? 'has' : ''}" title="单独设置权重区间"
                            onClick=${(e) => {
                              e.stopPropagation();
                              hideTip();
                              if (editing) return setEditName(null);
                              setEditName(s.name);
                              setRMin(String(meta?.weightMin ?? ''));
                              setRMax(String(meta?.weightMax ?? ''));
                            }}>⇅</button>
                    <button class="prev-btn ${prev ? 'has' : ''}" disabled=${busy}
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
              ${biasName === s.name &&
              html`<div class="range-editor" onClick=${(e) => e.stopPropagation()}>
                <span class="range-label">偏好倍率</span>
                <input type="number" min="0.1" max="10" step="0.1" value=${biasVal}
                       placeholder="1"
                       onInput=${(e) => setBiasVal(e.target.value)} />
                <button class="btn ghost small"
                        onClick=${() => {
                          onBias(s.name, biasVal === '' ? null : Number(biasVal));
                          setBiasName(null);
                        }}>保存</button>
                <button class="btn ghost small"
                        title="清空，回到 1 倍"
                        onClick=${() => {
                          onBias(s.name, null);
                          setBiasName(null);
                        }}>复位</button>
              </div>`}
              ${editing &&
              html`<div class="range-editor" onClick=${(e) => e.stopPropagation()}>
                <span class="range-label">权重下限</span>
                <input type="number" min="0" max="2" step="0.05" value=${rMin}
                       placeholder=${String(settings?.weightMin ?? '')}
                       onInput=${(e) => setRMin(e.target.value)} />
                <span class="range-label">上限</span>
                <input type="number" min="0" max="2" step="0.05" value=${rMax}
                       placeholder=${String(settings?.weightMax ?? '')}
                       onInput=${(e) => setRMax(e.target.value)} />
                <button class="btn ghost small"
                        onClick=${() => {
                          onRange(s.name, rMin === '' ? null : Number(rMin), rMax === '' ? null : Number(rMax));
                          setEditName(null);
                        }}>保存</button>
                <button class="btn ghost small"
                        title="清空，恢复跟随全局"
                        onClick=${() => {
                          onRange(s.name, null, null);
                          setEditName(null);
                        }}>跟随全局</button>
              </div>`}
            </div>
          `;
        })}
      </div>

      <p class="ranking-tip">
        点击行 = 加入/移出随机池 · ⇅ 单独设权重区间 · ⚖ 偏好倍率 · 悬停看预览 · ▣ 生成预览（缺失 ${missing}）
      </p>
      <div class="mini-row">
        <button class="btn ghost small" onClick=${onRangeReset}>全部跟随全局权重</button>
      </div>
      `}

      ${viewTab === 'combo' && html`<div class="combo-block">
          <div class="mini-row">
            <label class="combo-label">件数</label>
            <select value=${comboSize} onChange=${(e) => setComboSize(Number(e.target.value))}>
              <option value="2">2 件</option>
              <option value="3">3 件</option>
              <option value="4">4 件</option>
            </select>
            <label class="combo-label">样本≥</label>
            <input type="number" min="1" max="50" step="1" value=${comboMinN}
                   onInput=${(e) => setComboMinN(Number(e.target.value) || 1)} />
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
                    const lo = meta?.weightMin ?? settings?.weightMin ?? 0.3;
                    const hi = meta?.weightMax ?? settings?.weightMax ?? 1;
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
                      <span class="combo-n">n=${c.n}${c.best >= 5 ? ' ★' : ''}</span>
                      <span class="combo-toggle">${opened ? '▾' : '▸'}</span>
                    </div>

                    ${opened && html`<div class="combo-edit" onClick=${(e) => e.stopPropagation()}>
                      <div class="combo-wrows">
                        ${c.names.map((n) => html`
                          <div class="combo-wrow">
                            <span class="combo-wname" title=${n}>${n}</span>
                            <span class="combo-wrange" title="固定后按这个区间自己抽权重">${rangeOf(n)}</span>
                          </div>
                        `)}
                      </div>

                      <p class="combo-hint">
                        ${settings?.pinnedOnly
                          ? '当前：只跑这组，不加随机（开关在右上「固定 LoRA」）'
                          : `当前：固定这组后还会再随机抽 ${settings?.countMin ?? 2}~${settings?.countMax ?? 4} 个（开关在右上「固定 LoRA」）`}
                      </p>

                      <div class="combo-actions">
                        <button class="btn ghost small"
                                onClick=${() => onPinCombo(c.names, true, !settings?.pinnedOnly)}>
                          一键固定本组
                        </button>
                        <button class="btn ghost small"
                                title="只固定本组，不加任何随机 LoRA，直接跑一张"
                                onClick=${() => onPinCombo(c.names, true, false, true)}>
                          只跑这组
                        </button>
                        <button class="btn ghost small"
                                title="在图库里筛出同时包含这几个 LoRA 的图"
                                onClick=${() => onSearchCombo(c.names)}>
                          搜这组图
                        </button>
                      </div>
                    </div>`}
                  </div>`;
                })}
              </div>`}

          <p class="combo-tip">
            均分已按全局 ${fmt(comboData?.globalAvg ?? 0)} 收缩 · 样本多的更靠前 · ★ = 出过满分 ·
            只读统计，不参与抽卡
          </p>
        </div>`}
    </aside>
  `;
}

/* ------------------------------------------------------------------ */
/* 详情弹窗                                                            */
/* ------------------------------------------------------------------ */

function SavePresetModal({ draft, onClose, onToast }) {
  const rec = draft?.record;
  const loras = Array.isArray(draft?.loras) ? draft.loras : [];
  const [name, setName] = useState(rec ? `轮盘画风-${rec.id}` : '');
  const [desc, setDesc] = useState(rec ? `来自 LoRA 轮盘 #${rec.id}` : '');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const submit = async (e) => {
    if (e) e.preventDefault();
    const nm = name.trim();
    if (!nm) return onToast('请输入画风预设名称', 'err');
    if (saving) return;
    setSaving(true);
    try {
      const res = await api('/api/save-preset', {
        method: 'POST',
        body: { name: nm, desc: desc.trim(), recordId: rec?.id, loras },
      });
      if (!res.ok) throw Error(res.error || '未收到保存确认');
      onToast(
        `已${res.replaced ? '更新' : '保存'}画风预设「${res.name}」（${res.count} 条 LoRA${res.coverCopied ? ' · 已存封面' : ''}）`,
        'ok'
      );
      onClose();
    } catch (err) {
      onToast('保存预设失败：' + err.message, 'err');
    } finally {
      setSaving(false);
    }
  };

  return html`
    <div class="modal-backdrop preset-modal-backdrop" onClick=${onClose}>
      <form class="inst-modal preset-save-modal" onClick=${(e) => e.stopPropagation()} onSubmit=${submit}>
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
                <span>共 ${loras.length} 条 LoRA（保留权重并自动设为封面）</span>
              </div>
            </div>
          `}
          <label class="preset-field">
            <span>预设名称（自定义）</span>
            <input type="text" value=${name} autofocus
                   placeholder="例如：晚霞薄涂、冷白写实..."
                   onInput=${(e) => setName(e.target.value)} />
          </label>
          <label class="preset-field">
            <span>备注（可选）</span>
            <input type="text" value=${desc}
                   placeholder="可填写适用底模或画风说明"
                   onInput=${(e) => setDesc(e.target.value)} />
          </label>
          <div class="preset-chain-preview">
            ${loras.map((l) => html`
              <span class="preset-chain-chip">${l.name} <b>${l.weight}</b></span>
            `)}
          </div>
          <div class="preset-save-foot">
            <span class="preset-hint">保存后可在「LoRA」/「构图工坊」的画风预设中直接使用</span>
            <div class="preset-foot-btns">
              <button type="button" class="btn ghost small" onClick=${onClose}>取消</button>
              <button type="submit" class="btn small" disabled=${saving || !name.trim() || !loras.length}>
                ${saving ? '保存中…' : '保存预设'}
              </button>
            </div>
          </div>
        </div>
      </form>
    </div>
  `;
}

function InstancesModal({ onClose, onSaved, onToast }) {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState('');
  const testVersion = useRef(0);
  const [results, setResults] = useState({});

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
      setResults(r => ({ ...r, [i]: null }));
    }
    setRows((list) => list.map((it, idx) => (idx === i ? { ...it, [key]: v } : it)));
  };

  const addRow = () => {
    setRows((list) => [...list, { id: '', name: '', url: '' }]);
  };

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
      const res = await api('/api/instances/replace', {
        method: 'POST',
        body: { list: rows },
      });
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
          <button class="close-btn" onClick=${() => onClose?.()}>×</button>
        </div>

        ${loading
          ? html`<div class="empty">读取中…</div>`
          : html`<div class="inst-rows">
              ${rows.map((row, i) => {
                const key = String(i);
                const r = results[key];
                return html`<div class="inst-edit-row" key=${i}>
                  <input
                    class="inst-name-input"
                    type="text"
                    placeholder="名称，例如 云端"
                    value=${row.name}
                    onInput=${setField(i, 'name')}
                  />
                  <input
                    class="inst-url-input"
                    type="text"
                    spellcheck="false"
                    placeholder="http://127.0.0.1:8188"
                    value=${row.url}
                    onInput=${setField(i, 'url')}
                  />
                  <button class="btn ghost small" onClick=${() => testRow(i)} disabled=${!!testing}>
                    ${testing === key ? '测试中…' : '测'}
                  </button>
                  <button
                    class="btn ghost small danger"
                    onClick=${() => delRow(i)}
                    disabled=${rows.length <= 1}
                    title=${rows.length <= 1 ? '至少留一条' : '删掉这条'}
                  >删</button>
                  <div class="inst-row-result ${r ? (r.ok ? 'ok' : 'bad') : ''}">
                    ${!r
                      ? ''
                      : r.ok
                      ? `${r.ms}ms · ComfyUI ${r.version || '?'}` +
                        (r.models?.length ? ` · 底模 ${r.models.length} 个` : '')
                      : r.error}
                  </div>
                </div>`;
              })}
            </div>`}

        <div class="inst-modal-foot">
          <button class="btn ghost small" onClick=${addRow}>+ 加一条</button>
          <div class="spacer"></div>
          <button class="btn ghost small" onClick=${() => onClose?.()}>取消</button>
          <button class="btn small" onClick=${save} disabled=${saving || loading}>
            ${saving ? '保存中…' : '保存'}
          </button>
        </div>
      </div>
    </div>
  `;
}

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
}) {
  const [items, setItems] = useState(record.loras || []);
  const [addName, setAddName] = useState('');
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);
  const [rerolling, setRerolling] = useState('');
  const [promptText, setPromptText] = useState(record.prompt || '');
  const [promptLoading, setPromptLoading] = useState(!record.prompt);

  useEffect(() => setItems(record.loras || []), [record.id]);

  // 正面提示词：记录里有就直接用，没有让后端去 ComfyUI 历史里反查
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

  const copyPrompt = async () => {
    if (!promptText) return;
    const ok = await copyText(promptText);
    if (!ok) window.prompt('自动复制失败，请手动复制：', promptText);
  };

  // 键盘左右翻页：只在弹窗打开时挂，输入框里打字不拦截
  useEffect(() => {
    const onKey = (e) => {
      const t = e.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      if (e.key === 'ArrowLeft') { e.preventDefault(); if (hasPrev) onPrev(); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); if (hasNext) onNext(); }
      else if (e.key === 'Escape') { e.preventDefault(); onClose(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [hasPrev, hasNext, onPrev, onNext, onClose]);

  const doReroll = async (mode) => {
    if (rerolling) return;
    setRerolling(mode);
    try {
      const rec = await onReroll(record.id, mode);
      await onRefresh();
      onOpenNew(rec.id);
    } catch (e) {
      onToast(e.message, 'err');
    } finally {
      setRerolling('');
    }
  };

  const copyLoras = async () => {
    const text = formatLoraWLr(items);
    const ok = await copyText(text);
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } else {
      // 剪贴板被浏览器拦住时，弹出来让用户手动复制
      window.prompt('自动复制失败，请手动复制：', text);
    }
  };

  const commit = async (next) => {
    setItems(next);
    setSaving(true);
    try {
      await onLorasChange(record.id, next);
    } finally {
      setSaving(false);
    }
  };

  const changeWeight = (name, value) => {
    const next = items.map((l) =>
      l.name === name ? { ...l, weight: Number(value) || 0 } : l
    );
    setItems(next);
  };

  const removeLora = (name) => commit(items.filter((l) => l.name !== name));

  const addLora = () => {
    if (!addName) return;
    if (items.some((l) => l.name === addName)) return;
    commit([...items, { name: addName, weight: 0.6 }]);
    setAddName('');
  };

  const available = loras.filter((l) => !items.some((x) => x.name === l.name));
  const scored = typeof record.score === 'number';

  return html`
    <div class="modal-backdrop" onClick=${onClose}>
      <div class="modal" onClick=${(e) => e.stopPropagation()}>
        <div class="modal-left">
          <button class="nav-btn nav-prev" disabled=${!hasPrev}
                  title="上一张（←）" onClick=${() => hasPrev && onPrev()}>‹</button>
          <img src=${record.image} alt=${'#' + record.id} />
          <button class="nav-btn nav-next" disabled=${!hasNext}
                  title="下一张（→）" onClick=${() => hasNext && onNext()}>›</button>
          ${total > 1 && html`<span class="nav-count">${index + 1} / ${total}</span>`}
        </div>

        <div class="modal-right">
          <header class="modal-head">
            <div>
              <h3>记录 #${record.id}</h3>
              <span class="modal-time">${fmtTime(record.createdAt)}</span>
            </div>
            <div class="modal-head-actions">
              <button class="fav-btn ${record.favorite ? 'on' : ''}"
                      title=${record.favorite ? '取消收藏' : '收藏这张'}
                      onClick=${() => onFavorite(record.id, !record.favorite)}>
                ${record.favorite ? '★' : '☆'}
              </button>
              <button class="close-btn" onClick=${onClose} title="关闭">×</button>
            </div>
          </header>

          <div class="modal-section">
            <label class="section-label">评分</label>
            <div class="score-row">
              ${SCORE_STEPS.map(
                (s) => html`
                  <button class="score-btn ${record.score === s ? 'active' : ''}"
                          onClick=${() => onScore(record.id, s)}>${s}</button>
                `
              )}
              <button class="score-btn clear" onClick=${() => onScore(record.id, null)}>清除</button>
              <span class="cur-score">${scored ? record.score + ' 分' : '未打分'}</span>
            </div>
          </div>

          <div class="modal-section">
            <label class="section-label">
              LoRA 与权重
              ${saving ? html`<span class="saving">保存中…</span>` : ''}
              <button class="copy-btn ${copied ? 'done' : ''}" onClick=${copyLoras}
                      title="复制为 WeiLin 格式 <wlr:名称:权重:1:1>，逗号分隔">
                ${copied ? '✓ 已复制' : '复制 lora 串'}
              </button>
              <button class="copy-btn preset-save-btn"
                      onClick=${() => onSavePreset && onSavePreset({ record, loras: items })}
                      title="把当前这张图的 LoRA 串保存到画风预设库（可自定义命名）">
                存为预设
              </button>
            </label>
            <div class="lora-edit-list">
              ${items.map(
                (l) => html`
                  <div class="lora-edit-row" key=${l.name}
                       onMouseEnter=${(e) => onShowTip(l.name, e)}
                       onMouseLeave=${onHideTip}>
                    <span class="lora-edit-name" title=${l.name}>
                      ${previews?.[l.name] ? html`<i class="has-prev" title="有预览图">●</i>` : null}
                      ${l.name}
                    </span>
                    <input type="number" min="0" max="3" step="0.1" value=${l.weight}
                           onChange=${(e) => commit(items.map((x) =>
                             x.name === l.name ? { ...x, weight: Number(e.target.value) || 0 } : x))}
                           onInput=${(e) => changeWeight(l.name, e.target.value)} />
                    <button class="del-btn" onClick=${() => removeLora(l.name)} title="移除">×</button>
                  </div>
                `
              )}
            </div>

            <div class="add-lora-row">
              <select value=${addName} onChange=${(e) => setAddName(e.target.value)}>
                <option value="">+ 添加 LoRA…</option>
                ${available.map((l) => html`<option value=${l.name}>${l.name}</option>`)}
              </select>
              <button class="btn ghost small" onClick=${addLora} disabled=${!addName}>添加</button>
            </div>
          </div>

          <div class="modal-section">
            <label class="section-label">参数</label>
            <div class="meta-grid">
              <span>seed</span><b>${record.seed ?? '—'}</b>
              <span>steps</span><b>${record.steps ?? '—'}</b>
              <span>cfg</span><b>${record.cfg ?? '—'}</b>
              <span>尺寸</span><b>${record.width ? record.width + '×' + record.height : '—'}</b>
              <span>耗时</span><b>${record.elapsedMs ? Math.round(record.elapsedMs / 1000) + 's' : '—'}</b>
              <span>底模</span><b class="ellipsis">${record.model || '—'}</b>
            </div>
          </div>

          ${record.note && html`<div class="modal-note">${record.note}</div>`}

          <div class="modal-section prompt-sec">
            <label class="section-label">
              正面提示词
              ${promptLoading && html`<span class="saving">读取中…</span>`}
              ${!promptLoading && promptText && html`<button class="copy-btn" onClick=${copyPrompt}>复制提示词</button>`}
            </label>
            ${promptLoading
              ? html`<p class="prompt-empty">读取中…</p>`
              : promptText
                ? html`<pre class="prompt-text">${promptText}</pre>`
                : html`<p class="prompt-empty">这张图的提示词找不到了（记录里没存，ComfyUI 历史也可能清了）</p>`}
          </div>

          <div class="modal-section reroll-sec">
            <label class="section-label">换个种子再跑一张
              ${rerolling && html`<span class="saving">生成中…</span>`}
            </label>
            <p class="reroll-hint">
              LoRA 串、权重、尺寸、步数、cfg、底模都照这张图来，只换种子
            </p>
            <div class="reroll-actions">
              <button class="btn ghost small" disabled=${!!rerolling}
                      title="用这张图生成时的提示词"
                      onClick=${() => doReroll('record')}>以原提示词生成</button>
              <button class="btn ghost small" disabled=${!!rerolling}
                      title="用左侧设置里现在填的提示词"
                      onClick=${() => doReroll('current')}>以当前提示词生成</button>
            </div>
          </div>

          <div class="modal-foot">
            <button class="btn ghost danger" onClick=${() => onDelete(record.id)}>删除这条记录</button>
          </div>
        </div>
      </div>
    </div>
  `;
}

/* ------------------------------------------------------------------ */
/* App                                                                 */
/* ------------------------------------------------------------------ */

function parseHashId() {
  const m = location.hash.match(/^#r(\d+)$/);
  return m ? Number(m[1]) : null;
}

function App() {
  const [data, setData] = useState(null);
  const [toast, setToast] = useState(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState('');
  const [openId, setOpenId] = useState(parseHashId);
  const [preview, setPreview] = useState('');
  const [filters, setFilters] = useState({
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
  const [probeMap, setProbeMap] = useState({});
  const [tip, setTip] = useState(null);
  const [previewBusy, setPreviewBusy] = useState([]);
  const [batchRunning, setBatchRunning] = useState(false);
  const [cols, setColsState] = useState(() => {
    try {
      const v = Number(localStorage.getItem('gallery.cols'));
      return v >= 2 && v <= 8 ? v : 4;
    } catch { return 4; }
  });
  // 窄屏时按断点自动降列，用户设的列数仍留在大屏上
  const [vw, setVw] = useState(() => (typeof window === 'undefined' ? 1600 : window.innerWidth));
  useEffect(() => {
    const onResize = () => setVw(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const effCols = useMemo(() => {
    if (vw <= 780) return Math.min(cols, 2);
    if (vw <= 1100) return Math.min(cols, 3);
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
    toastTimer.current = setTimeout(() => setToast(null), kind === 'err' ? 6000 : 2600);
  }, []);

  const refresh = useCallback(async () => {
    const d = await api('/api/state');
    setData(d);
    return d;
  }, []);

  useEffect(() => {
    refresh()
      .then(() => reloadModels())
      .catch((e) => showToast('加载失败: ' + e.message, 'err'));
    // 只在首屏读一次；后面靠「读底模」按钮或切实例刷新
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refresh]);

  useEffect(() => {
    let busy = false, stopped = false;
    const stop = () => { stopped = true; clearInterval(t); };
    const expired = ev => {
      if (ev.source === window.parent && ev.data?.type === 'seraph-auth-expired') stop();
    };
    const check = async () => {
      if (busy || stopped) return;
      busy = true;
      try {
        const h = await api('/api/health');
        if (!stopped) setHealth(h);
      } catch {
        if (!stopped) setHealth({ ok: false });
      } finally { busy = false; }
    };
    const t = setInterval(check, 30000);
    window.addEventListener('message', expired);
    check();
    return () => { stop(); window.removeEventListener('message', expired); };
  }, []);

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

  const switchInstance = useCallback(
    async (id) => {
      const prev = data?.activeInstance;
      try {
        const res = await api('/api/instances/active', { method: 'POST', body: { id } });
        setData((d) => ({ ...d, activeInstance: res.active, comfy: res.instance }));
        showToast(`切到「${res.instance?.name || id}」了`, 'ok');
        // 换个实例就把健康状态重新探一次
        const h = await api('/api/health').catch(() => ({ ok: false }));
        setHealth(h);
        // 换了实例，底模清单也得重新读
        const m = await api('/api/models').catch(() => null);
        if (m) setModelsState(m);
      } catch (e) {
        setData((d) => ({ ...d, activeInstance: prev }));
        showToast(e.message, 'err');
      }
    },
    [data?.activeInstance, showToast]
  );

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

  const saveSettings = useCallback(
    async (form) => {
      try {
        const res = await api('/api/settings', { method: 'POST', body: form });
        setData((d) => ({ ...d, settings: res.settings }));
        showToast('设置已保存', 'ok');
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const drawPreview = useCallback(
    async (form) => {
      try {
        await api('/api/settings', { method: 'POST', body: form });
        const res = await api('/api/draw', { method: 'POST' });
        setPreview(
          res.loras.map((l) => `${l.name} → ${l.weight}`).join('\n') +
            '\n\n' +
            res.loraData
        );
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const generate = useCallback(
    async (form, batch) => {
      if (busy) return;
      const enabled = (data?.loras || []).filter((l) => l.enabled !== false);
      const pinnedAny = (data?.loras || []).some((l) => l.pinned === true);
      if (!enabled.length && !(form?.pinnedOnly && pinnedAny))
        return showToast('随机池是空的，先点右侧排行里的行加入', 'err');

      setBusy(true);
      try {
        await api('/api/settings', { method: 'POST', body: form });
        for (let i = 0; i < batch; i++) {
          setProgress(`${i + 1}/${batch}`);
          const res = await api('/api/generate', { method: 'POST', body: { count: 1 } });
          if (res.errors?.length) throw new Error(res.errors[0]);
          if (res.created?.length) {
            setData((d) => ({
              ...d,
              records: [...d.records, ...res.created],
              stats: res.stats,
            }));
          }
        }
        setData((d) => ({ ...d }));
        showToast('生成完成', 'ok');
      } catch (e) {
        showToast('生成失败: ' + e.message, 'err');
      } finally {
        setBusy(false);
        setProgress('');
        refresh().catch(() => {});
      }
    },
    [busy, data, showToast, refresh]
  );

  const score = useCallback(
    async (id, value) => {
      try {
        const res = await api(`/api/records/${id}/score`, {
          method: 'POST',
          body: { score: value },
        });
        setData((d) => ({
          ...d,
          records: d.records.map((r) => (r.id === id ? res.record : r)),
          stats: res.stats,
        }));
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const changeLoras = useCallback(
    async (id, loras) => {
      try {
        const res = await api(`/api/records/${id}/loras`, {
          method: 'POST',
          body: { loras },
        });
        setData((d) => ({
          ...d,
          records: d.records.map((r) => (r.id === id ? res.record : r)),
          stats: res.stats,
        }));
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const favorite = useCallback(
    async (id, value) => {
      try {
        const res = await api(`/api/records/${id}/favorite`, {
          method: 'POST',
          body: { favorite: value },
        });
        setData((d) => ({
          ...d,
          records: d.records.map((r) => (r.id === id ? res.record : r)),
        }));
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const deleteRecord = useCallback(
    async (id) => {
      if (!confirm(`确定删除记录 #${id}？`)) return;
      try {
        const res = await api(`/api/records/${id}`, { method: 'DELETE' });
        setData((d) => ({
          ...d,
          records: d.records.filter((r) => r.id !== id),
          stats: res.stats,
        }));
        openRecordById(null);
        showToast('已删除', 'ok');
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const deleteManyRecords = useCallback(
    async (ids) => {
      const list = Array.isArray(ids) ? [...new Set(ids)] : [];
      if (!list.length) return false;
      if (!confirm(`确定批量删除选中的 ${list.length} 条记录？删除后无法恢复。`)) return false;
      let okCount = 0;
      let lastStats = null;
      const deletedSet = new Set();
      for (const id of list) {
        try {
          const res = await api(`/api/records/${id}`, { method: 'DELETE' });
          deletedSet.add(id);
          if (res && res.stats) lastStats = res.stats;
          okCount++;
        } catch (e) {
          showToast(`删除 #${id} 失败: ${e.message}`, 'err');
        }
      }
      if (deletedSet.size) {
        setData((d) => ({
          ...d,
          records: d.records.filter((r) => !deletedSet.has(r.id)),
          stats: lastStats || d.stats,
        }));
        if (deletedSet.has(openId)) openRecordById(null);
        showToast(`已删除 ${okCount} 张图片`, 'ok');
      }
      return okCount > 0;
    },
    [showToast, openId]
  );

  const toggleLora = useCallback(
    async (name, enabled) => {
      setData((d) => ({
        ...d,
        loras: d.loras.map((l) => (l.name === name ? { ...l, enabled } : l)),
      }));
      try {
        await api('/api/loras/toggle', { method: 'POST', body: { name, enabled } });
      } catch (e) {
        showToast(e.message, 'err');
        refresh().catch(() => {});
      }
    },
    [showToast, refresh]
  );

  const bulk = useCallback(
    async (enabled) => {
      try {
        const res = await api('/api/loras/enable-all', { method: 'POST', body: { enabled } });
        setData((d) => ({ ...d, loras: res.loras }));
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const setRange = useCallback(
    async (name, weightMin, weightMax) => {
      setData((d) => ({
        ...d,
        loras: d.loras.map((l) =>
          l.name === name
            ? { ...l, weightMin: weightMin ?? undefined, weightMax: weightMax ?? undefined }
            : l
        ),
      }));
      try {
        const res = await api('/api/loras/range', {
          method: 'POST',
          body: { name, weightMin, weightMax },
        });
        setData((d) => ({
          ...d,
          loras: d.loras.map((l) => (l.name === name ? res.lora : l)),
        }));
        showToast(
          weightMin === null && weightMax === null
            ? '已恢复跟随全局权重'
            : `权重区间：${res.lora.weightMin ?? '全局'} ~ ${res.lora.weightMax ?? '全局'}`,
          'ok'
        );
      } catch (e) {
        showToast(e.message, 'err');
        refresh().catch(() => {});
      }
    },
    [showToast, refresh]
  );

  const setBias = useCallback(
    async (name, bias) => {
      setData((d) => ({
        ...d,
        loras: d.loras.map((l) =>
          l.name === name ? { ...l, bias: bias ?? undefined } : l
        ),
      }));
      try {
        const res = await api('/api/loras/bias', {
          method: 'POST',
          body: { name, bias },
        });
        setData((d) => ({
          ...d,
          loras: d.loras.map((l) => (l.name === name ? res.lora : l)),
        }));
        showToast(
          bias === null ? '已复位为 1 倍' : `偏好倍率：${res.lora.bias}`,
          'ok'
        );
      } catch (e) {
        showToast(e.message, 'err');
        refresh().catch(() => {});
      }
    },
    [showToast, refresh]
  );

  const pinLora = useCallback(
    async (name, pinned) => {
      setData((d) => ({
        ...d,
        loras: d.loras.map((l) => (l.name === name ? { ...l, pinned: pinned || undefined } : l)),
      }));
      try {
        const res = await api('/api/loras/pin', { method: 'POST', body: { name, pinned } });
        setData((d) => ({
          ...d,
          loras: d.loras.map((l) => (l.name === name ? res.lora : l)),
        }));
        showToast(pinned ? `已固定：${name}` : `已取消固定：${name}`, 'ok');
      } catch (e) {
        showToast(e.message, 'err');
        refresh().catch(() => {});
      }
    },
    [showToast, refresh]
  );

  const pinCombo = useCallback(
    async (names, replace = true, extra = false, runNow = false) => {
      try {
        // 不再传 weights：固定后各 LoRA 按自己保存的权重区间抽
        const res = await api('/api/loras/pin-combo', {
          method: 'POST',
          body: { names, replace },
        });
        setData((d) => ({ ...d, loras: res.loras }));
        // 只跑这组：关掉额外随机；勾了「再加别的」就按设置里的数量抽
        await api('/api/settings', { method: 'POST', body: { pinnedOnly: !extra } });
        setData((d) => ({ ...d, settings: { ...d.settings, pinnedOnly: !extra } }));
        showToast(
          `已固定 ${res.pinned.length} 个${extra ? '（会再加随机）' : '（只跑这组）'}`,
          'ok'
        );
        if (runNow) generate({ ...(data?.settings || {}), pinnedOnly: !extra }, 1);
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [setData, showToast, generate, data]
  );

  const setPinnedOnly = useCallback(async (on) => {
    try {
      await api('/api/settings', { method: 'POST', body: { pinnedOnly: !!on } });
      setData((d) => ({ ...d, settings: { ...d.settings, pinnedOnly: !!on } }));
      showToast(on ? '只跑固定组，不加随机' : '固定组 + 随机', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  // 弹窗里的重跑也走同一条生成队列，避免和抽卡生成抢，同时让左上进度条看得见
  const runReroll = useCallback(
    async (recordId, mode) => {
      if (busy) throw new Error('正在生成中，等这一张跑完再来');
      setBusy(true);
      setProgress('重跑 1/1');
      try {
        const res = await api(`/api/records/${recordId}/reroll`, {
          method: 'POST',
          body: { promptMode: mode },
        });
        setData((d) => ({ ...d, records: [...d.records, res.record] }));
        showToast(`已生成 #${res.record.id}（种子 ${res.record.seed}）`, 'ok');
        return res.record;
      } finally {
        setBusy(false);
        setProgress('');
        refresh().catch(() => {});
      }
    },
    [busy, showToast, refresh]
  );

  const clearPinnedOnly = useCallback(async () => {
    try {
      await api('/api/settings', { method: 'POST', body: { pinnedOnly: false } });
      setData((d) => ({ ...d, settings: { ...d.settings, pinnedOnly: false } }));
      showToast('已恢复：固定项 + 随机', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const searchCombo = useCallback((names) => {
    setFilters((f) => ({ ...f, loraSet: names.slice(), lora: '' }));
    showToast(`已筛选含这 ${names.length} 个 LoRA 的图`, 'ok');
  }, [showToast]);

  const clearPins = useCallback(async () => {
    if (!confirm('取消所有固定项？')) return;
    try {
      await api('/api/loras/pin-clear', { method: 'POST' });
      setData((d) => ({ ...d, loras: d.loras.map((l) => ({ ...l, pinned: undefined })) }));
      showToast('已清空固定项', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const resetRanges = useCallback(async () => {
    if (!confirm('把所有 LoRA 的权重区间清空，全部跟随全局？')) return;
    try {
      const res = await api('/api/loras/range-reset', { method: 'POST' });
      setData((d) => ({ ...d, loras: res.loras }));
      showToast('已全部跟随全局', 'ok');
    } catch (e) {
      showToast(e.message, 'err');
    }
  }, [showToast]);

  const enableTop = useCallback(
    async (limit) => {
      if (!limit) return showToast('请输入 N', 'err');
      try {
        const res = await api('/api/loras/enable-top', { method: 'POST', body: { limit } });
        setData((d) => ({ ...d, loras: res.loras }));
        showToast(`已只启用前 ${limit} 名`, 'ok');
      } catch (e) {
        showToast(e.message, 'err');
      }
    },
    [showToast]
  );

  const syncLoras = useCallback(async () => {
    try {
      const res = await api('/api/loras/sync', { method: 'POST' });
      setData((d) => ({ ...d, loras: res.loras }));
      const srcLabel = res.source === 'menu' ? '（已同步 LoRA 界面）' : res.source === 'local' ? '（本地目录直扫）' : '';
      const pLabel = res.previewsSynced ? ` · 补图 ${res.previewsSynced}` : '';
      showToast(`已同步 ${res.loras.length} 个 LoRA${srcLabel}${pLabel}`, 'ok');
      refresh().catch(() => {});
    } catch (e) {
      showToast('同步失败: ' + e.message, 'err');
    }
  }, [showToast, refresh]);

  const openRecordById = useCallback((id) => {
    // 记录当前滚动位置：直接用 location.hash 赋值会触发锚点滚动，导致回到顶部
    const scrollY = window.scrollY;
    setOpenId(id);
    try {
      const url = id ? `#r${id}` : location.pathname + location.search;
      history.replaceState(null, '', url);
    } catch {
      /* 某些环境不允许改 URL，忽略 */
    }
    window.scrollTo(0, scrollY);
    requestAnimationFrame(() => window.scrollTo(0, scrollY));
  }, []);

  // 大图翻页：列表用同一套筛选口径，翻页顺序与图库里看到的一致
  const navList = useMemo(
    () => (data ? applyFilters(data.records, filters) : []),
    [data, filters]
  );
  const navIdx = openId == null ? -1 : navList.findIndex((r) => r.id === openId);
  const navPrev = navIdx > 0 ? navList[navIdx - 1] : null;
  const navNext = navIdx >= 0 && navIdx < navList.length - 1 ? navList[navIdx + 1] : null;
  const goPrev = useCallback(() => { if (navPrev) openRecordById(navPrev.id); }, [navPrev, openRecordById]);
  const goNext = useCallback(() => { if (navNext) openRecordById(navNext.id); }, [navNext, openRecordById]);


  const showTip = useCallback((name, e) => {
    const r = e.currentTarget.getBoundingClientRect();
    setTip({ name, left: r.left, top: r.top, width: r.width, height: r.height });
  }, []);

  const hideTip = useCallback(() => setTip(null), []);

  const makePreview = useCallback(
    async (name, weight = 1) => {
      // 允许多个预览同时跑：只标记这一个，不阻塞其他
      setPreviewBusy((list) => (list.includes(name) ? list : [...list, name]));
      hideTip();
      try {
        const res = await api(`/api/previews/${encodeURIComponent(name)}`, {
          method: 'POST',
          body: { weight },
        });
        setData((d) => ({
          ...d,
          previews: { ...(d.previews || {}), [name]: res.preview },
        }));
        showToast(`预览图已生成: ${name}`, 'ok');
      } catch (e) {
        showToast(`生成预览失败 (${name}): ` + e.message, 'err');
      } finally {
        setPreviewBusy((list) => list.filter((n) => n !== name));
      }
    },
    [hideTip, showToast]
  );

  const makeMissingPreviews = useCallback(async () => {
    if (batchRunning) return;
    const missing = (data?.stats || [])
      .filter((s) => !data.previews?.[s.name])
      .map((s) => s.name);
    if (!missing.length) return showToast('所有 LoRA 都有预览图了', 'ok');
    const ok = confirm(
      `将依次为 ${missing.length} 个 LoRA 生成预览图，每个约 25-30 秒，总计约 ${Math.ceil(
        (missing.length * 28) / 60
      )} 分钟（排队执行）。期间你仍可以单独点其他行并发生成。继续？`
    );
    if (!ok) return;
    setBatchRunning(true);
    try {
      for (const name of missing) {
        await makePreview(name);
      }
      showToast('预览图批量生成完成', 'ok');
    } finally {
      setBatchRunning(false);
    }
  }, [data, makePreview, showToast, batchRunning]);

  if (!data) {
    return html`<div class="loading">加载中…</div>
          <${Toast} toast=${toast} />`;
  }

  const openRecord = data.records.find((r) => r.id === openId);

  return html`
    <header class="topbar">
      <div class="brand">
        <span class="dot ${health?.ok ? 'ok' : health ? 'bad' : ''}"></span>
        <h1>LoRA Roulette</h1>
        ${busy && html`<span class="progress">生成中 ${progress}</span>`}
      </div>
      <div class="top-actions">
        <span class="inst-pick">
          <span class="inst-label">实例</span>
          <select
            value=${data.activeInstance}
            onChange=${(e) => switchInstance(e.currentTarget.value)}
            disabled=${busy}
            title="切换 ComfyUI 实例"
          >
            ${(data.instances || []).map(
              (it) => html`<option value=${it.id}>
                ${(probeMap[it.id]?.ok ? '🟢 ' : probeMap[it.id] ? '🔴 ' : '') + it.name}
              </option>`
            )}
          </select>
        </span>
        <button class="btn ghost small" onClick=${probeAll} disabled=${probing}>
          ${probing ? '探活中…' : '探活'}
        </button>
        <button class="btn ghost small" onClick=${() => setInstOpen(true)} title="增删改实例地址">
          实例…
        </button>
        <button class="btn ghost small" onClick=${syncLoras}>同步 LoRA 列表</button>
      </div>
    </header>

    <main class=${"layout" + (rankCollapsed ? " rank-collapsed" : "")}>
      <${SettingsPanel}
        settings=${data.settings}
        onSave=${saveSettings}
        onDrawPreview=${drawPreview}
        onGenerate=${generate}
        busy=${busy}
        preview=${preview}
        modelsState=${modelsState}
        modelsBusy=${modelsBusy}
        onReloadModels=${reloadModels}
      />

      <${RankingPanel}
        stats=${data.stats}
        loras=${data.loras}
        previews=${data.previews || {}}
        previewBusy=${previewBusy}
        batchRunning=${batchRunning}
        onToggle=${toggleLora}
        onBulk=${bulk}
        onEnableTop=${enableTop}
        settings=${data.settings}
        onRange=${setRange}
        onRangeReset=${resetRanges}
        onBias=${setBias}
        onPin=${pinLora}
        onClearPins=${clearPins}
        onPinCombo=${pinCombo}
        onSearchCombo=${searchCombo}
        onClearPinnedOnly=${clearPinnedOnly}
        onSetPinnedOnly=${setPinnedOnly}
        onPreview=${makePreview}
        onShowTip=${showTip}
        onHideTip=${hideTip}
        onMakeMissing=${makeMissingPreviews}
        collapsed=${rankCollapsed}
        onToggleCollapse=${toggleRankCollapsed}
      />

      <${Gallery}
        records=${data.records}
        filters=${filters}
        setFilters=${setFilters}
        onOpen=${openRecordById}
        onSavePreset=${(draft) => setPresetDraft(draft)}
        onDeleteMany=${deleteManyRecords}
        loras=${data.loras}
        cols=${effCols}
        setCols=${setCols}
        chosenCols=${cols}
      />

    </main>

    ${openRecord &&
    html`<${RecordModal}
      record=${openRecord}
      onOpenNew=${openRecordById}
      onToast=${showToast}
      onRefresh=${refresh}
      onReroll=${runReroll}
      onSavePreset=${(draft) => setPresetDraft(draft)}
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
    />`}

    <${HoverTip} tip=${tip} previews=${data.previews || {}} />

    ${presetDraft &&
    html`<${SavePresetModal}
      draft=${presetDraft}
      onClose=${() => setPresetDraft(null)}
      onToast=${showToast}
    />`}

    ${instOpen &&
    html`<${InstancesModal}
      onClose=${() => setInstOpen(false)}
      onToast=${showToast}
      onSaved=${async (res) => {
        setData((d) => ({
          ...d,
          instances: res.instances || d.instances,
          activeInstance: res.active || d.activeInstance,
        }));
        setProbeMap({});
        // 地址变了，健康和底模都要重读
        const h = await api('/api/health').catch(() => ({ ok: false }));
        setHealth(h);
        const m = await api('/api/models').catch(() => null);
        if (m) setModelsState(m);
      }}
    />`}

    <${Toast} toast=${toast} />
  `;
}

render(html`<${App} />`, document.getElementById('app'));
