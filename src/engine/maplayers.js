/* MERIDIAN 1.0 — 18 informational map layers drawn over the same basemap.
 * Layer data comes from /api/map/data; the overlay keeps the atlas, labels,
 * borders and controls untouched and only adds a translucent thematic tint.
 */
import { M, el, fmt, get, toast, errorText } from './api.js';
import { ui, scenario } from './store.js';

const Z_FIELDS_FALLBACK = {
  cc: 0, population: 1, area: 2, gdp: 3, life: 4, education: 5, healthcare: 6,
  industry: 7, power: 8, infrastructure: 9, ecology: 10, mood: 11, resources: 12,
  construction: 13, unemployment: 14,
};

const FALLBACK_LAYERS = [
  { id: 'political', name: 'Политическая карта', short: 'Политическая', kind: 'category' },
  { id: 'regions', name: 'Административные регионы', short: 'Регионы', kind: 'category' },
  { id: 'population', name: 'Население', short: 'Население', kind: 'numeric', unit: 'чел.', scale: 'log' },
  { id: 'density', name: 'Плотность населения', short: 'Плотность', kind: 'numeric', unit: 'чел./км²', scale: 'log' },
  { id: 'economy', name: 'Экономика', short: 'Экономика', kind: 'numeric', unit: 'млрд $', scale: 'log' },
  { id: 'gdp_regions', name: 'ВВП регионов', short: 'ВВП регионов', kind: 'numeric', unit: 'млрд', scale: 'log' },
  { id: 'quality', name: 'Уровень жизни', short: 'Уровень жизни', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'industry', name: 'Промышленность', short: 'Промышленность', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'resources', name: 'Ресурсы', short: 'Ресурсы', kind: 'numeric', unit: '0–100', scale: 'log' },
  { id: 'power', name: 'Электроэнергия', short: 'Электроэнергия', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'transport', name: 'Транспорт', short: 'Транспорт', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'trade', name: 'Торговля', short: 'Торговля', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'relations', name: 'Дипломатические отношения', short: 'Отношения', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'blocs', name: 'Международные союзы', short: 'Союзы', kind: 'category' },
  { id: 'support', name: 'Политическая поддержка', short: 'Поддержка', kind: 'numeric', unit: '0–100', scale: 'linear' },
  { id: 'construction', name: 'Строительство', short: 'Строительство', kind: 'numeric', unit: 'объектов', scale: 'linear' },
  { id: 'ecology', name: 'Экология', short: 'Экология', kind: 'numeric', unit: '0–100', scale: 'linear' },
  {id:'military',name:'Военные подразделения',short:'Армия',kind:'category'},
];

const state = {
  active: 'off',
  defs: [],
  data: null,
  loading: false,
  pending: false,
  lastFetch: 0,
  lastSig: '',
  error: null,
  timer: null,
  ctl: null,
  select: null,
  legend: null,
  status: null,
};

