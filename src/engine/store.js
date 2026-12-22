/* MERIDIAN 1.0 — authoritative state store and mapping into the canvas UI. */
import {flagUrl} from './flags.js';
import { M, get, toast } from './api.js';

export const EPOCHS = {
  world2027: Date.UTC(2027,0,1),
  world2026: Date.UTC(2026, 0, 1),
  world2024: Date.UTC(2024, 5, 1),
};
export const DAY_MS = 86400000;

const SETTINGS_KEY = 'meridian_ui_settings';

export function loadSettings() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') || {}; } catch { saved = {}; }
  return {
    uiScale: Number(saved.uiScale) || 100,
    animations: saved.animations !== false,
    autosave: saved.autosave !== false,
  };
}

export const ui = {
  state: null,
  options: null,
  countries: null,
  aiStatus: null,
  aiSettings: null,
  settings: loadSettings(),
  panel: -1,
  buildType: null,
  buildRegion: null,
  pendingActions: null,
  actionText: '',
  actionUseAi: undefined,
  actionRes: null,
  actionExplain: null,
  actionIdeas: null,
  actionNotice: '',
  actionCapabilities: null,
  actionStateSaveId: null,
  editingDraftId: null,
  actionBusy: false,
  actionRequestId: null,
  actionAbort: null,
  actionResults: null,
  lastReport: null,
  lastRequest: null,
  chatTab: 'chats',
  activeChatId: null,
  activeChat: null,
  chatPickerOpen: false,
  chatPicks: new Set(),
  chatBusy: false,
  chatAbort: null,
  chatRequestId: null,
  advisorBusy: false,
  advisorAbort: null,
  advisorRequestId: null,
  advanceBusy: false,
  busy: false,
  ready: false,
  pickCountry: false,
  menuOpen: false,
  menuView: 'main',
  menuCountry: null,
  menuSearch: '',
  menuContinent: '',
  menuScenario: 'world2026',
  menuDifficulty: 'normal',
  menuRules: { historical: true, alternate_history: false, sandbox: false },
};

export function saveSettings() {
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(ui.settings)); } catch { /* ignore */ }
  applyUiScale();
}

export function applyUiScale() {
  const pct = Math.max(80, Math.min(140, Number(ui.settings.uiScale) || 100));
  document.documentElement.style.fontSize = (13 * pct / 100) + 'px';
}

export function scenario() {
  return ui.state?.scenario || 'world2026';
}

function startDateEpoch(iso) {
  if (!iso) return null;
  const t = Date.parse(String(iso).slice(0, 10) + 'T00:00:00Z');
  return Number.isNaN(t) ? null : t;
}

export function scenarioDef(id = null) {
  const sid = id || scenario();
  const stateDef = ui.state && ui.state.scenario === sid ? ui.state : null;
  const listDef = (ui.options?.scenarios || []).find(s => s.id === sid) || null;
  return { ...(listDef || {}), ...(stateDef ? { start_date: stateDef.start_date || listDef?.start_date } : {}) };
}

export function epochFor(sc = null) {
  const sid = sc || scenario();
  if (ui.state && ui.state.scenario === sid) {
    const ep = startDateEpoch(ui.state.start_date);
    if (ep != null) return ep;
  }
  const def = (ui.options?.scenarios || []).find(s => s.id === sid);
  const ep2 = startDateEpoch(def?.start_date);
  if (ep2 != null) return ep2;
  return EPOCHS[sid] || EPOCHS.world2026;
}

export function dateAt(day, sc = scenario()) {
  const epoch = epochFor(sc);
  try {
    return new Date(epoch + Number(day || 0) * DAY_MS).toLocaleDateString('ru', {
      day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC',
    });
  } catch {
    return '—';
  }
}

export function dateIso(day, sc = scenario()) {
  const epoch = epochFor(sc);
  return new Date(epoch + Number(day || 0) * DAY_MS).toISOString().slice(0, 10);
}

export function dayFromIso(iso, sc = scenario()) {
  const epoch = epochFor(sc);
  const t = Date.parse(String(iso).slice(0, 10) + 'T00:00:00Z');
  if (Number.isNaN(t)) return null;
  return Math.round((t - epoch) / DAY_MS);
}

export function player() {
  return ui.state?.player || null;
}

export function playerCountry() {
  return ui.state?.player_country || null;
}

export function countryName(cc) {
  return ui.state?.countries?.[cc]?.name || ui.countries?.[cc]?.name_ru || cc || '—';
}

export function currency() {
  return playerCountry()?.symbol || '€';
}

