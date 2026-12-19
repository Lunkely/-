import {flag,flagUrl} from "./flags.js";
/* Scenario editor (theme 41): open documented JSON format, validation, import/export. */
import { M, el, fmt, toast, errorText, get, post, del } from './api.js';
import { ui, ensureOptions } from './store.js';

const MINIMAL_SCENARIO = {
  format: 'meridian-scenario',
  version: 1,
  id: 'my-scenario',
  name: 'Мой сценарий',
  description: '',
  base: 'world2026',
  start_date: '2026-01-01',
  player: 'DE',
  difficulty: 'normal',
  rules: { historical: true, alternate_history: false, sandbox: false },
  lore: '',
  countries: {},
  regions: {},
  organizations: [],
  relations: [],
  buildings: [],
  technologies: {},
  events: [],
};

const state = {
  scenarios: [],
  selectedId: null,
  editorText: JSON.stringify(MINIMAL_SCENARIO, null, 2),
  validation: null,
  rendering: false,
};

let dom = null;

function $(id) {
  return document.getElementById(id);
}

function makeBtn(parent, label, cb, cls = '', id = '') {
  const b = el('button', { class: cls, id: id || undefined });
  b.textContent = label;
  b.onclick = async () => {
    if (b.dataset.busy === '1') return;
    b.dataset.busy = '1';
    try { await cb(); }
    catch (e) { showResult('err', errorText(e)); }
    finally { b.dataset.busy = '0'; }
  };
  parent.append(b);
  return b;
}

function showResult(kind, text, errors = [], warnings = []) {
  state.validation = { kind, text, errors, warnings };
  if (!dom || !dom.result) return;
  dom.result.replaceChildren();
  if (!text && !errors.length && !warnings.length) return;
  const lead = el('div', { class: 'mm-scen-msg ' + (kind === 'ok' ? 'ok' : kind === 'err' ? 'err' : 'warn') }, text || '');
  dom.result.append(lead);
  for (const err of (errors || []).slice(0, 40)) {
    dom.result.append(el('div', { class: 'mm-scen-err' }, '• ' + err));
  }
  if ((errors || []).length > 40) {
    dom.result.append(el('div', { class: 'mm-scen-err' }, `… и ещё ${errors.length - 40} ошибок`));
  }
  for (const w of (warnings || []).slice(0, 25)) {
    dom.result.append(el('div', { class: 'mm-scen-warn' }, '• ' + w));
  }
  if ((warnings || []).length > 25) {
    dom.result.append(el('div', { class: 'mm-scen-warn' }, `… и ещё ${warnings.length - 25} предупреждений`));
  }
}

function parseEditor() {
  const text = dom?.json ? dom.json.value.trim() : String(state.editorText || '').trim();
  if (!text) throw new Error('Редактор пуст — загрузите шаблон, файл или вставьте JSON сценария.');
  let obj;
  try { obj = JSON.parse(text); }
  catch (e) { throw new Error('Некорректный JSON: ' + e.message); }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    throw new Error('Сценарий должен быть JSON-объектом.');
  }
  return obj;
}

