import {frameArmy} from "./store.js";
/* Main menu overlay, country picker and new game flow. */
import { M, $, el, esc, fmt, toast, errorText, get, post, debounce } from './api.js';
import { ui, adoptState, loadCountriesCatalog, loadSettings, saveSettings, applyUiScale, dateAt, scenario } from './store.js';
import { savesView, aiView, settingsView, helpView } from './menu_extra.js';
import { scenariosView } from './scenarios_ui.js';

let pickBound = false;
import {flag} from './flags.js';
const CONTINENTS = ['', 'Европа', 'Азия', 'Африка', 'Северная Америка', 'Южная Америка', 'Океания', 'Другое'];

function menuRoot() {
  let n = document.getElementById('meridianMenu');
  if (!n) {
    n = el('div', { id: 'meridianMenu', style: { display: 'none' } });
    document.body.append(n);
  }
  return n;
}

export function openMenu(view = 'main', opts = {}) {
  if (!ui.ready) return;
  const root = menuRoot();
  ui.menuOpen = true;
  ui.menuView = view || 'main';
  if (opts.country) ui.menuCountry = opts.country;
  root.style.display = 'flex';
  renderMenu();
}

export function closeMenu() {
  if (!ui.state) { ui.menuOpen = true; ui.menuView = 'main'; renderMenu(); return; }
  ui.menuOpen = false;
  const root = menuRoot();
  root.style.display = 'none';
  root.innerHTML = '';
  ui.pickCountry = false;
  ui.menuSearch = '';
}

export function renderMenu() {
  const root = menuRoot();
  root.replaceChildren();
  const wrap = el('div', { class: 'mm-wrap' });
  root.append(wrap);
  // Top bar
  const top = el('div', { class: 'mm-top' });
  wrap.append(top);
  top.append(el('div', { class: 'mm-brand' }, el('b', {}, 'MERIDIAN'), el('span', {}, ' · геополитическая стратегия')));
  const nav = el('div', { class: 'mm-nav' });
  top.append(nav);
  const tabs = [
    ['main', 'Главная'], ['new', 'Новая игра'], ['scenarios', 'Сценарии'], ['saves', 'Сохранения'],
    ['ai', 'ИИ'], ['settings', 'Настройки'], ['help', 'Справка'],
  ];
  for (const [id, label] of tabs) {
    nav.append(el('button', {
      class: ui.menuView === id ? 'blue' : '',
      onclick: () => { ui.menuView = id; renderMenu(); },
    }, label));
  }
  if (ui.state) nav.append(el('button', { class: 'mm-continue', onclick: closeMenu }, 'Вернуться в игру →'));
  else nav.append(el('span', { class: 'mm-version' }, 'v1.0'));

  const body = el('div', { class: 'mm-body' });
  wrap.append(body);
  const ctx = { openMenu, closeMenu, renderMenu, startGame };
  if (ui.menuView === 'main') mainView(body);
  else if (ui.menuView === 'new') newGameView(body);
  else if (ui.menuView === 'scenarios') scenariosView(body, ctx);
  else if (ui.menuView === 'saves') savesView(body, ctx);
  else if (ui.menuView === 'ai') aiView(body, ctx);
  else if (ui.menuView === 'settings') settingsView(body, ctx);
  else if (ui.menuView === 'help') helpView(body, ctx);
  else mainView(body);
}