export function regionForZone(zoneIndex) {
  const regions = ui.state?.regions || {};
  for (const [rid, r] of Object.entries(regions)) {
    if (Number(r.zone) === Number(zoneIndex)) return { ...r, id: rid };
  }
  return null;
}

export function regionById(rid) {
  return ui.state?.regions?.[rid] || null;
}

export function buildingById(bid) {
  return (ui.state?.buildings || []).find(b => b.id === bid) || null;
}

export function chatById(chatId) {
  if (ui.activeChat?.id === chatId) return ui.activeChat;
  return (ui.state?.chats || []).find(c => c.id === chatId) || null;
}

export function unitById(id) {
  return (ui.state?.units || []).find(u => u.id === id) || null;
}

export const KIND_LABEL = {
  infantry: 'Пехота', tank: 'Танки', apc: 'Бронемашины', artillery: 'Артиллерия и ПВО',
  aircraft: 'Авиация', helicopter: 'Вертолёты', missile: 'Ракеты', ship: 'Флот',
  drone: 'Беспилотники', air_defense: 'ПВО', launcher: 'Мобильные пусковые',
  missile_silo: 'Шахтные комплексы',
};
export const KIND_TYPE = {
  infantry: 'Пехота', tank: 'Танки', apc: 'Бронемашины', artillery: 'Артиллерия и ПВО',
  aircraft: 'Самолёты', helicopter: 'Вертолёты', missile: 'Артиллерия и ПВО', ship: 'Флот',
};
export function photoKey(kind) {
  const item=ui.state?.production?.items?.find(it=>it.recipe===kind);
  const local=item?.variants?.[0]?.photo;
  if(local)return local;
  const key='generic_'+kind;
  if(!M.catalog[key])Object.defineProperty(M.catalog,key,{value:[KIND_LABEL[kind]||kind,KIND_TYPE[kind]||'Пехота']});
  return key;
}

/* Map an authoritative client_state into the legacy inline state used by the canvas renderer. */
export function syncInline(st) {
  const s = M.s;
  if (!s) return;
  const pc = st?.player_country || null;
  const buildings = st?.buildings || [];
  s._state = st || null;
  s.scenario = st?.scenario || 'world2026';
  s.playerCountry = st?.player || null;
  s.playerCountryName = pc?.name || '';
  s.day = Number(st?.day || 0);
  s.dateLabel = st?.date_label || '';
  s.cash = Number(pc?.cash || 0);
  const steel = pc?.resources?.steel?.stock;
  s.steel = steel == null ? 0 : Math.round(Number(steel));
  s.policy = {
    ...(s.policy || {}),
    tax: Number(pc?.tax || 0),
    gdp: Number(pc?.gdp || 0),
    life: Number(pc?.life || 0),
    stability: Number(pc?.stability || 0),
    vote: Number(pc?.gov_support || 0),
    election: Number(pc?.election_day || 0),
    party: pc?.government || '',
    def: Number(pc?.spending?.def || 0),
    social: Number(pc?.spending?.social || 0),
    health: Number(pc?.spending?.health || 0),
    edu: Number(pc?.spending?.edu || 0),
    market: 0,
  };
  s.labels = s.labels !== false;
  s.sites = buildings
    .filter(b => b.status === 'building' || b.status === 'active')
    .map(b => ({
      id: b.id,
      x: Number(b.lon),
      y: Number(b.lat),
      i: st?.regions?.[b.region]?.zone ?? -1,
      kind: Number.isFinite(Number(b.legacy_kind)) ? Number(b.legacy_kind) : 0,
      end: b.status === 'building' ? s.day + Number(b.days_left || 0) : undefined,
      label: b.name || b.type_name,
      building: b,
    }));
  for(const u of st?.units||[]) if(u.photo && !M.catalog[u.photo]) Object.defineProperty(M.catalog,u.photo,{value:[u.name,KIND_TYPE[u.kind]]});
  s.conflicts = st?.conflicts || {};
  const previews = new Map();
  for (const plan of st?.plans || []) {
    const {name, body} = plan.action || {};
    if (name !== '_units_move' && name !== '_units_stop') continue;
    for (const id of body?.unit_ids || []) {
      const goal = plan.route_preview?.[String(id)];
      previews.set(id, name === '_units_stop' ? null :
        goal === undefined ? {lon: body.lon, lat: body.lat, path: []} : goal);
    }
  }
  s.forces = (st?.units || []).map(u => {
    const goal = previews.has(u.id) ? previews.get(u.id) : u.goal;
    const cc=u.country||st.player;
    const country=st.countries?.[cc]||(cc===st.player?st.player_country:null);
    const flag=country?.flag||cc;
    return {
      id: u.id, country:cc, flag, flagSrc:flagUrl(cc,flag),
      k: u.photo || photoKey(u.kind),
      quantity: u.quantity || 1,
      kind: u.kind,
      x: Number(u.lon),
      y: Number(u.lat),
      hp: Number(u.hp ?? 100),
      tag: u.name || KIND_LABEL[u.kind] || 'Формирование',
      status: u.status,
      goal: goal ? {
        x: Number(goal.lon), y: Number(goal.lat),
        eta_days: goal.eta_days, attack: false,
        path: (goal.path || []).map(point => ({x: Number(point.lon), y: Number(point.lat)})),
      } : undefined,
    };
  });
  s.news = (st?.news || []).map(n => `${n.date_label || n.date || ''} · ${n.title || n.text || ''}`);
  s.bulletins = s.news.slice();
  s.summary = st?.summary || null;
  s.meta = st?.meta || null;
  s.trade = (st?.agreements || []).filter(a => a.status === 'active' && a.type === 'trade').map(a => a.title);
  s.pact = (st?.agreements || []).filter(a => a.status === 'active' && a.type !== 'trade').map(a => a.title);
  // Drop selected unit ids that no longer exist in the new state.
  try {
    const sel = M.selected;
    if (sel && typeof sel.forEach === 'function') {
      const alive = new Set(s.forces.map(u => u.id));
      for (const id of [...sel]) if (!alive.has(id)) sel.delete(id);
    }
  } catch { /* ignore */ }
}