const LAYER_CSS = `
#mapLayerCtl{position:fixed;top:72px;left:50%;transform:translateX(-50%);z-index:18;display:flex;flex-direction:column;gap:5px;
  align-items:center;max-width:min(560px,calc(100vw - 760px));min-width:220px;font:11.5px/1.4 Inter,Arial;color:#e7f2f7;pointer-events:auto}
#mapLayerCtl .ml-bar{display:flex;align-items:center;gap:7px;background:#101d29f2;border:1px solid #ffffff1c;border-radius:18px;
  padding:5px 9px 5px 12px;box-shadow:0 5px 16px #04162029,inset 0 0 0 1px #ffffff17;backdrop-filter:blur(14px)}
#mapLayerCtl .ml-title{font-size:10.5px;letter-spacing:.7px;text-transform:uppercase;color:#8fb4c4;white-space:nowrap}
#mapLayerCtl select{padding:4px 8px;border-radius:11px;background:#ffffff12;border:1px solid #ffffff18;color:#eef6f9;font:inherit;cursor:pointer;max-width:230px}
#mapLayerCtl select option{background:#152330;color:#eef6f9}
#mapLayerCtl .ml-legend{background:#0e1a24e8;border:1px solid #ffffff16;border-radius:14px;padding:6px 10px;box-shadow:0 5px 16px #04162029;
  max-width:100%;backdrop-filter:blur(12px);display:none}
#mapLayerCtl .ml-legend.ml-on{display:block}
#mapLayerCtl .ml-name{font-weight:600;font-size:11.5px;color:#e8f4f8}
#mapLayerCtl .ml-desc{font-size:10.5px;color:#9ab7c5;margin-top:1px}
#mapLayerCtl .ml-ramp{display:flex;align-items:center;gap:6px;margin-top:4px;font-size:10px;color:#b9d2dd;white-space:nowrap}
#mapLayerCtl .ml-grad{flex:1 1 80px;height:7px;border-radius:5px;background:linear-gradient(90deg,#2f5d73,#57a08f 45%,#e0c06a 72%,#d95d4c);min-width:74px}
#mapLayerCtl .ml-swatches{display:flex;flex-wrap:wrap;gap:3px 8px;margin-top:4px;max-height:58px;overflow:hidden}
#mapLayerCtl .ml-swatch{display:inline-flex;align-items:center;gap:4px;font-size:10px;color:#c5dbe5;white-space:nowrap}
#mapLayerCtl .ml-dot{width:9px;height:9px;border-radius:3px;display:inline-block;box-shadow:inset 0 0 0 1px #ffffff33}
#mapLayerCtl .ml-status{font-size:10px;color:#8fb4c4;padding:0 4px}
@media (max-width:1100px){#mapLayerCtl{max-width:min(430px,calc(100vw - 60px));top:64px}}
`;

function ensureStyle() {
  if (document.getElementById('mapLayerStyles')) return;
  document.head.append(el('style', { id: 'mapLayerStyles' }, LAYER_CSS));
}

function layerDefs() {
  const fromOpts = Array.isArray(ui.options?.map_layers) ? ui.options.map_layers : [];
  const fromData = Array.isArray(state.data?.layers) ? state.data.layers : [];
  const base = fromOpts.length ? fromOpts : (fromData.length ? fromData : FALLBACK_LAYERS);
  const byId = new Map();
  for (const def of FALLBACK_LAYERS) byId.set(def.id, { ...def });
  for (const def of base) if (def && def.id) byId.set(def.id, { ...(byId.get(def.id) || {}), ...def });
  for (const def of fromData) if (def && def.id) byId.set(def.id, { ...(byId.get(def.id) || {}), ...def });
  // Preserve the documented order of the 18 layers.
  return FALLBACK_LAYERS.map(f => byId.get(f.id)).filter(Boolean);
}