function mainView(body) {
  const hero = el('div', { class: 'mm-hero' });
  body.append(hero);
  hero.append(el('h1', {}, 'MERIDIAN'));
  hero.append(el('p', { class: 'mm-sub' }, 'Современный мир, суверенное государство и время, которое не ждёт.'));
  hero.append(el('p', { class: 'mm-desc' }, 'Выберите страну, управляйте экономикой, стройте промышленность, заключайте соглашения и ведите переговоры. Все решения проверяет локальный игровой движок; ИИ лишь помогает советом и дипломатией.'));
  const cards = el('div', { class: 'mm-cards' });
  body.append(cards);
  if (ui.state) {
    const st = ui.state;
    const card = el('div', { class: 'mm-card mm-current' });
    card.append(el('small', {}, 'Текущая игра'));
    card.append(el('h3', {}, st.player_country?.name || 'Игра'));
    card.append(el('div', { class: 'mm-meta' }, `${st.date_label || ''} · день ${st.day} · ${st.meta?.name || ''}`));
    card.append(el('div', { class: 'mm-meta' }, `ВВП ${fmt(st.player_country?.gdp, 1)} млрд ${st.player_country?.currency || ''} · казна ${fmt(st.player_country?.cash, 1)}`));
    const r = el('div', { class: 'mm-actions' });
    card.append(r);
    r.append(el('button', { class: 'blue', onclick: closeMenu }, 'Продолжить игру'));
    r.append(el('button', { onclick: () => { ui.menuView = 'saves'; renderMenu(); } }, 'Сохранения и снимки'));
    cards.append(card);
  }
  const actions = [
    ['Новая игра', 'Выбор страны, сценария и сложности', () => { ui.menuView = 'new'; renderMenu(); }, 'blue'],
    ['Редактор сценариев', 'Создание своего мира, экспорт и импорт JSON', () => { ui.menuView = 'scenarios'; renderMenu(); }],
    ['Загрузить сохранение', 'Продолжить, импортировать JSON или сохранение v0.11', () => { ui.menuView = 'saves'; renderMenu(); }],
    ['Настройки ИИ', 'Локальная Ollama: модель, контекст, температура, проверка', () => { ui.menuView = 'ai'; renderMenu(); }],
    ['Интерфейс и масштаб', 'Размер интерфейса, анимации, подписи на карте', () => { ui.menuView = 'settings'; renderMenu(); }],
    ['Справка', 'Управление, механики и горячие клавиши', () => { ui.menuView = 'help'; renderMenu(); }],
  ];
  for (const [title, desc, cb, cls] of actions) {
    const c = el('div', { class: 'mm-card mm-action', onclick: cb });
    c.append(el('h3', { class: cls || '' }, title));
    c.append(el('div', { class: 'mm-meta' }, desc));
    cards.append(c);
  }
  const foot = el('div', { class: 'mm-foot' });
  body.append(foot);
  foot.append(el('span', {}, `MERIDIAN 1.0 · ${ui.aiStatus?.ok ? 'локальный ИИ доступен' : 'локальный ИИ не подключён — доступны правила'}`));
  foot.append(el('span', {}, 'Все данные хранятся локально на этом компьютере.'));
}

function countryCatalog() {
  return ui.countries || {};
}

function scenarioCountryCentroid(cc, def) {
  const regs = def?.regions || {};
  const zones = M.zones || [];
  const N = Number(M.N) || 16777216;
  let sx = 0, sy = 0, n = 0;
  for (const [rid, owner] of Object.entries(regs)) {
    if (String(owner || '').toUpperCase() !== cc) continue;
    const zi = Number(String(rid).split('-').pop());
    const z = zones[zi];
    if (!z || !Number.isFinite(z.l)) continue;
    sx += (Number(z.l) + Number(z.r)) / 2;
    sy += (Number(z.t) + Number(z.b)) / 2;
    n++;
  }
  if (!n) return null;
  const x = sx / n, y = sy / n;
  const lon = Math.max(-180, Math.min(180, (x / N - 0.5) * 360));
  const lat = Math.max(-85, Math.min(85, Math.atan(Math.sinh((0.5 - y / N) * 2 * Math.PI)) * 180 / Math.PI));
  return { lat, lon };
}