export function adoptState(st) {
  if (!st) return;
  if(ui.state?.save_id !== st.save_id) {
    ui.replacePlan=null;
    ui.planRegions = [];
    ui.planPartner = '';
  }
  ui.planRegions = (ui.planRegions || []).filter(id=>st.regions?.[id]);
  for(const z of M.zones || []) {
    z.originalCountry ??= z.cc;
    z.cc = st.owner_changes?.[z.i] || z.originalCountry;
  }
  ui.state = st;
  syncInline(st);
  try { window.dispatchEvent(new CustomEvent('meridian:state', { detail: st })); } catch { /* ignore */ }
  try { M.redraw(); } catch { /* ignore */ }
}

export async function refreshState() {
  try {
    const st = await get('/api/game/state');
    adoptState(st);
    return st;
  } catch (e) {
    if (e.status === 404) {
      ui.state = null;
      syncInline(null);
      try { M.redraw(); } catch { /* ignore */ }
      return null;
    }
    throw e;
  }
}

export async function loadCountriesCatalog() {
  if (ui.countries) return ui.countries;
  try {
    const data = await get('/api/countries');
    ui.countries = data.countries || {};
  } catch (e) {
    toast('Не удалось загрузить список стран: ' + e.message);
    ui.countries = {};
  }
  return ui.countries;
}

export async function ensureOptions() {
  if (ui.options) return ui.options;
  try { ui.options = await get('/api/options'); } catch { ui.options = null; }
  return ui.options;
}

export async function ensureAi() {
  if (!ui.aiStatus) {
    try { ui.aiStatus = await get('/api/ai/status'); } catch (e) { ui.aiStatus = { ok: false, error: e.message, models: [] }; }
  }
  if (!ui.aiSettings) {
    try { ui.aiSettings = await get('/api/ai/settings'); } catch { ui.aiSettings = null; }
  }
  return ui.aiStatus;
}

export function aiAvailable() {
  return !!ui.aiStatus?.ok;
}

export function rerender() {
  try { window.refresh?.(); } catch (e) { console.warn(e); }
  try { window.panel?.(ui.panel); } catch (e) { console.warn(e); }
}

export function activeCountryNames() {
  return (ui.state?.countries && Object.fromEntries(Object.entries(ui.state.countries).map(([cc, c]) => [cc, c.name]))) || {};
}

// Frame the deployed force using the same Mercator projection as the map.
export function frameArmy() {
  const units=ui.state?.units||[];
  if(units.length<4 || !M.view)return false;
  const ref=units[0].lon;
  const xs=units.map(u=>ref+((u.lon-ref+540)%360)-180);
  const ys=units.map(u=>M.py(Math.max(-84,Math.min(84,u.lat)))/M.N);
  const left=Math.min(...xs), right=Math.max(...xs);
  const top=Math.min(...ys), bottom=Math.max(...ys);
  const lat=Math.atan(Math.sinh(Math.PI*(1-top-bottom)))*180/Math.PI;
  const zoom=Math.log2(Math.min(innerWidth*.74/(256*Math.max(.001,(right-left)/360)),innerHeight*.70/(256*Math.max(.001,bottom-top))));
  M.view.setView([lat,(left+right)/2],Math.max(1,Math.min(7,zoom)));
  return true;
}