function parseColor(color) {
  if (typeof color !== 'string') return null;
  const s = color.trim();
  let m = /^#([0-9a-f]{6})$/i.exec(s);
  if (m) {
    const n = parseInt(m[1], 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  m = /^#([0-9a-f]{3})$/i.exec(s);
  if (m) {
    return [...m[1]].map(ch => parseInt(ch + ch, 16));
  }
  return null;
}

function rgba(color, alpha = 1) {
  const rgb = parseColor(color) || [79, 143, 176];
  return `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${alpha})`;
}

const RAMP = [
  [47, 93, 115],
  [87, 160, 143],
  [224, 192, 106],
  [217, 93, 76],
];

function rampColor(t, alpha = 0.56) {
  const x = Math.max(0, Math.min(1, Number.isFinite(t) ? t : 0));
  const pos = x * (RAMP.length - 1);
  const i = Math.min(RAMP.length - 2, Math.floor(pos));
  const f = pos - i;
  const a = RAMP[i], b = RAMP[i + 1];
  const r = Math.round(a[0] + (b[0] - a[0]) * f);
  const g = Math.round(a[1] + (b[1] - a[1]) * f);
  const bl = Math.round(a[2] + (b[2] - a[2]) * f);
  return `rgba(${r},${g},${bl},${alpha})`;
}

function zoneField(name) {
  const map = state.data?.zone_fields || Z_FIELDS_FALLBACK;
  const idx = map?.[name];
  return Number.isInteger(idx) ? idx : Z_FIELDS_FALLBACK[name];
}

export function zoneMetric(layerId, row, data = state.data) {
  if (!row || !data) return null;
  const v = (name) => {
    const idx = zoneField(name);
    const n = Number(idx != null ? row[idx] : NaN);
    return Number.isFinite(n) ? n : 0;
  };
  const cc = row[zoneField('cc')];
  const c = data.countries?.[cc] || {};
  const num = (x) => (Number.isFinite(Number(x)) ? Number(x) : 0);
  switch (layerId) {
    case 'population': return v('population');
    case 'density': return v('population') / Math.max(1, v('area'));
    case 'economy': return Math.max(0,v('gdp'))*1e9/Math.max(1,v('population'));
    case 'gdp_regions': return v('gdp');
    case 'quality': return 0.55 * v('life') + 0.25 * v('education') + 0.20 * v('healthcare');
    case 'industry': return v('industry');
    case 'resources': return v('resources');
    case 'power': return v('power');
    case 'transport': return v('infrastructure');
    case 'trade': return num(c.trade);
    case 'relations': return num(c.relation);
    case 'support': return v('mood');
    case 'construction': return v('construction');
    case 'ecology': return v('ecology');
    default: return null;
  }
}

function normalizeValue(value, layer) {
  if (!Number.isFinite(value)) return 0;
  const lo = Number.isFinite(Number(layer?.min)) ? Number(layer.min) : 0;
  const hi = Number.isFinite(Number(layer?.max)) ? Number(layer.max) : 1;
  if (hi <= lo) return value > lo ? 1 : 0;
  if (layer?.scale === 'log') {
    const v = Math.log1p(Math.max(0, value));
    const a = Math.log1p(Math.max(0, lo));
    const b = Math.log1p(Math.max(0, hi));
    if (b <= a) return 0;
    return Math.max(0, Math.min(1, (v - a) / (b - a)));
  }
  return Math.max(0, Math.min(1, (value - lo) / (hi - lo)));
}

function drawOverlay(c, visible, k) {
  const id = state.active;
  const data = state.data;
  if (!data || !id || id === 'off') return;
  const zones = M.zones || [];
  const layer = state.defs.find(l => l.id === id) || {};
  const zoom = Number(M.camera?.zoom || 0);
  const alpha = zoom < 4.6 ? 0.42 : 0.54;
  const zFields = data.zone_fields || Z_FIELDS_FALLBACK;
  c.save();
  c.globalAlpha = 1;
  c.globalCompositeOperation = 'source-over';
  c.lineJoin = 'round';
  if(id==='military'){
    for(const unit of ui.state.units||[]){
      c.strokeStyle=unit.goal?'#ffc653':'#42ffbd';
      c.lineWidth=3/k;
      c.beginPath();c.arc(M.px(unit.lon),M.py(unit.lat),12/k,0,2*Math.PI);c.stroke();
    }
    c.restore();return;
  }
  for (let i = 0; i < zones.length; i++) {
    const z = zones[i];
    if (!z || !z.p) continue;
    if (typeof visible === 'function' && !visible(z)) continue;
    const zi = Number.isInteger(z.i) ? z.i : i;
    const row = data.zones?.[zi];
    if (!row) continue;
    let fill;
    if (id === 'political') {
      const ctry = data.countries?.[row[zFields.cc ?? 0]];
      fill = rgba(ctry?.color || '#4f8fb0', alpha);
    } else if (id === 'regions') {
      const hue = Math.round(((zi * 137.508) + 17) % 360);
      fill = `hsla(${hue}, 50%, 46%, ${alpha})`;
    } else if (id === 'blocs') {
      const ctry = data.countries?.[row[zFields.cc ?? 0]];
      fill = rgba(ctry?.org_color || '#5c7482', alpha + 0.04);
    } else {
      const val = zoneMetric(id, row, data);
      fill = rampColor(normalizeValue(val, layer), alpha);
    }
    c.fillStyle = fill;
    c.fill(z.p);
    c.strokeStyle = 'rgba(8, 20, 27, 0.45)';
    c.lineWidth = 0.7 / Math.max(0.001, Number(k) || 1);
    c.stroke(z.p);
  }
  if(id==='resources'){
    for(const [key,areas] of Object.entries(data.basins||{})){
      if(state.deposit && key!==state.deposit) continue;
      for(const [lon,lat,km,name] of areas){
        const r=km*M.N/(40075*Math.cos(lat*Math.PI/180)), x=M.px(lon), y=M.py(lat);
        c.beginPath();c.arc(x,y,Math.max(r,3/k),0,2*Math.PI);
        c.fillStyle='#ffde793d';c.fill();c.lineWidth=1.5/k;c.strokeStyle='#ffe197';c.stroke();
        if(r*k>22 || state.deposit){
          c.font='bold '+(12/k)+'px Arial';c.textAlign='center';
          c.strokeStyle='#102032';c.lineWidth=3/k;
          const label=minerals[key]+' · '+name;
          c.strokeText(label,x,y);c.fillStyle='#fff5d6';c.fillText(label,x,y);
        }
      }
    }
  }
  c.restore();
}

function populateSelect() {
  if (!state.select) return;
  const defs = state.defs.length ? state.defs : FALLBACK_LAYERS;
  const current = state.active || 'off';
  state.select.replaceChildren();
  const off = el('option', { value: 'off' }, 'Без слоя');
  if (current === 'off') off.selected = true;
  state.select.append(off);
  for (const def of defs) {
    const o = el('option', { value: def.id }, def.name || def.short || def.id);
    if (def.id === current) o.selected = true;
    state.select.append(o);
  }
  if (!defs.some(d => d.id === current) && current !== 'off') {
    state.active = 'off';
    state.select.value = 'off';
  }
}

function swatchRow(swatches) {
  const wrap = el('div', { class: 'ml-swatches' });
  for (const sw of (swatches || []).slice(0, 8)) {
    wrap.append(el('span', { class: 'ml-swatch' },
      el('span', { class: 'ml-dot', style: { background: sw.color || '#5c7482' } }),
      String(sw.label || '')));
  }
  return wrap;
}

const minerals={coal:'Уголь',oil:'Нефть',gas:'Газ',iron_ore:'Железная руда',copper:'Медь',aluminum:'Бокситы',uranium:'Уран',gold:'Золото',timber:'Лес'};
function updateLegend() {
  if (!state.legend) return;
  const id = state.active;
  if (!id || id === 'off') {
    state.legend.replaceChildren();
    state.legend.classList.remove('ml-on');
    return;
  }
  state.legend.classList.add('ml-on');
  state.legend.replaceChildren();
  const rich = (state.data?.layers || []).find(l => l.id === id) || {};
  const def = { ...(state.defs.find(l => l.id === id) || FALLBACK_LAYERS.find(l => l.id === id) || { name: id }), ...rich };
  state.legend.append(el('div', { class: 'ml-name' }, def.name || def.short || id));
  if (def.desc) state.legend.append(el('div', { class: 'ml-desc' }, def.desc));
  if (!state.data) {
    const msg = state.loading ? 'Загрузка данных слоя…' : (state.error ? 'Не удалось загрузить слой: ' + state.error : 'Нет данных слоя');
    state.legend.append(el('div', { class: 'ml-status' }, msg));
    return;
  }
  if(id==='resources'){
    const filter=el('select',{'aria-label':'Ресурсные зоны'},Object.entries({'':'Все районы',...minerals}).map(([value,n])=>el('option',{value},n)));
    filter.value=state.deposit||'';
    filter.onchange=()=>{state.deposit=filter.value;M.redraw()};
    state.legend.append(filter,el('div',{class:'ml-desc'},'Золотые круги — примерные зоны добычи. Покрытие частичное.'));
  }
  if (Array.isArray(def.swatches) && def.swatches.length) {
    state.legend.append(swatchRow(def.swatches));
    if (def.legend_low || def.legend_high) {
      state.legend.append(el('div', { class: 'ml-desc' }, [def.legend_low, def.legend_high].filter(Boolean).join(' · ')));
    }
    return;
  }
  if (def.kind === 'numeric' || def.min != null || def.max != null) {
    const unit = def.unit ? ` ${def.unit}` : '';
    const ramp = el('div', { class: 'ml-ramp' });
    ramp.append(el('span', {}, `${def.legend_low ?? fmt(def.min, 1)}${unit}`));
    ramp.append(el('span', { class: 'ml-grad' }));
    ramp.append(el('span', {}, `${def.legend_high ?? fmt(def.max, 1)}${unit}`));
    state.legend.append(ramp);
    return;
  }
  const bits = [def.legend_low, def.legend_high].filter(Boolean);
  if (bits.length) state.legend.append(el('div', { class: 'ml-desc' }, bits.join(' · ')));
}

function stateSignature() {
  const st = ui.state;
  if (!st) return '';
  return [
    scenario(), st.player, st.day,
    (st.buildings || []).length, (st.agreements || []).length,
    (st.production?.orders_all || []).length,
    st.summary?.end ?? '',
  ].join('|');
}

export async function refreshMapData(force = false) {
  if (!ui.state) {
    state.data = null;
    state.loading = false;
    state.lastSig = '';
    state.error = null;
    updateLegend();
    try { M.redraw?.(); } catch { /* ignore */ }
    return null;
  }
  if (state.loading) {
    state.pending = true;
    return state.data;
  }
  if (!force && Date.now() - state.lastFetch < 900) return state.data;
  state.loading = true;
  state.pending = false;
  state.error = null;
  state.lastSig = stateSignature();
  const startedKey = stateSignature().split('|').slice(0, 2).join('|');
  if (state.legend && state.active !== 'off' && !state.data) updateLegend();
  try {
    const data = await get('/api/map/data');
    if (!data || !Array.isArray(data.zones)) throw new Error('Сервер вернул неполные данные слоёв карты');
    // Ignore stale responses if the active game changed while loading.
    if (!ui.state || stateSignature().split('|').slice(0, 2).join('|') !== startedKey) {
      return state.data;
    }
    state.data = data;
    state.error = null;
    state.lastFetch = Date.now();
    state.defs = layerDefs();
    populateSelect();
    updateLegend();
    try { M.redraw?.(); } catch { /* ignore */ }
    return data;
  } catch (e) {
    state.error = errorText(e);
    updateLegend();
    return null;
  } finally {
    state.loading = false;
    const again = state.pending;
    state.pending = false;
    if (again) setTimeout(() => { refreshMapData(true); }, 40);
  }
}

export function maybeRefreshMapData() {
  if (!ui.state) {
    state.data = null;
    state.lastSig = '';
    state.error = null;
    updateLegend();
    return;
  }
  if (state.active === 'off') return;
  const sig = stateSignature();
  if (sig !== state.lastSig && !state.loading) {
    clearTimeout(state.timer);
    state.timer = setTimeout(() => {
      state.timer = null;
      if (state.active !== 'off' && stateSignature() !== state.lastSig) refreshMapData(true);
    }, 350);
  }
}

export function setMapLayer(id) {
  const defs = state.defs.length ? state.defs : FALLBACK_LAYERS;
  const next = id && (id === 'off' || defs.some(d => d.id === id)) ? id : 'off';
  state.active = next;
  if (state.select && state.select.value !== next) state.select.value = next;
  updateLegend();
  if (next !== 'off') {
    if (!state.data || state.lastSig !== stateSignature() || Date.now() - state.lastFetch > 8000) refreshMapData(true);
    else { updateLegend(); try { M.redraw?.(); } catch { /* ignore */ } }
  } else {
    updateLegend();
    try { M.redraw?.(); } catch { /* ignore */ }
  }
  return next;
}

export function initMapLayers() {
  ensureStyle();
  state.defs = layerDefs();
  let ctl = document.getElementById('mapLayerCtl');
  if (!ctl) {
    ctl = el('div', { id: 'mapLayerCtl' });
    document.body.append(ctl);
  }
  state.ctl = ctl;
  ctl.replaceChildren();
  const bar = el('div', { class: 'ml-bar' });
  bar.append(el('span', { class: 'ml-title' }, 'Слой карты'));
  state.select = el('select', { id: 'mapLayerSelect', title: 'Режим карты', 'aria-label': 'Слой карты' });
  state.select.onchange = () => setMapLayer(state.select.value);
  bar.append(state.select);
  ctl.append(bar);
  state.legend = el('div', { id: 'mapLayerLegend', class: 'ml-legend' });
  ctl.append(state.legend);
  populateSelect();
  updateLegend();
  try { M.layerOverlay = drawOverlay; } catch { /* ignore */ }
  return { setLayer: setMapLayer, refresh: refreshMapData, state };
}

export function mapLayersState() {
  return { active: state.active, defs: state.defs, hasData: !!state.data };
}

export function refreshLayerDefs() {
  state.defs = layerDefs();
  populateSelect();
  updateLegend();
}
