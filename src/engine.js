import {frameArmy} from "./engine/store.js";
/* MERIDIAN 1.0 — authoritative client entry point.
 * Boots the store, overrides legacy inline handlers with engine-backed panels,
 * wires the canvas map to the local FastAPI backend and renders the main menu.
 */
import {flag} from './engine/flags.js';
import { M, $, el, esc, fmt, toast, errorText, get, post, del } from './engine/api.js';
import {
  ui, adoptState, refreshState, ensureOptions, ensureAi, applyUiScale, saveSettings,
  dateAt, dateIso, dayFromIso, syncInline, currency, playerCountry, regionForZone, scenario,
} from './engine/store.js';
import { panelHead, line, stat, action, note, sectionTitle, money, partyBars, progress, ensureState } from './engine/panels/base.js';
import { chatPanel, advisorPanel, actionsPanel } from './engine/panels/diplomacy.js';
import { economyPanel, politicsPanel, marketPanel } from './engine/panels/economy.js';
import { industryPanel, factoryPanel, buildingPanel, placementPanel } from './engine/panels/industry.js';
import { countriesPanel, dossierPanel, newsPanel, journalPanel, summaryPanel } from './engine/panels/countries.js';
import { armyPanel, unitPanel, moveSelectedTo, stopSelected } from './engine/panels/army.js';
import { timePanel, calendar } from './engine/panels/time.js';
import { technologyPanel } from './engine/panels/technology.js';
import { openMenu, closeMenu, renderMenu } from './engine/menu.js';
import { initMapLayers, maybeRefreshMapData, refreshMapData, setMapLayer, mapLayersState } from './engine/maplayers.js';

const PANEL_TITLES = {
  0: 'Дипломатия', 1: 'Страны', 2: 'Новости', 3: 'Строительство', 4: 'Армия',
  5: 'Экономика', 6: 'Настройки', 7: 'Действия', 8: 'Время', 9: 'Ресурсы и рынок',
  10: 'Поиск города', 11: 'Сводка', 12: 'Наука и технологии',
};

