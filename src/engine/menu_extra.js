import {frameArmy} from "./store.js";
/* Secondary main-menu views: saves, AI settings, interface, help. */
import { M, el, fmt, toast, errorText, get, post, del } from './api.js';
import { ui, adoptState, loadSettings, saveSettings, applyUiScale, dateAt, scenario } from './store.js';

/* ------------------------------------------------------------------------- */
/* Saves                                                                      */
/* ------------------------------------------------------------------------- */
export async function savesView(body, ctx) {
  body.append(el('h2', { class: 'mm-title' }, 'Сохранения'));
  const status = el('div', { class: 'mm-save-status' }, 'Загружаем список сохранений…');
  body.append(status);

  const top = el('div', { class: 'mm-actions mm-save-actions' });
  body.append(top);

  const doImportText = async (text, fallbackName) => {
    let data;
    try { data = JSON.parse(text); }
    catch { toast('Файл не является корректным JSON'); return; }
    try {
      let res;
      if (data && typeof data === 'object' && data.countries && data.player) {
        res = await post('/api/game/import', { state: data, name: fallbackName || undefined });
      } else if (data && typeof data === 'object' && data.playerCountry) {
        res = await post('/api/game/import_legacy', { state: data, name: fallbackName || 'Импорт v0.11' });
      } else if (data && typeof data === 'object' && data.state && (data.state.countries || data.state.playerCountry)) {
        const inner = data.state;
        res = inner.countries
          ? await post('/api/game/import', { state: inner, name: data.name || fallbackName })
          : await post('/api/game/import_legacy', { state: inner, name: data.name || fallbackName });
      } else {
        toast('Неизвестный формат сохранения');
        return;
      }
      adoptState(res.state);
      ui.lastReport = null;
      try { window.refresh?.(); } catch { /* ignore */ }
      toast('Импорт выполнен');
      ctx.closeMenu();
    } catch (e) { toast('Ошибка импорта: ' + errorText(e)); }
  };

  if (ui.state) {
    top.append(el('button', { class: 'blue', onclick: async () => {
      try {
        const res = await post('/api/game/save', {});
        adoptState(res.state);
        toast('Игра сохранена');
        ctx.renderMenu();
      } catch (e) { toast(errorText(e)); }
    } }, 'Сохранить текущую игру'));
    top.append(el('button', { onclick: async () => {
      const name = prompt('Название нового сохранения', `${ui.state.player_country?.name || ''} · ${dateAt(ui.state.day)}`);
      if (name === null) return;
      if (!name.trim()) return toast('Введите название');
      try {
        const res = await post('/api/game/save_as', { name: name.trim() });
        adoptState(res.state);
        toast('Создано сохранение: ' + name.trim());
        ctx.renderMenu();
      } catch (e) { toast(errorText(e)); }
    } }, 'Сохранить как…'));
    top.append(el('button', { onclick: async () => {
      try {
        const res = await fetch('/api/game/export');
        if (!res.ok) throw new Error('Ошибка экспорта');
        const blob = await res.blob();
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `meridian-${ui.state.player || 'save'}-${ui.state.date || 'export'}.json`;
        document.body.append(a);
        a.click();
        setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
        toast('Файл сохранения выгружен');
      } catch (e) { toast(errorText(e)); }
    } }, 'Экспорт JSON'));
    top.append(el('button', {onclick: async () => {
      const name=prompt('Название ветви', 'Ветвь · '+dateAt(ui.state.day));
      if(name===null)return;
      try {
        const res=await post('/api/game/branch',{name:name.trim()||undefined});
        adoptState(res.state);
        ui.lastReport=null;
        toast('Ветвь создана');
        ctx.renderMenu();
      } catch(e){toast(errorText(e));}
    }}, 'Новая ветвь истории'));
  }
  const fileInput = el('input', { type: 'file', accept: '.json,application/json', style: { display: 'none' } });
  body.append(fileInput);
  fileInput.onchange = async () => {
    const f = fileInput.files && fileInput.files[0];
    if (!f) return;
    const text = await f.text();
    fileInput.value = '';
    await doImportText(text, f.name.replace(/\.json$/i, ''));
  };
  top.append(el('button', { onclick: () => fileInput.click() }, 'Импорт JSON'));
  const legacyRaw = safeLocalLegacy();
  top.append(el('button', { title: legacyRaw ? 'Найдено сохранение v0.11 в браузере' : 'Сохранение v0.11 в localStorage не найдено', onclick: async () => {
    if (!legacyRaw) return toast('В localStorage нет сохранения meridian1');
    await doImportText(legacyRaw, 'Импорт v0.11');
  } }, 'Импорт v0.11 из браузера' + (legacyRaw ? ' •' : '')));

  const listWrap = el('div', { class: 'mm-save-list' });
  body.append(listWrap);

  let saves = [];
  try {
    const res = await get('/api/game/saves');
    saves = res.saves || [];
  } catch (e) { status.textContent = 'Не удалось получить сохранения: ' + errorText(e); return; }
  let client = [];
  try { const all = await get('/api/saves'); client = all.client || []; } catch { /* ignore */ }
  status.textContent = `Авторитетных сохранений: ${saves.length} · автосохранение выполняется после каждого действия${ui.state ? ' · активная игра: ' + (ui.meta?.name || ui.state.meta?.name || '') : ''}`;

  const renderList = () => {
    listWrap.replaceChildren();
    if (!saves.length) listWrap.append(el('div', { class: 'mm-empty mm-big' }, 'Сохранений пока нет. Начните новую игру или импортируйте файл.'));
    const activeId = ui.state?.save_id || null;
    for (const s of saves) {
      const isCurrent = !!s.current || (activeId && s.id === activeId);
      const row = el('div', { class: 'mm-save-row' + (isCurrent ? ' current' : '') });
      const info = el('div', { class: 'mm-save-info' });
      info.append(el('div', { class: 'mm-save-name' }, (s.name || 'Сохранение') + (isCurrent ? ' · текущая' : '')));
      const ccCode = s.player || s.country || '';
      const ccName = ui.countries?.[ccCode]?.name_ru || s.player_name || ui.state?.countries?.[ccCode]?.name || ccCode || '';
      info.append(el('div', { class: 'mm-save-meta' }, `${ccName} · ${dateAt(Number(s.day ?? 0), s.scenario || scenario())} · день ${s.day ?? '—'} · ${(s.scenario || '').replace('world', 'мир ')}`));
      row.append(info);
      const acts = el('div', { class: 'mm-save-btns' });
      row.append(acts);
      if (!isCurrent) {
        acts.append(el('button', { class: 'blue', onclick: async () => {
          try {
            const res = await post('/api/game/load', { id: s.id });
            adoptState(res.state);
            ui.lastReport = null;
            ui.activeChat = null;
            ui.activeChatId = null;
            try { window.panel?.(-1); } catch { /* ignore */ }
            const c = ui.countries?.[ui.state.player];
            if (!frameArmy() && c?.lat != null && c?.lon != null) { try { M.view?.setView?.([Number(c.lat), Number(c.lon)], 5.6); } catch { /* ignore */ } }
            try { window.refresh?.(); } catch { /* ignore */ }
            toast('Загружено: ' + (s.name || ''));
            ctx.closeMenu();
          } catch (e) { toast('Не удалось загрузить: ' + errorText(e)); }
        } }, 'Загрузить'));
      }
      if (isCurrent) {
        acts.append(el('button', { onclick: async () => {
          const name = prompt('Новое название сохранения', s.name || '');
          if (name === null || !name.trim()) return;
          try {
            const res = await post('/api/game/rename', { name: name.trim() });
            if (res.state) adoptState(res.state);
            toast('Сохранение переименовано');
            ctx.renderMenu();
          } catch (e) { toast(errorText(e)); }
        } }, 'Переименовать'));
      }
      acts.append(el('button', { class: 'mm-danger', onclick: async () => {
        if (!confirm(`Удалить сохранение «${s.name || s.id}»? Действие необратимо.`)) return;
        try {
          const res = await post('/api/game/delete', { id: s.id });
          toast('Сохранение удалено');
          if (isCurrent) {
            // Deleted active save: the server clears the active game too.
            ui.state = null;
            ui.lastReport = null;
            ui.activeChat = null;
            ui.activeChatId = null;
            try { window.panel?.(-1); } catch { /* ignore */ }
            try { window.refresh?.(); } catch { /* ignore */ }
          }
          ctx.renderMenu();
        } catch (e) { toast(errorText(e)); }
      } }, 'Удалить'));
      listWrap.append(row);
    }
    if (client.length) {
      listWrap.append(el('div', { class: 'mm-section-label' }, `Старые сохранения браузера v0.11 · ${client.length}`));
      for (const c of client.slice(0, 20)) {
        const row = el('div', { class: 'mm-save-row' });
        const info = el('div', { class: 'mm-save-info' });
        info.append(el('div', { class: 'mm-save-name' }, c.name || c.id));
        info.append(el('div', { class: 'mm-save-meta' }, `${c.country || ''} · день ${c.day ?? '—'}${c.preview ? ' · ' + String(c.preview).slice(0, 80) : ''}`));
        row.append(info);
        const acts = el('div', { class: 'mm-save-btns' });
        acts.append(el('button', { class: 'blue', onclick: async () => {
          try {
            const data = await get('/api/saves/' + encodeURIComponent(c.id));
            const legacyState = data.state || data;
            const res = await post('/api/game/import_legacy', { state: legacyState, name: c.name || 'Импорт v0.11' });
            adoptState(res.state);
            ui.lastReport = null;
            try { window.refresh?.(); } catch { /* ignore */ }
            toast('Старое сохранение импортировано');
            ctx.closeMenu();
          } catch (e) { toast(errorText(e)); }
        } }, 'Импортировать'));
        row.append(acts);
        listWrap.append(row);
      }
    }
  };
  renderList();
}