async function newGameView(body) {
  body.append(el('h2', { class: 'mm-title' }, 'Новая игра'));
  const opts = ui.options || {};
  const scenarios = opts.scenarios || [
    { id: 'world2026', name: 'Современный мир 2026', start_date: '2026-01-01', description: '' },
    { id: 'world2024', name: 'Мир 2024 (совместимость v0.11)', start_date: '2024-06-01', description: '' },
  ];
  const difficulties = opts.difficulties || [
    { id: 'easy', label: 'Легко' }, { id: 'normal', label: 'Нормально' }, { id: 'hard', label: 'Сложно' },
  ];
  if (!ui.menuScenario) ui.menuScenario = 'world2026';
  if (!ui.menuDifficulty) ui.menuDifficulty = 'normal';
  if (!ui.menuRules) ui.menuRules = { historical: true, alternate_history: false, sandbox: false };

  const setup = el('div', { class: 'mm-setup' });
  body.append(setup);
  const f1 = el('label', { class: 'mm-field' }, 'Сценарий');
  const scenSel = el('select', {});
  for (const s of scenarios) {
    const o = el('option', { value: s.id }, `${s.name} · с ${s.start_date}${s.custom ? ' · мой' : ''}`);
    if (s.id === ui.menuScenario) o.selected = true;
    scenSel.append(o);
  }
  scenSel.onchange = () => {
    ui.menuScenario = scenSel.value;
    const meta = scenarios.find(s => s.id === ui.menuScenario);
    if (meta?.player) ui.menuCountry = meta.player;
    renderMenu();
  };
  f1.append(scenSel);
  setup.append(f1);
  const scenarioMeta = scenarios.find(s => s.id === ui.menuScenario) || null;
  if (!scenarioMeta && scenarios.length) {
    ui.menuScenario = scenarios[0].id;
  }
  const activeScenarioMeta = scenarios.find(s => s.id === ui.menuScenario) || null;
  const scDesc = activeScenarioMeta?.description;
  if (scDesc) setup.append(el('div', { class: 'mm-scen-desc' }, scDesc));

  const f2 = el('label', { class: 'mm-field' }, 'Сложность');
  const diffSel = el('select', {});
  for (const d of difficulties) {
    const o = el('option', { value: d.id }, d.label || d.id);
    if (d.id === ui.menuDifficulty) o.selected = true;
    diffSel.append(o);
  }
  diffSel.onchange = () => { ui.menuDifficulty = diffSel.value; };
  f2.append(diffSel);
  setup.append(f2);

  const rulesBox = el('div', { class: 'mm-rules' });
  setup.append(rulesBox);
  const ruleDefs = [
    ['historical', 'Историчность', 'События и кризисы привязаны к реальной повестке'],
    ['alternate_history', 'Альтернативная история', 'Больше свободы для отклонений от реальности'],
    ['sandbox', 'Песочница', 'Мягкие ограничения и дополнительные ресурсы'],
  ];
  for (const [key, title, hint] of ruleDefs) {
    const lab = el('label', { class: 'mm-check', title: hint });
    const cb = el('input', { type: 'checkbox' });
    cb.checked = !!ui.menuRules[key];
    cb.onchange = () => { ui.menuRules[key] = cb.checked; };
    lab.append(cb, el('span', {}, title));
    rulesBox.append(lab);
  }

  const layout = el('div', { class: 'mm-picker' });
  body.append(layout);
  const baseCatalog = ui.menuScenario==='world2027' ? (await get('/api/countries?scenario=world2027')).countries : await loadCountriesCatalog();
  const catalog = { ...(baseCatalog || {}) };
  let scenarioDef = null;
  try {
    const res = await get('/api/scenarios/' + encodeURIComponent(ui.menuScenario));
    scenarioDef = res.scenario || null;
  } catch { scenarioDef = null; }
  if (scenarioDef && scenarioDef.countries && typeof scenarioDef.countries === 'object') {
    for (const [rawCc, patch] of Object.entries(scenarioDef.countries)) {
      if (!patch || typeof patch !== 'object') continue;
      const cc = rawCc.toUpperCase();
      const base = catalog[cc] || null;
      const entry = {
        ...(base || {}),
        cc,
        name_ru: patch.name || base?.name_ru || cc,
        name_en: base?.name_en || patch.name || cc,
        capital_ru: patch.capital ?? base?.capital_ru ?? '',
        region: patch.continent ?? base?.region ?? 'Другое',
        population: patch.population ?? base?.population ?? null,
        gdp_bln_usd: patch.gdp_usd ?? base?.gdp_bln_usd ?? null,
        gdp_per_capita: patch.gdp_per_capita ?? base?.gdp_per_capita ?? null,
        government_ru: patch.regime || patch.government || base?.government_ru || '',
        currency: patch.currency ?? base?.currency ?? '',
        currency_symbol: patch.symbol ?? base?.currency_symbol ?? '',
        leader: patch.leader ?? base?.leader ?? '',
        gov_leader: patch.gov_leader ?? base?.gov_leader ?? '',
        flag: patch.flag ?? base?.flag ?? '',
        color: patch.color ?? base?.color ?? '',
        lat: base?.lat ?? null,
        lon: base?.lon ?? null,
        custom: !base,
      };
      if (entry.lat == null || entry.lon == null) {
        const ctr = scenarioCountryCentroid(cc, scenarioDef);
        if (ctr) { entry.lat = ctr.lat; entry.lon = ctr.lon; }
      }
      catalog[cc] = entry;
    }
  }
  if (ui.menuCountry && !catalog[ui.menuCountry]) {
    const preferred = activeScenarioMeta?.player || scenarioDef?.player || null;
    ui.menuCountry = preferred && catalog[preferred] ? preferred : null;
  }
  for(const [cc,c] of Object.entries(catalog)){
    if(c.region==='Америка') c.region=['AR','BR','BO','CL','CO','EC','FK','GF','GY','PE','PY','SR','UY','VE'].includes(cc)?'Южная Америка':'Северная Америка';
    if(!c.region)c.region='Другое';
  }
  ui._menuCatalog = catalog;
  const listCol = el('div', { class: 'mm-country-list' });
  const detailCol = el('div', { class: 'mm-country-detail' });
  layout.append(listCol, detailCol);

  const bar = el('div', { class: 'mm-search' });
  listCol.append(bar);
  const search = el('input', { placeholder: 'Поиск страны: название, столица, код…', value: ui.menuSearch || '' });
  bar.append(search);
  const cont = el('select', {});
  for (const c of CONTINENTS) {
    const o = el('option', { value: c }, c || 'Все континенты');
    if (c === ui.menuContinent) o.selected = true;
    cont.append(o);
  }
  bar.append(cont);
  const pickBtn = el('button', { class: 'mm-pick-map', title: 'Выбрать страну щелчком по карте' }, '⌖ Выбрать на карте');
  pickBtn.onclick = () => {
    ui.menuOpen = false;
    window.panel(-1);
    ui.pickCountry = true;
    const root = menuRoot();
    root.style.display = 'none';
    try { window.M?.toast?.('Кликните по стране на карте'); } catch { /* ignore */ }
    const banner = document.getElementById('pickBanner');
    if (banner) banner.style.display = 'block';
  };
  bar.append(pickBtn);
  const scroller = el('div', { class: 'mm-country-scroll' });
  listCol.append(scroller);

  let shown = [];
  const renderList = () => {
    ui.menuSearch = search.value;
    ui.menuContinent = cont.value;
    const q = search.value.trim().toLowerCase();
    const entries = Object.entries(catalog).filter(([cc, c]) => {
      if (ui.menuContinent && c.region !== ui.menuContinent) return false;
      if (!q) return true;
      return String(c.name_ru || '').toLowerCase().includes(q) || String(c.name_en || '').toLowerCase().includes(q)
        || String(c.capital_ru || '').toLowerCase().includes(q) || cc.toLowerCase() === q;
    });
    entries.sort((a, b) => (b[1].gdp_bln_usd || 0) - (a[1].gdp_bln_usd || 0));
    shown = entries;
    scroller.replaceChildren();
    scroller.append(el('div', { class: 'mm-count' }, `Найдено стран: ${entries.length}${ui.menuContinent ? ' · ' + ui.menuContinent : ''}`));
    for (const [cc, c] of entries) {
      const row = el('button', { class: 'mm-country-row' + (ui.menuCountry === cc ? ' picked' : '') });
      const shownFlag = c.flag && c.flag !== cc ? c.flag : cc;
      const badgeStyle = c.color ? { boxShadow: `inset 0 0 0 2px ${c.color}` } : {};
      row.append(el('span', { class: 'mm-cc', style: badgeStyle }, flag(cc,shownFlag)));
      const mid = el('span', { class: 'mm-cname' }, c.name_ru || cc);
      row.append(mid);
      row.append(el('span', { class: 'mm-cgdp' }, c.gdp_bln_usd != null ? `$${fmt(c.gdp_bln_usd, 1)} млрд` : ''));
      row.onclick = () => { ui.menuCountry = cc; renderList(); renderDetail(); };
      row.ondblclick = () => { ui.menuCountry = cc; startGame(); };
      scroller.append(row);
    }
    if (!entries.length) scroller.append(el('div', { class: 'mm-empty' }, 'Страны не найдены. Попробуйте изменить запрос или континент.'));
  };
  const debouncedList = debounce(renderList, 160);
  search.oninput = debouncedList;
  cont.onchange = renderList;

  function renderDetail() {
    detailCol.replaceChildren();
    const cc = ui.menuCountry;
    const c = cc ? catalog[cc] : null;
    if (!c) {
      detailCol.append(el('div', { class: 'mm-empty mm-big' }, 'Выберите страну в списке или нажмите «Выбрать на карте».'));
      const hint = el('div', { class: 'mm-hint' });
      hint.innerHTML = '<b>Совет:</b> начните с крупной экономики или попробуйте малую страну с амбициями. Двойной щелчок по строке сразу начинает игру.';
      detailCol.append(hint);
      return;
    }
    const head = el('div', { class: 'mm-detail-head' });
    const bigFlag = c.flag && c.flag !== cc ? c.flag : cc;
    head.append(el('div', { class: 'mm-cc-big', style: c.color ? { background: c.color, color: '#fff' } : {} }, flag(cc,bigFlag)));
    const htxt = el('div');
    htxt.append(el('h3', {}, c.name_ru || cc));
    htxt.append(el('small', {}, `${c.capital_ru || ''} · ${c.region || ''} · ${c.government_ru || ''}`));
    head.append(htxt);
    detailCol.append(head);
    const grid = el('div', { class: 'mm-detail-grid' });
    const rows = [
      ['Население', c.population != null ? `${fmt(c.population / 1e6, 1)} млн` + (c.population_year ? ` (${c.population_year})` : '') : '—'],
      ['ВВП', c.gdp_bln_usd != null ? `$${fmt(c.gdp_bln_usd, 1)} млрд` + (c.gdp_year ? ` (${c.gdp_year})` : '') : '—'],
      ['ВВП на душу', c.gdp_per_capita != null ? `$${fmt(c.gdp_per_capita, 0)}` : '—'],
      ['Инфляция', c.inflation != null ? fmt(c.inflation, 1) + '%' : '—'],
      ['Безработица', c.unemployment != null ? fmt(c.unemployment, 1) + '%' : '—'],
      ['Долг', c.debt_pct != null ? fmt(c.debt_pct, 1) + '% ВВП' : '—'],
      ['Стабильность', c.stability != null ? fmt(c.stability, 0) + '%' : '—'],
      ['Ожидаемая жизнь', c.life != null ? fmt(c.life, 1) + ' лет' : '—'],
      ['Валюта', c.currency ? `${c.currency} (${c.currency_symbol || ''})` : '—'],
      ['Лидер', c.leader || '—'],
      ['Глава правительства', c.gov_leader || '—'],
    ];
    for (const [k, v] of rows) {
      const d = el('div', { class: 'mm-stat' });
      d.append(el('span', {}, k), el('b', {}, v));
      grid.append(d);
    }
    detailCol.append(grid);
    if ((c.orgs || []).length) detailCol.append(el('div', { class: 'mm-tags' }, ...c.orgs.map(o => el('span', { class: 'mm-tag' }, o))));
    if (c.religions) detailCol.append(el('div', { class: 'mm-note' }, 'Религии: ' + c.religions));
    if (c.industries) detailCol.append(el('div', { class: 'mm-note' }, 'Отрасли: ' + c.industries));
    if ((c.parties || []).length) {
      const p = el('div', { class: 'mm-parties' });
      for (const x of c.parties.slice(0, 6)) p.append(el('span', { class: 'mm-party' }, `${x.name || ''} ${x.support != null ? fmt(x.support, 0) + '%' : ''}`));
      detailCol.append(p);
    }
    if (c.note) detailCol.append(el('div', { class: 'mm-note mm-small' }, c.note));
    if (c.custom) detailCol.append(el('div', { class: 'mm-note mm-small' }, 'Государство создано пользовательским сценарием.'));
    const startRow = el('div', { class: 'mm-start-row' });
    detailCol.append(startRow);
    startRow.append(el('button', { class: 'blue mm-start', onclick: () => startGame() }, `Начать игру за ${c.name_ru || cc} →`));
    detailCol.append(el('div', { class: 'mm-note mm-small' }, `Сценарий: ${scenarios.find(s => s.id === ui.menuScenario)?.name || ui.menuScenario} · сложность: ${difficulties.find(d => d.id === ui.menuDifficulty)?.label || ui.menuDifficulty}`));
  }

  search.oninput = () => { ui.menuSearch = search.value; debouncedList(); };
  renderList();
  renderDetail();
  if (!ccSelectedInCatalog()) ui.menuCountry = null;
  // bind pick banner globally once
  if (!pickBound) {
    pickBound = true;
    let banner = document.getElementById('pickBanner');
    if (!banner) {
      banner = el('div', { id: 'pickBanner', style: { display: 'none' } }, 'Выберите страну на карте — щёлкните по её территории. ', el('button', { onclick: () => { ui.pickCountry = false; banner.style.display = 'none'; openMenu('new'); } }, 'Отмена'));
      document.body.append(banner);
    }
  }
  function ccSelectedInCatalog() { return !!(ui.menuCountry && catalog[ui.menuCountry]); }
}