/* ------------------------------------------------------------------------- */
/* Styles                                                                     */
/* ------------------------------------------------------------------------- */
const CSS = `
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes fadein{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
#pickBanner{position:fixed;top:18px;left:50%;transform:translateX(-50%);z-index:60;background:#12303df2;color:#eaf6fa;
  padding:10px 16px;border-radius:30px;box-shadow:0 8px 30px #00101966;border:1px solid #ffffff22;font:13px Inter,Arial;display:none;gap:8px;align-items:center}
#pickBanner button{padding:5px 10px;border-radius:14px;font-size:12px;background:#ffffff18}
#meridianMenu{position:fixed;inset:0;z-index:40;background:radial-gradient(1200px 800px at 18% 12%,#12394dcc,#08151ef2 62%,#050d14fa);
  backdrop-filter:blur(10px);font:13px/1.55 Inter,Arial;color:#eaf3f7;overflow:auto;padding:22px;align-items:flex-start;justify-content:center;animation:fadein .2s ease}
#meridianMenu *{box-sizing:border-box}
.mm-wrap{width:min(1220px,100%);display:flex;flex-direction:column;gap:16px;padding-bottom:20px}
.mm-top{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.mm-brand{display:flex;align-items:baseline;gap:8px}
.mm-brand b{font-size:22px;letter-spacing:2.5px}
.mm-brand span{color:#90b5c4;font-size:12px}
.mm-nav{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.mm-nav button{padding:8px 14px;border-radius:20px;background:#ffffff0e;box-shadow:inset 0 0 0 1px #ffffff14;font-size:12.5px}
.mm-nav button:hover{background:#ffffff1b}
.mm-nav button.blue{background:#2f6f88}
.mm-nav .mm-continue{background:#28657e;font-weight:600}
.mm-version{color:#86a7b5;font-size:11px;padding:0 4px}
.mm-body{background:#0c1a24d9;border:1px solid #ffffff14;border-radius:22px;padding:22px;box-shadow:0 20px 70px #00000055;display:flex;flex-direction:column;gap:12px;min-height:440px}
.mm-title{margin:0 0 2px;font-size:21px;letter-spacing:-.3px}
.mm-hero h1{margin:6px 0 2px;font-size:44px;letter-spacing:6px;font-weight:700;background:linear-gradient(90deg,#eaf7fb,#8fd4c8);-webkit-background-clip:text;background-clip:text;color:transparent}
.mm-sub{margin:0;color:#b9d8e3;font-size:14px}
.mm-desc{margin:6px 0 0;color:#8fafbd;max-width:800px}
.mm-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(252px,1fr));gap:10px;margin-top:8px}
.mm-card{background:#ffffff09;border:1px solid #ffffff16;border-radius:16px;padding:14px 15px}
.mm-card h3{margin:0 0 5px;font-size:15px}
.mm-card.mm-action{cursor:pointer;transition:transform .15s,background .15s,border-color .15s}
.mm-card.mm-action:hover{background:#ffffff13;border-color:#8fd4c855;transform:translateY(-1px)}
.mm-card.mm-current{border-color:#8fd4c855;background:#17334280}
.mm-meta{color:#9cb7c4;font-size:12px;margin-top:2px}
.mm-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.mm-actions button,.mm-save-btns button,.mm-body button:not(.mm-country-row):not(.mm-tag){padding:8px 14px;border-radius:12px;background:#ffffff10;box-shadow:inset 0 0 0 1px #ffffff14;font-size:12.5px}
.mm-actions button:hover,.mm-save-btns button:hover,.mm-body button:not(.mm-country-row):not(.mm-tag):hover{background:#ffffff1c}
.mm-actions button.blue,.mm-save-btns button.blue{background:#2f6f88;box-shadow:inset 0 0 0 1px #ffffff1f}
.mm-actions button.blue:hover,.mm-save-btns button.blue:hover{background:#3a829f}
.mm-foot{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:auto;padding-top:8px;color:#7f9eac;font-size:11px;border-top:1px solid #ffffff0f}
.mm-setup{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end}
.mm-field{display:flex;flex-direction:column;gap:4px;font-size:11.5px;color:#9ebac7;min-width:150px;flex:1 1 170px}
.mm-field input,.mm-field select,.mm-search input,.mm-search select,.mm-body select{padding:8px 10px;border-radius:10px;background:#ffffff0d;border:1px solid #ffffff1a;color:#eef6f9;font:inherit;font-size:12.5px}
.mm-field input[type=range]{padding:0;border:0;background:none}
.mm-field input[type=checkbox]{width:auto}
.mm-scen-desc{font-size:11.5px;color:#8fafbd;flex:1 1 100%}
.mm-rules{display:flex;gap:6px;flex-wrap:wrap}
.mm-check{display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border-radius:20px;background:#ffffff09;border:1px solid #ffffff12;font-size:12px;cursor:pointer}
.mm-check input{accent-color:#77c9bd}
.mm-picker{display:grid;grid-template-columns:minmax(280px,1fr) minmax(300px,1.1fr);gap:14px;min-height:420px}
.mm-country-list,.mm-country-detail{display:flex;flex-direction:column;gap:8px;min-width:0}
.mm-search{display:flex;gap:6px;flex-wrap:wrap}
.mm-search input{flex:1 1 160px;min-width:120px}
.mm-pick-map{padding:8px 11px;border-radius:10px;background:#ffffff10;box-shadow:inset 0 0 0 1px #ffffff14;font-size:12px}
.mm-country-scroll{overflow:auto;max-height:min(52vh,520px);display:flex;flex-direction:column;gap:4px;padding-right:4px;scrollbar-width:thin}
.mm-count{font-size:11px;color:#88a8b6;padding:2px 4px}
.mm-country-row{display:flex;align-items:center;gap:8px;width:100%;text-align:left;padding:7px 9px;border-radius:10px;background:#ffffff07;border:1px solid #ffffff0d;color:#e9f2f6;font:inherit;font-size:12.5px;cursor:pointer}
.mm-country-row:hover{background:#ffffff12}
.mm-country-row.picked{background:#24536a;border-color:#8fd4c877}
.mm-cc{display:inline-flex;align-items:center;justify-content:center;width:29px;height:22px;border-radius:6px;background:#ffffff14;font-size:10.5px;letter-spacing:.5px;flex:0 0 auto;font-weight:600}
.mm-cname{flex:1 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mm-cgdp{font-size:10.5px;color:#8fafbd;flex:0 0 auto}
.mm-country-detail{background:#ffffff06;border:1px solid #ffffff10;border-radius:16px;padding:14px;overflow:auto;max-height:min(60vh,590px)}
.mm-detail-head{display:flex;gap:10px;align-items:center}
.mm-cc-big{width:46px;height:34px;border-radius:9px;background:#25485a;display:flex;align-items:center;justify-content:center;font-weight:700;letter-spacing:1px}
.mm-detail-head h3{margin:0;font-size:18px}
.mm-detail-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px;margin-top:10px}
.mm-stat{background:#ffffff07;border-radius:9px;padding:6px 8px;display:flex;flex-direction:column;gap:1px}
.mm-stat span{font-size:10.5px;color:#88a8b6}
.mm-stat b{font-size:12.5px;font-weight:600}
.mm-tags{display:flex;gap:5px;flex-wrap:wrap;margin-top:8px}
.mm-tag{padding:3px 8px;border-radius:12px;background:#ffffff0e;border:1px solid #ffffff14;font-size:11px;color:#bfdbe6;cursor:default}
.mm-note{font-size:11.5px;color:#93b1bf;margin-top:6px}
.mm-small{font-size:10.8px;color:#7f9eac}
.mm-parties{display:flex;gap:5px;flex-wrap:wrap;margin-top:8px}
.mm-party{background:#ffffff0a;border-radius:7px;padding:3px 7px;font-size:10.5px;color:#c9e2eb}
.mm-start-row{margin-top:12px}
.mm-start{padding:10px 18px!important;border-radius:13px!important;background:#2f7d95!important;font-size:13.5px!important;font-weight:600}
.mm-start:hover{background:#3993af!important}
.mm-empty{font-size:12px;color:#8fafbd;padding:8px 4px}
.mm-big{padding:26px 10px;text-align:center}
.mm-hint{margin-top:10px;padding:10px 12px;border-radius:12px;background:#ffffff07;border:1px solid #ffffff10;color:#9ebac7;font-size:11.5px}
.mm-scen-sub{font-size:12px;color:#9ebac7;margin-bottom:4px}
.mm-scen-layout{display:grid;grid-template-columns:minmax(250px,.95fr) minmax(340px,1.35fr);gap:12px;min-height:420px}
.mm-scen-listcol,.mm-scen-editorcol{display:flex;flex-direction:column;gap:8px;min-width:0}
.mm-scen-coltitle{font-size:11px;letter-spacing:1px;text-transform:uppercase;color:#8fb4c4}
.mm-scen-list{display:flex;flex-direction:column;gap:6px;max-height:min(60vh,600px);overflow:auto;padding-right:4px;scrollbar-width:thin}
.mm-scen-row{background:#ffffff08;border:1px solid #ffffff12;border-radius:12px;padding:8px 10px;display:flex;flex-direction:column;gap:4px}
.mm-scen-row.active{border-color:#8fd4c855;background:#17334270}
.mm-scen-rowhead{display:flex;gap:6px;justify-content:space-between;align-items:baseline;font-size:12.5px}
.mm-scen-badge{font-size:9.5px;padding:2px 7px;border-radius:10px;background:#ffffff12;color:#a9c4d0;white-space:nowrap}
.mm-scen-badge.custom{background:#1d4b45;color:#9fe8d5}
.mm-scen-meta{font-size:10.5px;color:#8fafbd;word-break:break-word}
.mm-scen-desc{font-size:10.8px;color:#a9c2cf}
.mm-scen-rowbtns{display:flex;gap:4px;flex-wrap:wrap;margin-top:2px}
.mm-scen-rowbtns button{padding:4px 9px!important;border-radius:8px!important;font-size:10.8px!important}
.mm-scen-tools button{padding:6px 10px;border-radius:10px;font-size:11.5px}
.mm-scen-form{display:grid;grid-template-columns:repeat(auto-fill,minmax(145px,1fr));gap:6px}
.mm-scen-field{display:flex;flex-direction:column;gap:3px;font-size:10.5px;color:#9ebac7;min-width:0}
.mm-scen-field.wide{grid-column:1/-1}
.mm-scen-field input,.mm-scen-field select,.mm-scen-field textarea{padding:6px 8px;border-radius:8px;background:#ffffff0d;border:1px solid #ffffff1a;color:#eef6f9;font:inherit;font-size:11.5px;box-sizing:border-box;width:100%}
.mm-scen-field textarea{min-height:48px;resize:vertical}
.mm-scen-rules{display:flex;gap:5px;flex-wrap:wrap;align-items:center;font-size:11px;color:#9ebac7}
.mm-scen-jsonlabel{font-size:10.5px;color:#9ebac7}
.mm-scen-json{width:100%;min-height:220px;max-height:44vh;resize:vertical;padding:9px 10px;border-radius:10px;background:#08131b;border:1px solid #ffffff1a;color:#d6e8ef;font:11.5px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre;overflow:auto;box-sizing:border-box}
.mm-scen-result{display:flex;flex-direction:column;gap:3px;font-size:11.5px}
.mm-scen-msg{font-weight:600}
.mm-scen-msg.ok{color:#9fe8d5}
.mm-scen-msg.err{color:#ffb3a8}
.mm-scen-msg.warn{color:#f0c674}
.mm-scen-err{color:#ffb3a8;font-size:11px}
.mm-scen-warn{color:#f0c674;font-size:11px}
@media (max-width:820px){.mm-scen-layout{grid-template-columns:1fr}.mm-scen-list{max-height:260px}}
.mm-save-status{font-size:11.5px;color:#8fafbd}
.mm-save-list{display:flex;flex-direction:column;gap:6px;margin-top:6px;max-height:56vh;overflow:auto;padding-right:4px}
.mm-save-row{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;background:#ffffff07;border:1px solid #ffffff10;border-radius:12px;padding:9px 12px}
.mm-save-row.current{border-color:#8fd4c855;background:#17334270}
.mm-save-info{min-width:180px;flex:1 1 240px}
.mm-save-name{font-weight:600;font-size:13px}
.mm-save-meta{font-size:11px;color:#8fafbd;margin-top:1px}
.mm-save-btns{display:flex;gap:5px;flex-wrap:wrap}
.mm-danger{border-color:#b7564a55!important;color:#ffb3a8}
.mm-section-label{font-size:11px;letter-spacing:1px;text-transform:uppercase;color:#8fb4c4;margin-top:12px}
.mm-form-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}
.mm-checks-row{display:flex;gap:6px;flex-wrap:wrap}
.mm-ai-status{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12px;color:#a9c4d0}
.mm-badge{padding:3px 10px;border-radius:14px;font-size:11px;font-weight:600}
.mm-badge.ok{background:#1c4d44;color:#9fe8d5}
.mm-badge.off{background:#4c2a26;color:#ffc0b5}
.mm-ai-status button{padding:5px 10px!important;font-size:11px!important;border-radius:9px!important}
.mm-ai-test{margin-top:4px;font-size:12px;color:#b5cfda;min-height:20px}
.mm-test-ok{color:#9fe8d5;font-weight:600}
.mm-test-fail{color:#ffb3a8;font-weight:600}
.mm-help{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}
.mm-help-sec{background:#ffffff07;border:1px solid #ffffff10;border-radius:14px;padding:12px 14px}
.mm-help-sec h3{margin:0 0 6px;font-size:13.5px;color:#b7e4ef}
.mm-help-sec ul{margin:0;padding-left:17px;display:flex;flex-direction:column;gap:4px;font-size:12px;color:#b8cfda}
#sectionWrapProgress{display:flex}
section progress{width:100%;height:5px;appearance:none;border:0;border-radius:4px;overflow:hidden;background:#ffffff14}
section progress::-webkit-progress-bar{background:#ffffff12}
section progress::-webkit-progress-value{background:linear-gradient(90deg,#4f97ae,#8fd4c8)}
section progress::-moz-progress-bar{background:#6bb7c4}
section .stat{display:flex;justify-content:space-between;gap:10px;align-items:baseline;padding:5px 0;border-bottom:1px solid #ffffff0a;font-size:12px}
section .stat b{font-weight:600;text-align:right}
section textarea,section input,section select{width:100%;box-sizing:border-box;margin-top:3px}
section input[type=checkbox]{width:auto;margin:0}
section input[type=range]{padding:0}
section label{font-size:11px;color:#9ebac7;display:block;margin-top:6px}
section textarea{min-height:74px;resize:vertical}
section .row{display:flex;gap:6px;flex-wrap:wrap}
section h2{margin:0 0 2px}
#aiAdvisor.ai-off{opacity:.72}
#aiAdvisor.ai-on{box-shadow:0 0 0 2px #8fd4c866,0 5px 16px #04162029}
.unit-card img{background:#0f1c26}
.pill{display:inline-block;padding:2px 8px;border-radius:12px;background:#ffffff10;border:1px solid #ffffff16;font-size:10.5px;color:#bfdbe6}
[hidden]{display:none!important}
@media (max-width:820px){.mm-picker{grid-template-columns:1fr}.mm-country-detail{max-height:none}.mm-hero h1{font-size:32px;letter-spacing:4px}}
@media (prefers-reduced-motion:reduce){#meridianMenu{animation:none}}
`;