function safeLocalLegacy() {
  try {
    const raw = localStorage.getItem('meridian1');
    if (!raw) return '';
    const data = JSON.parse(raw);
    if (data && (data.playerCountry || data.countries)) return raw;
  } catch { /* ignore */ }
  return '';
}

/* ------------------------------------------------------------------------- */
/* AI settings                                                                */
/* ------------------------------------------------------------------------- */
export async function aiView(body, ctx) {
  body.append(el('h2', { class: 'mm-title' }, 'Локальный ИИ'));
  const status = el('div', { class: 'mm-ai-status' }, 'Проверяем Ollama…');
  body.append(status);
  let ast = null, cur = {};
  try { ast = await get('/api/ai/status'); ui.aiStatus = ast; } catch (e) { ast = { ok: false, error: errorText(e), models: [] }; }
  try { const r = await get('/api/ai/settings'); cur = r.settings || {}; ui.aiSettings = r; } catch { cur = ui.aiSettings?.settings || {}; }
  const form = { ...cur };
  const renderStatus = () => {
    status.replaceChildren();
    const ok = !!ast?.ok;
    status.append(el('span', { class: 'mm-badge ' + (ok ? 'ok' : 'off') }, ok ? '● Ollama доступна' : '● Ollama недоступна'));
    status.append(el('span', {}, `${ast?.url || form.url || '—'} · моделей: ${(ast?.models || []).length}${ast?.error && !ok ? ' · ' + ast.error : ''}`));
    const refresh = el('button', { style: { marginLeft: '8px' }, onclick: async () => {
      try { ast = await get('/api/ai/status'); ui.aiStatus = ast; renderStatus(); }
      catch (e) { toast(errorText(e)); }
    } }, 'Обновить статус');
    status.append(refresh);
  };
  renderStatus();

  const models = ast?.models || [];
  const dlid = 'aiModelList';
  body.append(el('datalist', { id: dlid }, ...models.map(m => el('option', { value: m }))));
  const grid = el('div', { class: 'mm-form-grid' });
  body.append(grid);

  const field = (label, key, opts = {}) => {
    const lab = el('label', { class: 'mm-field' }, label);
    let inp;
    if (opts.select) {
      inp = el('select', {});
      for (const [v, t] of opts.select) {
        const o = el('option', { value: v }, t);
        if (String(form[key] ?? '') === String(v)) o.selected = true;
        inp.append(o);
      }
      inp.onchange = () => { form[key] = inp.value; };
    } else {
      inp = el('input', {
        type: opts.type || 'text',
        value: form[key] ?? '',
        list: opts.list ? dlid : undefined,
        min: opts.min, max: opts.max, step: opts.step,
        placeholder: opts.placeholder || '',
      });
      if (opts.type === 'checkbox') {
        inp.checked = !!form[key];
        inp.onchange = () => { form[key] = inp.checked; };
      } else {
        inp.oninput = () => {
          const v = inp.value;
          form[key] = opts.number ? (v === '' ? '' : Number(v)) : v;
        };
      }
    }
    lab.append(inp);
    grid.append(lab);
    return inp;
  };

  const baseModel=field('Модель по умолчанию', 'model', { list: true, placeholder: 'qwen3.5:latest' });
  field('Модель советника', 'advisor_model', { list: true, placeholder: 'как основная' });
  field('Модель дипломатии', 'diplomacy_model', { list: true, placeholder: 'как основная' });
  field('Модель событий', 'events_model', { list: true, placeholder: 'как основная' });
  const contextField=field('Контекст', 'num_ctx', { type: 'number', number: true, min: 1024, max: 131072, step: 1024 });
  if(models.includes('qwen3:14b'))for(const size of [8192,16384,32768]){
    grid.append(el('button',{onclick:()=>{
      baseModel.value=form.model='qwen3:14b';
      contextField.value=form.num_ctx=size;
    }},'Qwen3 14B · '+size/1024+' тыс.'));
  }
  field('Температура', 'temperature', { type: 'number', number: true, min: 0, max: 2, step: 0.05 });
  field('Лимит ответа (num_predict)', 'num_predict', { type: 'number', number: true, min: 64, max: 8192, step: 64 });
  field('Таймаут, сек', 'timeout', { type: 'number', number: true, min: 15, max: 3600, step: 15 });
  field('Повторы при ошибке (retries)', 'retries', { type: 'number', number: true, min: 0, max: 3, step: 1 });
  field('Режим', 'mode', { select: (ui.options?.ai_modes || [{ id: 'economy', name: 'Экономный' }, { id: 'balanced', name: 'Сбалансированный' }, { id: 'immersion', name: 'Погружение' }]).map(m => [m.id, m.name + (m.desc ? ' — ' + m.desc : '')]) });
  const urlField = field('URL Ollama', 'url', { placeholder: 'http://127.0.0.1:11435' });
  body.append(el('small', { style: { color: '#8fb4c4', marginTop: '6px' } },
    'Ответы в чатах и у советника ограничены 9 секундами: при таймауте используется мгновенный ответ по данным страны.'));

  const checks = el('div', { class: 'mm-checks-row' });
  body.append(checks);
  const chk = (label, key) => {
    const lab = el('label', { class: 'mm-check' });
    const cb = el('input', { type: 'checkbox' });
    cb.checked = !!form[key];
    cb.onchange = () => { form[key] = cb.checked; };
    lab.append(cb, el('span', {}, label));
    checks.append(lab);
  };
  chk('Потоковый вывод (stream)', 'stream');
  chk('Размышления модели (think)', 'think');
  chk('ИИ включён', 'ai_enabled');

  const actions = el('div', { class: 'mm-actions' });
  body.append(actions);
  const testOut = el('div', { class: 'mm-ai-test' });
  body.append(testOut);
  actions.append(el('button', { class: 'blue', onclick: async () => {
    try {
      const res = await post('/api/ai/settings', { settings: form });
      ui.aiSettings = res;
      toast('Настройки ИИ сохранены');
      ast = await get('/api/ai/status').catch(() => ast);
      ui.aiStatus = ast;
      renderStatus();
    } catch (e) { toast(errorText(e)); }
  } }, 'Сохранить настройки ИИ'));
  actions.append(el('button', { onclick: async (ev) => {
    const btn = ev.currentTarget || ev.target;
    btn.disabled = true;
    testOut.replaceChildren(el('span', {}, `Проверяем модель ${form.model || '—'}… (может занять до ${form.timeout || 240} c)`));
    try {
      const res = await post('/api/ai/test', { model: form.model, timeout: form.timeout || 240 });
      if (res.ok) {
        testOut.replaceChildren(el('div', { class: 'mm-test-ok' }, `✓ ${res.model} ответила за ${res.duration} c: «${res.reply || ''}»`));
        testOut.append(el('small', {}, `Endpoint: ${res.url || '—'}`));
      } else {
        testOut.replaceChildren(el('div', { class: 'mm-test-fail' }, `✕ ${res.error || 'Модель не ответила'}`));
      }
      ast = await get('/api/ai/status').catch(() => ast);
      ui.aiStatus = ast;
      renderStatus();
    } catch (e) {
      testOut.replaceChildren(el('div', { class: 'mm-test-fail' }, '✕ ' + errorText(e)));
    } finally { btn.disabled = false; }
  } }, 'Проверить модель'));
  actions.append(el('button', { onclick: () => { ctx.closeMenu(); } }, ui.state ? 'К игре' : 'Назад'));

  /* Queue status and background country-memory generation (priority 6). */
  body.append(el('div', { class: 'mm-section-label' }, 'Очередь генерации и фоновая память'));
  const queueBox = el('div', { id: 'aiQueuePanel', class: 'mm-ai-queue', style: { fontSize: '12px', marginBottom: '6px' } }, 'Загрузка состояния очереди…');
  body.append(queueBox);
  const batchControls = el('div', { class: 'mm-actions' });
  body.append(batchControls);
  const batchLimit = el('input', { id: 'aiBatchLimit', type: 'number', min: 1, max: 12, value: 4, style: { width: '70px' } });
  batchControls.append(el('label', { style: { display: 'flex', alignItems: 'center', gap: '4px' } }, 'Стран: ', batchLimit));
  const batchOut = el('div', { id: 'aiBatchStatus', class: 'mm-ai-batch', style: { fontSize: '12px', margin: '6px 0', whiteSpace: 'pre-wrap' } }, '');
  let qinfo = null;
  let queueTimer = 0;
  const renderQueue = () => {
    const q = qinfo?.queue || qinfo || {};
    const active = q.active || qinfo?.active;
    const parts = [];
    parts.push((qinfo?.busy || q.busy)
      ? `выполняется${active?.label ? ': ' + active.label : ''}${active ? ` (приоритет ${active.priority}, ${Math.round(Number(active.elapsed || 0))} с)` : ''}`
      : 'очередь свободна');
    const waiting = qinfo?.waiting ?? q.waiting ?? 0;
    if (waiting) parts.push(`ожидают: ${waiting}`);
    const st = qinfo?.stats || {};
    parts.push(`запросов: ${st.requests ?? 0}, отмен: ${st.cancelled ?? 0}, повторов: ${st.retries ?? 0}, ошибок: ${st.errors ?? 0}`);
    queueBox.textContent = 'Очередь ИИ: ' + parts.join(' · ');
    const batch = qinfo?.batch || {};
    const activeJob = batch.active || null;
    const jobs = batch.jobs || [];
    const jobText = (j) => {
      if (!j) return '';
      let t = `#${j.id} [${j.status}] ${j.done ?? 0}/${j.total ?? 0}`;
      if (j.failed) t += `, ошибок: ${j.failed}`;
      if (j.current) t += `, сейчас: ${j.current}`;
      if (j.results?.length) t += `\n  ${j.results.map(r => r.cc + ':' + r.status).join(', ')}`;
      if (j.errors?.length) t += `\n  замечания: ${j.errors.slice(0, 3).join('; ')}`;
      return t;
    };
    const lines = [];
    if (activeJob) lines.push('Фоновая задача: ' + jobText(activeJob));
    else if (jobs.length) lines.push('Последняя фоновая задача: ' + jobText(jobs[jobs.length - 1]));
    else lines.push('Фоновых задач памяти нет.');
    const mem = ui.state?.ai_memory || {};
    const memKeys = Object.keys(mem);
    if (memKeys.length) lines.push(`Сводок памяти стран: ${memKeys.length} (${memKeys.slice(0, 8).join(', ')}${memKeys.length > 8 ? '…' : ''})`);
    batchOut.textContent = lines.join('\n');
    if (cancelBatchBtn) cancelBatchBtn.disabled = !activeJob;
  };
  const refreshQueue = async () => {
    if (!queueBox.isConnected) { if (queueTimer) { clearInterval(queueTimer); queueTimer = 0; } return; }
    try { qinfo = await get('/api/ai/queue'); } catch (e) { queueBox.textContent = 'Очередь недоступна: ' + errorText(e); return; }
    renderQueue();
  };
  const batchStartBtn = el('button', { class: 'blue', id: 'aiBatchStart', onclick: async () => {
    try {
      const limit = Math.max(1, Math.min(12, Number(batchLimit.value) || 4));
      const res = await post('/api/ai/batch', { limit });
      qinfo = res;
      renderQueue();
      await refreshQueue();
      toast('Фоновая генерация памяти запущена');
    } catch (e) { toast(errorText(e)); }
  } }, 'Запустить фоновую память');
  batchControls.append(batchStartBtn);
  const cancelBatchBtn = el('button', { id: 'aiBatchCancel', onclick: async () => {
    try {
      const res = await post('/api/ai/batch/cancel', {});
      qinfo = res;
      renderQueue();
      toast('Отмена фоновой задачи запрошена');
    } catch (e) { toast(errorText(e)); }
  } }, 'Отменить фоновую задачу');
  batchControls.append(cancelBatchBtn);
  batchControls.append(el('button', { id: 'aiQueueRefresh', onclick: () => refreshQueue() }, 'Обновить очередь'));
  batchControls.append(el('button', { id: 'aiCancelAll', onclick: async () => {
    try {
      const res = await post('/api/ai/cancel', {});
      toast(res.found ? 'Отмена активных запросов запрошена' : 'Активных запросов нет');
      await refreshQueue();
    } catch (e) { toast(errorText(e)); }
  } }, 'Отменить все запросы'));
  body.append(batchOut);
  renderQueue();
  refreshQueue();
  queueTimer = setInterval(refreshQueue, 1000);

  body.append(el('div', { class: 'mm-hint' }, 'MERIDIAN использует только локальную Ollama. Модели не скачиваются автоматически. Если сервер недоступен, советник и дипломатия работают по правилам, а движок остаётся полностью функциональным. Рекомендуемая модель по умолчанию — qwen3.5:latest; при нехватке памяти уменьшите контекст.'));
  if (models.length) {
    const chips = el('div', { class: 'mm-tags' });
    for (const m of models.slice(0, 24)) {
      chips.append(el('button', { class: 'mm-tag', title: 'Подставить модель', onclick: () => { form.model = m; const inputs = grid.querySelectorAll('input'); if (inputs[0]) inputs[0].value = m; } }, m));
    }
    body.append(el('div', { class: 'mm-section-label' }, 'Доступные модели'));
    body.append(chips);
  }
}