function downloadJson(filename, obj) {
  const blob = new Blob([JSON.stringify(obj, null, 2) + '\n'], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = el('a', { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function setFormValues(obj) {
  if (!dom) return;
  const set = (id, value) => { const n = $(id); if (n && document.activeElement !== n) n.value = value ?? ''; };
  const check = (id, value) => { const n = $(id); if (n) n.checked = !!value; };
  set('scenId', obj.id || '');
  set('scenName', obj.name || '');
  set('scenStart', obj.start_date || '');
  set('scenBase', obj.base || 'world2026');
  set('scenPlayer', obj.player || '');
  set('scenDifficulty', obj.difficulty || 'normal');
  set('scenDesc', obj.description || '');
  set('scenLore', obj.lore ?? obj.history ?? '');
  const rules = (obj.rules && typeof obj.rules === 'object' && !Array.isArray(obj.rules)) ? obj.rules : {};
  check('scenRuleHistorical', rules.historical !== false);
  check('scenRuleAlt', !!rules.alternate_history);
  check('scenRuleSandbox', !!rules.sandbox);
}

function setEditorObject(obj, message = null) {
  state.editorText = JSON.stringify(obj, null, 2);
  if (dom?.json) dom.json.value = state.editorText;
  setFormValues(obj);
  if (message) showResult('ok', message);
}

function applyFormToScenario() {
  let obj;
  try { obj = parseEditor(); }
  catch (e) { showResult('err', e.message); return; }
  const val = (id) => {
    const n = $(id);
    return n ? n.value : '';
  };
  const id = val('scenId').trim().toLowerCase();
  if (id) obj.id = id; else delete obj.id;
  obj.name = val('scenName').trim();
  const start = val('scenStart').trim();
  if (start) obj.start_date = start; else delete obj.start_date;
  obj.base = val('scenBase') || 'world2026';
  const player = val('scenPlayer').trim().toUpperCase();
  if (player) obj.player = player; else delete obj.player;
  obj.difficulty = val('scenDifficulty') || 'normal';
  obj.description = val('scenDesc');
  obj.lore = val('scenLore');
  const oldRules = (obj.rules && typeof obj.rules === 'object' && !Array.isArray(obj.rules)) ? obj.rules : {};
  obj.rules = {
    ...oldRules,
    historical: !!$('scenRuleHistorical')?.checked,
    alternate_history: !!$('scenRuleAlt')?.checked,
    sandbox: !!$('scenRuleSandbox')?.checked,
  };
  state.editorText = JSON.stringify(obj, null, 2);
  if (dom?.json) dom.json.value = state.editorText;
  showResult('ok', 'Поля формы применены к JSON. Нажмите «Проверить» или «Сохранить».');
}

function syncFormFromTextarea() {
  const text = dom?.json ? dom.json.value : state.editorText;
  state.editorText = text;
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) setFormValues(obj);
  } catch { /* keep editing raw JSON */ }
}

async function loadScenarioList() {
  const res = await get('/api/scenarios');
  state.scenarios = res.scenarios || [];
  if (ui.options) ui.options.scenarios = state.scenarios;
  else {
    const opts = await ensureOptions();
    if (opts) opts.scenarios = state.scenarios;
  }
  return state.scenarios;
}

function renderList() {
  if (!dom || !dom.list) return;
  dom.list.replaceChildren();
  const customCount = state.scenarios.filter(s => s.custom).length;
  dom.list.append(el('div', { class: 'mm-count' },
    `Сценариев: ${state.scenarios.length} · встроенных: ${state.scenarios.length - customCount} · пользовательских: ${customCount}`));
  for (const sc of state.scenarios) {
    const row = el('div', {
      class: 'mm-scen-row' + (sc.id === state.selectedId ? ' active' : ''),
      dataset: { scenarioId: sc.id },
    });
    const head = el('div', { class: 'mm-scen-rowhead' });
    head.append(el('b', {}, sc.name || sc.id));
    head.append(el('span', { class: 'mm-scen-badge' + (sc.custom ? ' custom' : '') }, sc.custom ? 'мой' : 'встроенный'));
    row.append(head);
    row.append(el('div', { class: 'mm-scen-meta' },
      `${sc.id} · старт ${sc.start_date || '—'} · база ${sc.base || '—'}`
      + (sc.custom ? ` · стран: ${sc.countries_count ?? 0} · событий: ${sc.events_count ?? 0}` : '')));
    if (sc.description) row.append(el('div', { class: 'mm-scen-desc' }, sc.description));
    const btns = el('div', { class: 'mm-scen-rowbtns' });
    row.append(btns);

    if (sc.custom) {
      makeBtn(btns, 'Открыть', async () => {
        const res = await get('/api/scenarios/' + encodeURIComponent(sc.id));
        state.selectedId = sc.id;
        setEditorObject(res.scenario);
        renderList();
        showResult('ok', `Открыт пользовательский сценарий «${sc.name || sc.id}».`);
      }, '', 'scenOpen-' + sc.id);
    }
    makeBtn(btns, 'Играть', () => {
      ui.menuScenario = sc.id;
      if (sc.player) ui.menuCountry = sc.player;
      ui.menuView = 'new';
      if (dom?.rerender) dom.rerender();
    }, 'blue', 'scenPlay-' + sc.id);

    if (sc.custom) {
      makeBtn(btns, 'Экспорт', async () => {
        const res = await get('/api/scenarios/' + encodeURIComponent(sc.id));
        downloadJson(`${sc.id}.json`, res.scenario);
        showResult('ok', `Сценарий «${sc.name}» экспортирован в файл ${sc.id}.json.`);
      }, '', 'scenExportRow-' + sc.id);
      makeBtn(btns, 'Удалить', async () => {
        if (!confirm(`Удалить пользовательский сценарий «${sc.name || sc.id}»?`)) return;
        const res = await del('/api/scenarios/' + encodeURIComponent(sc.id));
        if (ui.options) ui.options.scenarios = res.scenarios || ui.options.scenarios;
        if (state.selectedId === sc.id) state.selectedId = null;
        await loadScenarioList();
        renderList();
        showResult('ok', `Сценарий «${sc.name || sc.id}» удалён.`);
      }, 'mm-danger', 'scenDelete-' + sc.id);
    } else {
      makeBtn(btns, 'Создать на основе', () => {
        const obj = {
          format: 'meridian-scenario',
          version: 1,
          id: `${sc.id}-copy`,
          name: `${sc.name || sc.id} — копия`,
          description: '',
          base: sc.id,
          start_date: sc.start_date || '2026-01-01',
          player: sc.player || 'DE',
          difficulty: 'normal',
          rules: { historical: true, alternate_history: false, sandbox: false },
          lore: '',
          countries: {},
          regions: {},
          organizations: [],
          relations: [],
          buildings: [],
          technologies: {},
          events: [],
        };
        state.selectedId = null;
        setEditorObject(obj);
        renderList();
        showResult('ok', 'Создана заготовка на основе встроенного сценария. Измените id, данные и сохраните.');
      }, '', 'scenCopy-' + sc.id);
    }
    dom.list.append(row);
  }
}

function buildForm(parent) {
  const form = el('div', { class: 'mm-scen-form' });
  parent.append(form);
  const addField = (labelText, node, opts = {}) => {
    const lab = el('label', { class: 'mm-scen-field' + (opts.wide ? ' wide' : '') });
    lab.append(el('span', {}, labelText), node);
    form.append(lab);
    return node;
  };
  const inp = (id, attrs = {}) => el('input', { id, ...attrs });
  addField('ID сценария (латиница, дефис)', inp('scenId', { placeholder: 'my-scenario', maxlength: 48 }));
  addField('Название', inp('scenName', { placeholder: 'Название сценария', maxlength: 120 }));
  addField('Стартовая дата', inp('scenStart', { type: 'date', min: '1900-01-01', max: '2100-12-31' }));
  const baseSel = el('select', { id: 'scenBase' });
  for (const [v, t] of [['world2026', 'Современный мир 2026'], ['world2024', 'Мир 2024']]) baseSel.append(el('option', { value: v }, t));
  addField('Базовая карта мира', baseSel);
  addField('Страна игрока (код)', inp('scenPlayer', { placeholder: 'DE', maxlength: 6 }));
  const diffSel = el('select', { id: 'scenDifficulty' });
  const diffs = (ui.options?.difficulties || []).length
    ? ui.options.difficulties
    : [{ id: 'very_easy', label: 'Очень легко' }, { id: 'easy', label: 'Легко' }, { id: 'normal', label: 'Нормально' }, { id: 'hard', label: 'Сложно' }, { id: 'expert', label: 'Эксперт' }];
  for (const d of diffs) diffSel.append(el('option', { value: d.id }, d.label || d.id));
  addField('Сложность', diffSel);
  addField('Описание', inp('scenDesc', { placeholder: 'Краткое описание сценария', maxlength: 4000 }), { wide: true });
  const lore = el('textarea', { id: 'scenLore', placeholder: 'Историческая предыстория мира…', rows: 2 });
  addField('Историческая предыстория', lore, { wide: true });

  const rulesRow = el('div', { class: 'mm-scen-rules' });
  rulesRow.append(el('span', {}, 'Правила мира:'));
  for (const [id, label] of [
    ['scenRuleHistorical', 'Историчность'],
    ['scenRuleAlt', 'Альтернативная история'],
    ['scenRuleSandbox', 'Песочница'],
  ]) {
    const lab = el('label', { class: 'mm-check' });
    const cb = el('input', { type: 'checkbox', id });
    lab.append(cb, el('span', {}, label));
    rulesRow.append(lab);
  }
  parent.append(rulesRow);

  for (const id of ['scenId', 'scenName', 'scenStart', 'scenBase', 'scenPlayer', 'scenDifficulty', 'scenDesc', 'scenLore', 'scenRuleHistorical', 'scenRuleAlt', 'scenRuleSandbox']) {
    const node = $(id);
    if (node) node.onchange = applyFormToScenario;
  }
}

function buildEditor(col, ctx) {
  col.append(el('div', { class: 'mm-count' },
    'Открытый формат meridian-scenario v1. В JSON доступны страны, флаги, цвета, столицы, регионы, экономика, население, политика, объекты, технологии, союзы, отношения, правила, предыстория и события.'));
  const tools = el('div', { class: 'mm-actions mm-scen-tools' });
  col.append(tools);

  const fileInput = el('input', { type: 'file', id: 'scenImportFile', accept: '.json,application/json', style: { display: 'none' } });
  col.append(fileInput);

  buildForm(col);
  const code=el('input',{maxlength:2,value:'RU','aria-label':'Код страны флага',style:{width:'65px'}});
  const style=el('select',{'aria-label':'Флаг сценария'},Object.entries({'':'Современный','@empire':'Российская империя · 1858','@reich1871':'Германская империя · 1871','@nlPrince':'Нидерланды · Принсенвлаг','@crown':'Вымышленный · монархия','@union':'Вымышленный · федерация','@civic':'Вымышленный · республика'}).map(([value,n])=>el('option',{value},n)));
  const sample=el('span',{});
  const cc=()=>code.value.toUpperCase();
  const showFlag=()=>sample.replaceChildren(flag(cc(),style.value));
  code.oninput=style.onchange=showFlag;
  showFlag();
  const editor=el('div',{class:'mm-actions'},'Флаг',code,style,sample);
  col.append(editor);
  makeBtn(editor,'Задать флаг',()=>{
    try{
      if(!flagUrl(cc(),''))throw new Error('Нужен код страны, например RU или DE');
      const obj=parseEditor();
      const patch=((obj.countries??={})[cc()]??={});
      if(style.value)patch.flag=style.value;else delete patch.flag;
      setEditorObject(obj,'Флаг выбран для '+cc());
    }catch(e){showResult('error',e.message)}
  });

  col.append(el('label', { class: 'mm-scen-jsonlabel', for: 'scenarioJson' }, 'JSON сценария (открытый документированный формат)'));
  const json = el('textarea', {
    id: 'scenarioJson',
    class: 'mm-scen-json',
    spellcheck: 'false',
    autocomplete: 'off',
  });
  json.value = state.editorText;
  json.oninput = () => { state.editorText = json.value; };
  let syncTimer = 0;
  json.addEventListener('input', () => {
    clearTimeout(syncTimer);
    syncTimer = setTimeout(syncFormFromTextarea, 240);
  });
  col.append(json);

  const result = el('div', { id: 'scenarioResult', class: 'mm-scen-result' });
  col.append(result);
  dom.result = result;
  dom.json = json;

  makeBtn(tools, 'Шаблон с документацией', async () => {
    const res = await get('/api/scenarios/template');
    setEditorObject(res.scenario || {});
    showResult('ok', 'Загружен шаблон с документацией. Измените id и название, затем нажмите «Проверить» и «Сохранить».');
  }, '', 'scenTemplateBtn');
  makeBtn(tools, 'Проверить', async () => {
    const raw = parseEditor();
    const res = await post('/api/scenarios/validate', raw);
    const errs = res.errors || [];
    const warns = res.warnings || [];
    if (res.ok) {
      showResult('ok', `Проверка пройдена${warns.length ? ` · предупреждений: ${warns.length}` : ''}.`, errs, warns);
    } else {
      showResult('err', `Проверка не пройдена · ошибок: ${errs.length}. Исправьте данные и повторите.`, errs, warns);
    }
  }, 'blue', 'scenValidateBtn');
  makeBtn(tools, 'Сохранить', async () => {
    const raw = parseEditor();
    const res = await post('/api/scenarios', raw);
    if (ui.options && res.scenarios) ui.options.scenarios = res.scenarios;
    state.selectedId = res.id;
    if (res.scenario) setEditorObject(res.scenario);
    await loadScenarioList();
    renderList();
    showResult('ok', `Сценарий сохранён: «${res.scenario?.name || res.id}» (${res.id}). Он доступен во вкладке «Новая игра».`, [], res.warnings || []);
  }, 'blue', 'scenSaveBtn');
  makeBtn(tools, 'Экспорт JSON', async () => {
    const obj = parseEditor();
    const sid = (String(obj.id || 'scenario').trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')) || 'scenario';
    downloadJson(`${sid}.json`, obj);
    showResult('ok', `Файл ${sid}.json сформирован для скачивания.`);
  }, '', 'scenExportBtn');
  makeBtn(tools, 'Импорт из файла', () => { fileInput.value = ''; fileInput.click(); }, '', 'scenImportBtn');
  makeBtn(tools, 'Скопировать JSON', async () => {
    const text = json.value;
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else throw new Error('clipboard недоступен');
      showResult('ok', 'JSON скопирован в буфер обмена.');
    } catch {
      json.focus();
      json.select();
      try {
        if (!document.execCommand('copy')) throw new Error('нет доступа');
        showResult('ok', 'JSON скопирован в буфер обмена.');
      } catch {
        showResult('warn', 'Не удалось скопировать автоматически — текст выделен, нажмите Ctrl+C.');
      }
    }
  }, '', 'scenCopyClipBtn');
  makeBtn(tools, 'Очистить', () => {
    state.selectedId = null;
    setEditorObject(MINIMAL_SCENARIO);
    renderList();
    showResult('ok', 'Редактор сброшен к новому сценарию.');
  }, '', 'scenClearBtn');

  fileInput.onchange = async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('Файл слишком большой (ожидается до 5 МБ)');
      const text = await file.text();
      let obj;
      try { obj = JSON.parse(text); }
      catch (e) { throw new Error('Некорректный JSON в файле: ' + e.message); }
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) throw new Error('Файл не содержит JSON-объект сценария');
      state.editorText = JSON.stringify(obj, null, 2);
      json.value = state.editorText;
      setFormValues(obj);
      showResult('ok', `Файл «${file.name}» загружен в редактор. Нажмите «Проверить» и «Сохранить».`);
    } catch (e) {
      showResult('err', errorText(e));
    } finally {
      fileInput.value = '';
    }
  };

  setFormValues((() => { try { return JSON.parse(state.editorText) || {}; } catch { return {}; } })());
  if (state.validation) showResult(state.validation.kind, state.validation.text, state.validation.errors, state.validation.warnings);
}