function injectStyles() {
  if (document.getElementById('engineStyles')) return;
  const st = el('style', { id: 'engineStyles' }, CSS);
  document.head.append(st);
}

/* ------------------------------------------------------------------------- */
/* UI override: top bar, sidebar, nav                                        */
/* ------------------------------------------------------------------------- */
function setNavCurrent(i) {
  document.querySelectorAll('nav button').forEach((b, j) => b.classList.toggle('current', j === i));
}

let sideBuilt = false;

export function refreshUI() {
  injectStyles();
  const dateNode = $('#date');
  if (dateNode) dateNode.textContent = ui.state ? dateAt(ui.state.day) : 'Нет игры';
  const stats = $('#stats');
  const side = $('aside');
  const st = ui.state;
  if (!st) {
    if (stats) stats.innerHTML = '<span>MERIDIAN</span>';
    if (side) {
      side.replaceChildren();
      side.append(el('h2', {}, 'MERIDIAN'));
      side.append(el('small', {}, 'Игра не запущена. Откройте главное меню, чтобы начать новую игру или загрузить сохранение.'));
      const b = el('button', { class: 'blue', onclick: () => openMenu('main') }, 'Главное меню');
      side.append(b);
    }
    updateAdvisorButton();
    return;
  }
  const pc = st.player_country || {};
  const sym = pc.symbol || '€';
  if (stats) {
    stats.replaceChildren();
    stats.append(el('span', {}, `${sym} ${fmt(pc.cash, 1)} млрд`));
    stats.append(el('span', {}, `${fmt((pc.population || 0) / 1e6, 1)} млн чел.`));
  }
  if (side) {
    side.replaceChildren();
    side.append(el('h2', {}, flag(st.player,pc.flag),pc.name || st.player || ''));
    side.append(el('small', {}, `${pc.capital || ''} · правительство «${pc.government || '—'}»`));
    const gdpLine = el('small', {}, `ВВП ${fmt(pc.gdp, 1)} млрд ${pc.currency || ''} · $${fmt(pc.gdp_usd, 1)} млрд`);
    side.append(gdpLine);
    const cashLine = el('small', {}, `${pc.cash < 0 ? 'Долг' : 'Казна'} ${sym} ${fmt(Math.abs(pc.cash || 0), 1)} млрд · долг ${fmt(pc.debt_pct, 0)}% ВВП`);
    side.append(cashLine);
    side.append(el('small', {}, `Стабильность ${fmt(pc.stability, 0)}% · поддержка ${fmt(pc.gov_support, 0)}% · жизнь ${fmt(pc.life, 1)}`));
    if (st.branch_info) side.append(el('small', { style: { color: '#f0c674' } }, 'Альтернативная ветвь истории'));
    const mkBtn = (label, cb, cls = '') => {
      const b = el('button', { class: cls, onclick: cb }, label);
      side.append(b);
      return b;
    };
    mkBtn('Бюджет и экономика', () => window.panel(5));
    mkBtn('Политика и выборы', () => politicsPanel());
    mkBtn('Строительство', () => window.panel(3));
    mkBtn('Производство', () => factoryPanel());
    mkBtn('Армия', () => window.panel(4));
    mkBtn('Сводка и цели', () => window.panel(11));
    mkBtn('Ресурсы и рынок', () => window.panel(9));
    mkBtn('Наука и технологии', () => window.panel(12));
    mkBtn('☰ Главное меню', () => openMenu('main'));
  }
  updateAdvisorButton();
}