/* ------------------------------------------------------------------------- */
/* Interface / scale                                                          */
/* ------------------------------------------------------------------------- */
export function settingsView(body, ctx) {
  body.append(el('h2', { class: 'mm-title' }, 'Интерфейс и масштаб'));
  const grid = el('div', { class: 'mm-form-grid' });
  body.append(grid);

  const scaleLab = el('label', { class: 'mm-field' }, 'Масштаб интерфейса');
  const slider = el('input', { type: 'range', min: 80, max: 140, step: 5, value: ui.settings.uiScale });
  const out = el('b', {}, ui.settings.uiScale + '%');
  slider.oninput = () => {
    ui.settings.uiScale = Number(slider.value);
    out.textContent = ui.settings.uiScale + '%';
    applyUiScale();
  };
  slider.onchange = () => { saveSettings(); };
  scaleLab.append(slider, out);
  grid.append(scaleLab);

  const dflt = el('div', { class: 'mm-actions' });
  body.append(dflt);
  dflt.append(el('button', { onclick: () => { ui.settings.uiScale = 100; saveSettings(); ctx.renderMenu(); } }, 'Масштаб 100%'));
  dflt.append(el('button', { onclick: () => { ui.settings.uiScale = 115; saveSettings(); ctx.renderMenu(); } }, '115%'));
  dflt.append(el('button', { onclick: () => { ui.settings.uiScale = 130; saveSettings(); ctx.renderMenu(); } }, '130%'));

  const toggles = el('div', { class: 'mm-checks-row' });
  body.append(el('div', { class: 'mm-section-label' }, 'Поведение интерфейса'));
  body.append(toggles);
  const mk = (label, key, onChange) => {
    const lab = el('label', { class: 'mm-check' });
    const cb = el('input', { type: 'checkbox' });
    cb.checked = !!ui.settings[key];
    cb.onchange = () => { ui.settings[key] = cb.checked; saveSettings(); onChange?.(cb.checked); };
    lab.append(cb, el('span', {}, label));
    toggles.append(lab);
  };
  mk('Анимации интерфейса', 'animations');
  mk('Автосохранение после действий', 'autosave');

  const mapLab = el('label', { class: 'mm-check' });
  const mapCb = el('input', { type: 'checkbox' });
  mapCb.checked = M.s?.labels !== false;
  mapCb.onchange = () => {
    if (M.s) M.s.labels = mapCb.checked;
    try { M.redraw?.(); } catch { /* ignore */ }
  };
  mapLab.append(mapCb, el('span', {}, 'Подписи городов и объектов на карте'));
  toggles.append(mapLab);

  const back = el('div', { class: 'mm-actions' });
  body.append(back);
  back.append(el('button', { class: 'blue', onclick: () => { saveSettings(); toast('Настройки сохранены'); ctx.closeMenu(); } }, ui.state ? 'Сохранить и вернуться в игру' : 'Назад'));
  body.append(el('div', { class: 'mm-hint' }, 'Основные панели: Дипломатия, Страны, Новости, Строительство, Армия, Экономика, Настройки, Действия, Время, Ресурсы и рынок, Поиск города, Сводка. Карта управляется перетаскиванием и колесом мыши.'));
}