export async function scenariosView(body, ctx) {
  body.append(el('h2', { class: 'mm-title' }, 'Редактор сценариев'));
  body.append(el('div', { class: 'mm-scen-sub' },
    'Пользовательские сценарии: страны, флаги и цвета, регионы, экономика, население, политика, объекты, технологии, союзы, отношения, правила, предыстория и события. Все данные проверяет серверный движок.'));

  const layout = el('div', { class: 'mm-scen-layout', id: 'scenarioEditor' });
  body.append(layout);
  const listCol = el('div', { class: 'mm-scen-listcol' });
  const editorCol = el('div', { class: 'mm-scen-editorcol' });
  layout.append(listCol, editorCol);

  listCol.append(el('div', { class: 'mm-scen-coltitle' }, 'Сценарии'));
  const listWrap = el('div', { class: 'mm-scen-list', id: 'scenarioList' });
  listCol.append(listWrap);
  listCol.append(el('div', { class: 'mm-hint' },
    'Встроенные сценарии менять нельзя — создайте копию. Пользовательские сценарии хранятся локально в SQLite; экспорт и импорт используют один и тот же открытый JSON.'));

  dom = { root: layout, list: listWrap, json: null, result: null, rerender: () => ctx?.renderMenu?.() };
  try {
    await loadScenarioList();
  } catch (e) {
    state.scenarios = [];
    listWrap.append(el('div', { class: 'mm-empty' }, 'Не удалось загрузить сценарии: ' + errorText(e)));
  }
  buildEditor(editorCol, ctx);
  renderList();
}