function updateAdvisorButton() {
  const btn = document.getElementById('aiAdvisor');
  if (!btn) return;
  const ok = !!ui.aiStatus?.ok;
  btn.classList.toggle('ai-on', ok);
  btn.classList.toggle('ai-off', !ok);
  btn.title = ok ? 'Советник (локальная модель доступна)' : 'Советник (локальная модель недоступна — ответ по правилам)';
}

/* ------------------------------------------------------------------------- */
/* Panel dispatcher                                                          */
/* ------------------------------------------------------------------------- */
function settingsPanel() {
  if (!ensureState()) return;
  const b = panelHead('Настройки', 'Локальный движок · данные на этом компьютере');
  const ai = ui.aiStatus;
  stat('Ollama', ai?.ok ? `доступна · ${ai.url || ''} · моделей ${(ai.models || []).length}` : 'недоступна · доступны правила');
  stat('Модель', ui.aiSettings?.settings?.model || '—');
  stat('Режим ИИ', ui.aiSettings?.settings?.mode || '—');
  const row = el('div', { class: 'row', style: { marginTop: '8px' } });
  b.append(row);
  action(row, 'ИИ и Ollama', () => openMenu('ai'), 'blue');
  action(row, 'Интерфейс и масштаб', () => openMenu('settings'));
  action(row, 'Сохранения и импорт', () => openMenu('saves'));
  const row2 = el('div', { class: 'row', style: { marginTop: '6px' } });
  b.append(row2);
  action(row2, ui.settings.autosave ? 'Автосохранение: вкл' : 'Автосохранение: выкл', () => {
    ui.settings.autosave = !ui.settings.autosave;
    saveSettings();
    settingsPanel();
  });
  action(row2, 'Подписи на карте: ' + (M.s?.labels !== false ? 'вкл' : 'выкл'), () => {
    if (M.s) M.s.labels = !(M.s.labels !== false);
    try { M.redraw?.(); } catch { /* ignore */ }
    settingsPanel();
  });
  action(row2, 'Проверить ИИ сейчас', async () => {
    try { ui.aiStatus = await get('/api/ai/status'); ui.aiSettings = await get('/api/ai/settings'); }
    catch (e) { toast(errorText(e)); }
    updateAdvisorButton();
    settingsPanel();
  });
  const row3 = el('div', { class: 'row', style: { marginTop: '6px' } });
  b.append(row3);
  action(row3, 'Главное меню', () => openMenu('main'));
  action(row3, 'Справка', () => openMenu('help'));
  note('Все изменения сохраняются в локальную базу SQLite. Автосохранение выполняется сервером после каждого действия; настройки интерфейса и масштаб хранятся в браузере.');
}