/* ------------------------------------------------------------------------- */
/* Help                                                                       */
/* ------------------------------------------------------------------------- */
export function helpView(body, ctx) {
  body.append(el('h2', { class: 'mm-title' }, 'Справка'));
  const wrap = el('div', { class: 'mm-help' });
  body.append(wrap);
  const sections = [
    ['Управление картой', [
      'Перетаскивание — сдвиг карты; колесо мыши — масштаб.',
      'Щелчок по стране или региону открывает досье или панель региона.',
      'Правая кнопка мыши с выбранными формированиями задаёт маршрут.',
      'Shift + щелчок по формированию выбирает несколько.',
      'В режиме строительства щелчок по территории своей страны ставит объект (после предпросмотра).',
    ]],
    ['Время и перемотка', [
      'Кнопка «Пропустить время» или дата внизу открывает панель перемотки: 1 день, 3 дня, неделя, 2 недели, месяц, 3/6 месяцев, год, свой срок или до даты.',
      'Можно включить остановки: важные события, завершение проекта, кризис, выборы, исчерпание казны.',
      'Во время перемотки доступна кнопка отмены. После — итоги, откат к снимку и создание альтернативной ветви истории.',
    ]],
    ['Экономика и политика', [
      'Налоги и расходы настраиваются в панели «Экономика»: рост, стабильность, поддержка и обслуживание долга пересчитываются движком.',
      'Выборы происходят автоматически; их итоги меняют правительство. Партии и рейтинги — в разделе «Политика и выборы».',
      'Мировой рынок и торговый баланс — в разделе «Ресурсы и рынок».',
    ]],
    ['Строительство и производство', [
      'В «Строительстве» выберите проект, затем регион или точку на карте. Сначала показывается предпросмотр стоимости, стали, срока и эффектов.',
      'Строящиеся объекты можно приостанавливать, менять финансирование, ускорять и отменять. Действующие — модернизировать и закрывать.',
      'Военное и гражданское производство занимает линии; готовые военные заказы появляются как формирования на карте.',
    ]],
    ['Дипломатия и ИИ', [
      'Чаты могут быть личными и групповыми. Предложения партнёров становятся реальными соглашениями только после подтверждения движком.',
      'Советник — отдельный канал с изолированной памятью; он не влияет на дипломатию.',
      'Свободные действия («⚡ Действия») разбираются локальной моделью или правилами, показывают предпросмотр и применяются только после подтверждения.',
      'Все действия проверяет серверный движок; ИИ не изменяет состояние напрямую.',
    ]],
    ['Сохранения', [
      'Игра автосохраняется в локальную SQLite-базу. В меню «Сохранения» доступны загрузка, переименование, удаление, экспорт/импорт JSON и импорт старых сохранений v0.11.',
      'Снимки для отката создаются автоматически перед перемоткой и вручную. Ветвь истории создаёт отдельное сохранение.',
    ]],
  ];
  for (const [title, lines] of sections) {
    const sec = el('div', { class: 'mm-help-sec' });
    sec.append(el('h3', {}, title));
    const ul = el('ul');
    for (const l of lines) ul.append(el('li', {}, l));
    sec.append(ul);
    wrap.append(sec);
  }
  const row = el('div', { class: 'mm-actions' });
  body.append(row);
  row.append(el('button', { class: 'blue', onclick: () => { if (ui.state) ctx.closeMenu(); else { ui.menuView = 'main'; ctx.renderMenu(); } } }, ui.state ? 'К игре' : 'На главную'));
  row.append(el('div', { class: 'mm-version mm-ver-small' }, 'MERIDIAN 1.0 · локальный движок + локальная Ollama'));
}