async function startGame() {
  if (!ui.menuCountry) { toast('Сначала выберите страну'); return; }
  const btn = document.querySelector('.mm-start');
  if (btn) { btn.disabled = true; btn.textContent = 'Создаём мир…'; }
  try {
    const res = await post('/api/game/new', {
      player: ui.menuCountry,
      scenario: ui.menuScenario || 'world2026',
      difficulty: ui.menuDifficulty || 'normal',
      rules: ui.menuRules || {},
    });
    adoptState(res.state);
    ui.lastReport = null;
    ui.pendingActions = null;
    ui.actionText = '';
    ui.activeChat = null;
    ui.activeChatId = null;
    ui.chatPickerOpen = false;
    ui.buildType = null;
    ui.menuOpen = false;
    const root = menuRoot();
    root.style.display = 'none';
    root.innerHTML = '';
    try { window.panel?.(-1); } catch { /* ignore */ }
    const c = ui._menuCatalog?.[ui.menuCountry] || ui.countries?.[ui.menuCountry];
    if (!frameArmy() && c && c.lat != null && c.lon != null) {
      try { M.view?.setView?.([Number(c.lat), Number(c.lon)], 5.6); } catch { /* ignore */ }
    }
    try { window.refresh?.(); } catch { /* ignore */ }
    toast(`Игра начата · ${c?.name_ru || ui.menuCountry}`);
  } catch (e) {
    toast('Не удалось начать игру: ' + errorText(e));
    if (btn) { btn.disabled = false; btn.textContent = 'Начать игру'; }
  }
}