function citySearchPanel() {
  if (!ensureState()) return;
  const b = panelHead('Поиск города', 'Найдите город и покажите его на карте');
  const inp = el('input', { placeholder: 'Название города (латиницей), например Berlin', id: 'cityQuery' });
  b.append(inp);
  const list = el('div', { style: { marginTop: '6px' } });
  b.append(list);
  const places = M.places || [];
  const render = () => {
    list.replaceChildren();
    const q = inp.value.toLowerCase().trim();
    const rows = q
      ? places.filter(([p, x, y, n, en, cc]) => String(n || '').toLowerCase().includes(q) || String(en || '').toLowerCase().includes(q))
      : places.filter(([p]) => p > 1000000).slice(0, 24);
    const sorted = rows.slice().sort((a, c) => (c[0] || 0) - (a[0] || 0)).slice(0, 30);
    if (!sorted.length) { list.append(el('small', {}, 'Города не найдены. Попробуйте латинское название.')); return; }
    for (const [p, x, y, n, en, cc] of sorted) {
      const btn = el('button', { style: { display: 'block', width: '100%', textAlign: 'left', margin: '3px 0' } });
      btn.append(el('div', {}, `${n}${en && en !== n ? ' · ' + en : ''}`));
      btn.append(el('small', {}, `${cc || ''} · ${fmt(p, 0)} чел.`));
      btn.onclick = () => {
        try { M.view?.setView?.([Number(y), Number(x)], p > 3000000 ? 10.2 : p > 500000 ? 9.6 : 9); } catch { /* ignore */ }
        window.panel(-1);
      };
      list.append(btn);
    }
  };
  inp.oninput = render;
  render();
  const row = el('div', { class: 'row', style: { marginTop: '8px' } });
  b.append(row);
  action(row, 'Весь мир', () => {
    try { M.view?.setView?.([20, 0], Math.max(1, Math.log2(window.innerWidth / 256))); } catch { /* ignore */ }
    window.panel(-1);
  });
}

function regionPanel(zone, lon, lat) {
  if (!ensureState()) return;
  const st = ui.state;
  const region = regionForZone(zone.i);
  M.regionChoice = zone;
  try { M.redraw?.(); } catch { /* ignore */ }
  const b = panelHead(region?.name || zone.name || 'Регион', `${playerCountry()?.name || st.player} · ${zone.cc || ''}`);
  if(['Донецкая область','Луганская область','Херсонская область','Запорожская область'].includes(zone.name))note('Пунктир · регион Украины с оккупированными территориями. Контур обозначает область целиком, без линии фронта.');
  if(['Автономная Республика Крым','Севастополь'].includes(zone.name))note('Крым · международно признанная территория Украины. Фактический контроль России с 2014 г.');
  if (region) {
    if(region.name==='Брянская область')stat('Брянск · город, 2025','372 123 чел.');
    else if(region.cities?.length)stat(region.cities[0][0]+' · город, справочно',fmt(region.cities[0][1],0));
    if (region.population != null) stat('Регион · оценка', `${fmt(region.population / 1e6, 2)} млн чел.` + (region.capital ? ` · центр ${region.capital}` : ''));
    if (region.gdp != null) stat('ВРП', `${money(region.gdp, 1)}${region.gdp_share != null ? ' · ' + fmt(region.gdp_share * 100, 1) + '% страны' : ''}`);
    if (region.unemployment != null || region.life != null) stat('Безработица / жизнь', `${fmt(region.unemployment, 1)}% · ${fmt(region.life, 1)}`);
    if (region.mood != null || region.stability != null) stat('Настроение / образование', `${fmt(region.mood ?? region.stability, 0)}% · ${fmt(region.education, 0)}`);
    if (region.healthcare != null || region.infrastructure != null) stat('Медицина / инфраструктура', `${fmt(region.healthcare, 0)} · ${fmt(region.infrastructure, 0)}`);
    if (region.industry != null || region.power != null) stat('Промышленность / энергия', `${fmt(region.industry, 1)} · ${fmt(region.power, 0)}`);
    if ((region.history || []).length) {
      sectionTitle('История региона');
      for (const h of region.history.slice(0, 5)) line(String(h.text || h), true);
    }
  } else {
    note('Нет данных региона.');
  }
  const buildings = (st.buildings || []).filter(x => region && x.region === region.id || (zone.i != null && x.region && st.regions[x.region]?.zone === zone.i));
  sectionTitle('Объекты в регионе', String(buildings.length));
  if (!buildings.length) note('Объектов пока нет.');
  for (const bl of buildings.slice(0, 30)) {
    const btn = el('button', { style: { display: 'block', width: '100%', textAlign: 'left', margin: '3px 0' }, onclick: () => buildingPanel(bl.id) });
    btn.append(el('div', {}, `${bl.type_name || bl.name}${bl.status === 'building' ? ' · строится ' + Math.round((bl.progress || 0) * 100) + '%' : ''}${bl.paused ? ' · пауза' : ''}`));
    if (bl.status === 'building') btn.append(progress(Math.round((bl.progress || 0) * 100)));
    btn.append(el('small', {}, `${bl.status_label || bl.status}${bl.status === 'building' ? ' · ' + bl.days_left + ' дн.' : ''} · ур. ${bl.level || 1}`));
    b.append(btn);
  }
  const row = el('div', { class: 'row', style: { marginTop: '8px' } });
  b.append(row);
  if (region) {
    action(row, 'Построить в регионе', () => {
      ui.buildRegion = region.id;
      ui.buildType = null;
      window.panel(3);
    }, 'blue');
  }
  action(row, 'Страна: досье', () => dossierPanel(zone.cc || st.player));
  action(row, 'Закрыть', () => window.panel(-1));
  note('Кликните по проекту в разделе «Строительство», затем укажите точку на карте или разместите объект в центре региона.');
}

function panel(i) {
  injectStyles();
  const idx = Number(i);
  if (!Number.isFinite(idx) || idx < 0) {
    ui.panel = -1;
    const box = document.querySelector('section');
    if (box) { box.innerHTML = ''; box.scrollTop = 0; }
    setNavCurrent(-1);
    M.regionChoice = null;
    M.building = null;
    try { M.redraw?.(); } catch { /* ignore */ }
    return;
  }
  ui.panel = idx;
  setNavCurrent(idx <= 9 ? idx : -1);
  if (!ui.state) {
    const b = panelHead('Нет активной игры', 'Начните новую игру или загрузите сохранение.');
    action(b, 'Главное меню', () => openMenu('main'), 'blue');
    return;
  }
  M.building = null;
  switch (idx) {
    case 0: chatPanel(); break;
    case 1: countriesPanel(); break;
    case 2: newsPanel(); break;
    case 3: industryPanel(); break;
    case 4: armyPanel(); break;
    case 5: economyPanel(); break;
    case 6: settingsPanel(); break;
    case 7: actionsPanel(); break;
    case 8: timePanel(); break;
    case 9: marketPanel(); break;
    case 10: citySearchPanel(); break;
    case 11: summaryPanel(); break;
    case 12: technologyPanel(); break;
    default: panelHead(PANEL_TITLES[idx] || 'Панель');
  }
  maybeRefreshMapData();
}

/* ------------------------------------------------------------------------- */
/* Map handlers                                                               */
/* ------------------------------------------------------------------------- */
function locateHandler(e) {
  if (!ui.ready) return;
  if (ui.menuOpen) return;
  let geo;
  try { geo = M.geoAt(e.clientX, e.clientY); } catch { return; }
  const lon = geo.lon, lat = geo.lat;
  const zone = typeof window.zoneAt === 'function' ? window.zoneAt(lon, lat) : null;

  if (ui.pickCountry) {
    if (zone && zone.cc) {
      ui.pickCountry = false;
      const banner = document.getElementById('pickBanner');
      if (banner) banner.style.display = 'none';
      ui.menuCountry = zone.cc;
      openMenu('new');
    } else {
      toast('Щёлкните по территории страны');
    }
    return;
  }

  if (ui.buildType) {
    if (!ensureState()) return;
    const cc = ui.state.player;
    if (!zone || zone.cc !== cc) { toast('Размещать объекты можно только на территории своей страны'); return; }
    const region = regionForZone(zone.i);
    if (!region) { toast('Не удалось определить регион'); return; }
    ui.buildRegion = region.id;
    placementPanel(ui.buildType, lon, lat, region.id);
    return;
  }

  if (!ensureState()) return;

  // Building under cursor (only when zoomed in close enough to see markers).
  const zoom = Number(M.camera?.zoom || 0);
  if (zoom >= 8.2) {
    const tol = Math.max(0.015, 0.55 / Math.pow(2, zoom - 6));
    const hit = (ui.state.buildings || []).find(b => b.lon != null && b.lat != null
      && Math.abs(Number(b.lon) - lon) <= tol * 1.4 && Math.abs(Number(b.lat) - lat) <= tol);
    if (hit) { buildingPanel(hit.id); return; }
  }

  if (!zone) {
    M.regionChoice = null;
    try { M.redraw?.(); } catch { /* ignore */ }
    return;
  }
  if (zone.cc && zone.cc !== ui.state.player) {
    M.regionChoice = null;
    try { M.redraw?.(); } catch { /* ignore */ }
    dossierPanel(zone.cc);
    return;
  }
  regionPanel(zone, lon, lat);
}

function bindMap() {
  const mapEl = document.getElementById('map');
  if (!mapEl) return;
  mapEl.oncontextmenu = async (e) => {
    e.preventDefault();
    if (!ui.ready || ui.menuOpen) return;
    if (!ensureState()) return;
    if (ui.buildType) { ui.buildType = null; toast('Размещение отменено'); window.panel(3); return; }
    const geo = M.geoAt(e.clientX, e.clientY);
    const sel = M.selected;
    if (!sel || !sel.size) { toast('Сначала выберите формирование, затем правой кнопкой задайте маршрут'); return; }
    await moveSelectedTo(geo.lon, geo.lat);
  };
}

/* ------------------------------------------------------------------------- */
/* Global bindings and boot                                                   */
/* ------------------------------------------------------------------------- */
function bindGlobals() {
  window.refresh = refreshUI;
  window.panel = panel;
  window.dateAt = (d) => dateAt(d);
  window.dossier = (cc) => dossierPanel(cc);
  window.countries = () => countriesPanel();
  window.economy = () => economyPanel();
  window.politics = () => politicsPanel();
  window.industry = () => industryPanel();
  window.factory = () => factoryPanel();
  window.market = () => marketPanel();
  window.journal = () => journalPanel();
  window.calendar = () => timePanel();
  window.missions = () => summaryPanel();
  window.armyMenu = () => armyPanel();
  window.unitPanel = (ids) => unitPanel(ids);
  window.advisorPanel = () => advisorPanel();
  window.actionsPanel = () => actionsPanel();
  window.technology = () => technologyPanel();
  window.setMapLayer = (id) => setMapLayer(id);
  window.openMenu = (view) => openMenu(view || 'main');
  window.closeMenu = () => closeMenu();
  window.locate = locateHandler;
  try {
    window.MAIChat = window.MAIChat || {};
    window.MAIChat.chatView = () => chatPanel();
    window.MAIChat.countryDossier = (cc) => dossierPanel(cc);
    window.MAIChat.startBuild = () => industryPanel();
  } catch { /* ignore */ }
  window.MEngine = {
    openMenu, closeMenu, renderMenu, refreshUI, panel,
    economy: economyPanel, politics: politicsPanel, market: marketPanel,
    industry: industryPanel, factory: factoryPanel,
    journal: journalPanel, summary: summaryPanel, time: timePanel,
    technology: technologyPanel, mapLayers: mapLayersState, refreshMapData, setMapLayer,
    ui,
  };

  // Add the 13th nav button for science and technology.
  const nav = document.querySelector('nav');
  if (nav && !nav.querySelector('button[data-panel="12"]')) {
    const nb = el('button', { dataset: { panel: '12' }, onclick: () => panel(12) });
    nb.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6"/><path d="M10 3v6l-5.2 9.2A2 2 0 0 0 6.5 21h11a2 2 0 0 0 1.7-2.8L14 9V3"/><path d="M7.6 15h8.8"/></svg>';
    nav.append(nb);
  }

  // Update nav tooltips to match authoritative panels.
  document.querySelectorAll('nav button').forEach((b, j) => {
    if (PANEL_TITLES[j] !== undefined) {
      b.title = PANEL_TITLES[j];
      b.setAttribute('aria-label', PANEL_TITLES[j]);
    }
  });

  const keyHandler = (e) => {
    if (e.key !== 'Escape') return;
    const t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT')) return;
    if (ui.menuOpen) {
      if (ui.menuView !== 'main') { ui.menuView = 'main'; renderMenu(); }
      else if (ui.state) closeMenu();
      return;
    }
    if (ui.pickCountry) {
      ui.pickCountry = false;
      const banner = document.getElementById('pickBanner');
      if (banner) banner.style.display = 'none';
      openMenu('new');
      return;
    }
    if (ui.buildType) { ui.buildType = null; window.panel(3); return; }
    if (ui.panel >= 0) window.panel(-1);
  };
  window.addEventListener('keydown', keyHandler);
}

async function boot() {
  injectStyles();
  applyUiScale();
  bindGlobals();
  bindMap();
  initMapLayers();
  window.addEventListener('meridian:state', () => { try { maybeRefreshMapData(); } catch { /* ignore */ } });
  // Date click opens time panel; handled by inline onclick="panel(8)".

  // Load metadata in parallel; tolerate failures so the menu still opens.
  await Promise.allSettled([ensureOptions(), ensureAi()]);
  updateAdvisorButton();

  let loaded = null;
  let hasActive = true;
  try {
    const health = await get('/api/health');
    if (health && health.active_game === false) hasActive = false;
  } catch { /* ignore */ }
  if (hasActive) {
    try {
      loaded = await get('/api/game/state');
    } catch (e) {
      if (e.status !== 404) console.warn('MERIDIAN: state load failed', e);
    }
  }
  if (loaded) {
    adoptState(loaded);
    try { window.refresh?.(); } catch { /* ignore */ }
    const c = loaded.player_country;
    if (c) {
      const cat = (await Promise.allSettled([import('./engine/store.js').then(m => m.loadCountriesCatalog())]))[0];
      const ccInfo = cat?.status === 'fulfilled' ? cat.value?.[loaded.player] : null;
      if (!frameArmy() && ccInfo?.lat != null && ccInfo?.lon != null) {
        try { M.view?.setView?.([Number(ccInfo.lat), Number(ccInfo.lon)], 5.8); } catch { /* ignore */ }
      }
    }
    ui.ready = true;
  } else {
    // No active game: ensure legacy UI doesn't display stale dummy state.
    syncInline(null);
    try { window.refresh?.(); } catch { /* ignore */ }
    ui.ready = true;
    openMenu('main');
  }
}

// Expose a small debug/automation surface for Playwright tests.
window.MERIDIAN = { ui, api: { get, post, del }, panel, refreshUI, openMenu, closeMenu, mapLayers: mapLayersState, refreshMapData, setMapLayer };

boot().catch((e) => {
  console.error('MERIDIAN boot error', e);
  const root = document.getElementById('meridianMenu');
  if (root) {
    root.style.display = 'flex';
    root.innerHTML = '';
    root.append(el('div', { class: 'mm-wrap' }, el('div', { class: 'mm-body' },
      el('h2', {}, 'Ошибка запуска'),
      el('div', {}, errorText(e)),
      el('div', { style: { marginTop: '10px' } }, 'Проверьте, что локальный сервер MERIDIAN запущен, и обновите страницу.'))));
  }
  ui.ready = true;
});
