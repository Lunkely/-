/* Population density and USGS-derived resource contours over the basemap.
 * Layer data comes from /api/map/data; the overlay keeps the atlas, labels,
 * borders and controls untouched and only adds a translucent thematic tint.
 */
import { M, el, fmt, get, toast, errorText } from './api.js';
import { ui, scenario } from './store.js';

const Z_FIELDS_FALLBACK = { cc: 0, population: 1, area: 2 };

const FALLBACK_LAYERS = [
  { id: 'density', name: 'Плотность населения', short: 'Плотность', kind: 'numeric', unit: 'чел./км²', scale: 'log' },
  { id: 'resources', name: 'Полезные ископаемые', short: 'Ресурсы', kind: 'category' },
];

const state = {
  active: 'off',
  defs: [],
  data: null,
  resourceAtlas: null,
  resourceLoading: false,
  resourcePromise: null,
  resourceError: null,
  resourceId: 'coal',
  resourcePaths: new Map(),
  densitySource: null,
  densityPaths: null,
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
#mapLayerCtl .ml-resource-key{display:flex;flex-wrap:wrap;gap:4px 10px;margin-top:5px}
#mapLayerCtl .ml-resource-grade{display:inline-flex;align-items:center;gap:4px;font-size:9.5px;color:#c5dbe5;white-space:nowrap}
#mapLayerCtl .ml-resource-grade i{width:12px;height:9px;border:1px solid;border-radius:4px;display:inline-block}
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
  // Keep the map selector limited to the two requested thematic modes.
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
  if (!id || id === 'off') return;
  c.save();
  c.globalAlpha = 1;
  c.globalCompositeOperation = 'source-over';
  c.lineJoin = 'round';
  if (id === 'resources') {
    const resource = state.resourceAtlas?.resources?.find(item => item.id === state.resourceId);
    if (resource && typeof M.px === 'function' && typeof M.py === 'function') {
      const color = RESOURCE_COLORS[resource.id] || '#e5c15e';
      const zoom = Math.max(0.001, Number(k) || 1);
      if(state.fuelOutput && ['oil','gas','coal'].includes(resource.id)){
        const countries=ui.state?.countries||{};
        const peak=Math.max(.000001,...Object.values(countries).map(x=>x.fuel_output?.[resource.id]||0));
        for(const z of M.zones||[]){
          const volume=countries[z.cc]?.fuel_output?.[resource.id];
          if(!volume||!z.p)continue;
          c.fillStyle=rgba(color,.26+.65*Math.sqrt(volume/peak));
          c.fill(z.p);
        }
        c.restore();
        return;
      }
      for (const [index, band] of (resource.bands || []).entries()) {
        const key = `${resource.id}:${index}`;
        let path = state.resourcePaths.get(key);
        if (!path) {
          path = new Path2D();
          for (const ring of band.rings || []) {
            if (ring.length < 4) continue;
            const points = ring.map(point => [M.px(point[0]), M.py(point[1])]);
            if (points.length > 3 && points[0][0] === points.at(-1)[0] && points[0][1] === points.at(-1)[1]) points.pop();
            if (points.length < 3) continue;
            const midpoint = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
            const first = midpoint(points.at(-1), points[0]);
            path.moveTo(first[0], first[1]);
            for (let i = 0; i < points.length; i++) {
              const current = points[i];
              const next = midpoint(current, points[(i + 1) % points.length]);
              path.quadraticCurveTo(current[0], current[1], next[0], next[1]);
            }
            path.closePath();
          }
          state.resourcePaths.set(key, path);
        }
        const alpha = [0.36, 0.58, 0.8][index] ?? 0.56;
        c.fillStyle = rgba(color, alpha);
        c.fill(path, 'evenodd');
        c.strokeStyle = rgba(color, Math.min(0.9, alpha + 0.3));
        c.lineWidth = (index === 0 ? 0.65 : 0.9) / zoom;
        c.stroke(path);
      }
    }
    c.restore();
    return;
  }
  if (id !== 'density' || !data) {
    c.restore();
    return;
  }

  if (!state.densityPaths || state.densitySource !== data || !state.densityPaths.counts.some(Boolean)) {
    const zones = M.zones || [];
    const layer = state.defs.find(item => item.id === 'density') || {};
    const bins = Array.from({ length: 48 }, () => new Path2D());
    const borders = new Path2D();
    const counts = Array(48).fill(0);
    for (let i = 0; i < zones.length; i++) {
      const zone = zones[i];
      if (!zone?.p) continue;
      const zi = Number.isInteger(zone.i) ? zone.i : i;
      const row = data.zones?.[zi];
      if (!row) continue;
      const bin = Math.round(normalizeValue(zoneMetric('density', row, data), layer) * (bins.length - 1));
      bins[bin].addPath(zone.p);
      borders.addPath(zone.p);
      counts[bin]++;
    }
    state.densityPaths = { bins, borders, counts };
    state.densitySource = data;
  }
  const alpha = Number(M.camera?.zoom || 0) < 4.6 ? 0.77 : 0.7;
  for (let i = 0; i < state.densityPaths.bins.length; i++) {
    if (!state.densityPaths.counts[i]) continue;
    c.fillStyle = rampColor(i / (state.densityPaths.bins.length - 1), alpha);
    c.fill(state.densityPaths.bins[i]);
  }
  c.strokeStyle = 'rgba(8, 20, 27, 0.45)';
  c.lineWidth = 0.7 / Math.max(0.001, Number(k) || 1);
  c.stroke(state.densityPaths.borders);
  c.restore();
}

const RESOURCE_COLORS = {
  coal: '#22283a', oil: '#e89830', gas: '#46a6cb', iron_ore: '#d35e37',
  copper: '#d77b43', aluminum: '#c5d4dc', uranium: '#8cab47', gold: '#e4b83e',
  silver: '#b6c4cf', nickel: '#879b69', lithium: '#ba8aca', rare_earth: '#7d70c8',
  lead: '#77879a', zinc: '#4b9b91', cobalt: '#4969bd',
};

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
  if (def.desc && id !== "resources") state.legend.append(el('div', { class: 'ml-desc' }, def.desc));
  if (id === 'resources') {
    if (!state.resourceAtlas) {
      const message = state.resourceLoading ? 'Загрузка геологических данных…' :
        (state.resourceError ? `Не удалось загрузить: ${state.resourceError}` : 'Геологические данные ещё не загружены');
      state.legend.append(el('div', { class: 'ml-status' }, message));
      if (!state.resourceLoading) {
        const retry = el('button', { type: 'button', onclick: () => { loadResourceAtlas(); } }, 'Загрузить карту ресурсов');
        state.legend.append(retry);
      }
      return;
    }
    const resources = state.resourceAtlas.resources || [];
    if (!resources.length) {
      state.legend.append(el('div', { class: 'ml-status' }, 'Источник не содержит контуров ресурсов.'));
      return;
    }
    if (!resources.some(item => item.id === state.resourceId)) state.resourceId = resources[0].id;
    const optionFor = item => {
      const option = el('option', { value: item.id }, item.name);
      if (item.id === state.resourceId) option.selected = true;
      return option;
    };
    const fuels = resources.filter(item => ['coal', 'oil', 'gas'].includes(item.id));
    const ores = resources.filter(item => !['coal', 'oil', 'gas'].includes(item.id));
    const filter = el('select', { 'aria-label': 'Вид полезного ископаемого' },
      el('optgroup', { label: 'Топливные ресурсы' }, ...fuels.map(optionFor)),
      el('optgroup', { label: 'Руды и металлы' }, ...ores.map(optionFor)));
    filter.onchange = () => {
      state.resourceId = filter.value;
      updateLegend();
      M.redraw?.();
    };
    state.legend.append(filter);
    const selected = resources.find(item => item.id === state.resourceId);
    const color = RESOURCE_COLORS[selected?.id] || '#e5c15e';
    if(['oil','gas','coal'].includes(selected.id)){
      const mode=el('input',{type:'checkbox',checked:state.fuelOutput});
      mode.onchange=()=>{state.fuelOutput=mode.checked;updateLegend();M.redraw?.()};
      state.legend.append(el('label',{},mode,' Добыча по странам'));
      if(state.fuelOutput){
        state.legend.append(el('div',{class:'ml-desc'},'Игровой выпуск за день. Чем насыщеннее цвет, тем выше объём.'));
        const top=Object.values(ui.state?.countries||{}).filter(c=>c.fuel_output?.[selected.id]>0)
          .sort((a,b)=>b.fuel_output[selected.id]-a.fuel_output[selected.id]).slice(0,5);
        for(const c of top)state.legend.append(el('div',{class:'stat'},c.name,el('b',{},fmt(c.fuel_output[selected.id],3))));
        return;
      }
    }
    const bands = selected?.bands || [];
    const key = el('div', { class: 'ml-resource-key' });
    for (const [index, band] of bands.entries()) {
      key.append(el('span', { class: 'ml-resource-grade' },
        el('i', { style: { background: rgba(color, [0.36, 0.58, 0.8][index] ?? 0.56), borderColor: color } }),
        band.label || `Уровень ${index + 1}`));
    }
    state.legend.append(key);
    const info=el('details',{},el('summary',{},'Об источнике данных'));
    state.legend.append(info);
    info.append(el('div', { class: 'ml-desc' },
      'Интенсивность показывает плотность зарегистрированных проявлений, а не процент содержания или подтверждённые запасы.'));
    info.append(el('div', { class: 'ml-desc' }, state.resourceAtlas.coverage_note || 'Контуры приблизительные.'));
    info.append(el('a', {
      href: state.resourceAtlas.source_url, target: '_blank', rel: 'noopener noreferrer',
      class: 'ml-desc',
    }, `Источник: USGS MRDS, ${state.resourceAtlas.release_date || 'архив'}`));
    return;
  }
  if (!state.data) {
    const msg = state.loading ? 'Загрузка данных слоя…' : (state.error ? 'Не удалось загрузить слой: ' + state.error : 'Нет данных слоя');
    state.legend.append(el('div', { class: 'ml-status' }, msg));
    return;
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

async function loadResourceAtlas() {
  if (state.resourceAtlas) return state.resourceAtlas;
  if (state.resourcePromise) return state.resourcePromise;
  state.resourceLoading = true;
  state.resourceError = null;
  updateLegend();
  state.resourcePromise = (async () => {
    try {
      const atlas = await get('/api/map/resources');
      if (!atlas || !Array.isArray(atlas.resources)) throw new Error('Сервер вернул неполные данные ресурсов');
      state.resourceAtlas = atlas;
      state.resourcePaths.clear();
      if (!state.resourceId || !atlas.resources.some(item => item.id === state.resourceId)) {
        state.resourceId = atlas.resources[0]?.id || '';
      }
      updateLegend();
      M.redraw?.();
      return atlas;
    } catch (e) {
      state.resourceError = errorText(e);
      updateLegend();
      toast(`Карта ресурсов: ${state.resourceError}`);
      return null;
    } finally {
      state.resourceLoading = false;
      state.resourcePromise = null;
      updateLegend();
    }
  })();
  return state.resourcePromise;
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
  if (state.active !== 'density') return;
  const sig = stateSignature();
  if (sig !== state.lastSig && !state.loading) {
    clearTimeout(state.timer);
    state.timer = setTimeout(() => {
      state.timer = null;
      if (state.active === 'density' && stateSignature() !== state.lastSig) refreshMapData(true);
    }, 350);
  }
}

export function setMapLayer(id) {
  const defs = state.defs.length ? state.defs : FALLBACK_LAYERS;
  const next = id && (id === 'off' || defs.some(d => d.id === id)) ? id : 'off';
  state.active = next;
  if (state.select && state.select.value !== next) state.select.value = next;
  updateLegend();
  if (next === 'density') {
    if (!state.data || state.lastSig !== stateSignature() || Date.now() - state.lastFetch > 8000) refreshMapData(true);
    else { updateLegend(); try { M.redraw?.(); } catch { /* ignore */ } }
  } else if (next === 'resources') {
    loadResourceAtlas();
    M.redraw?.();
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

  state.select = el('select', { id: 'mapLayerSelect', title: 'Режим карты', 'aria-label': 'Слой карты' });
  state.select.onchange = () => setMapLayer(state.select.value);
  bar.append(state.select);
  ctl.append(bar);
  const nav=document.querySelector('nav');
  const place=()=>{
    const x=nav.getBoundingClientRect().right+9;
    const date=document.getElementById('date');
    const room=innerWidth-351;
    const compact=room-x<310;
    Object.assign(ctl.style,{left:(compact?14:x)+'px',top:compact?'64px':'18px',transform:'none',minWidth:'0',alignItems:'flex-start'});
    Object.assign(date.style,{left:(compact?165:x+153)+'px',top:compact?'64px':'18px',transform:'none'});
  };
  new ResizeObserver(place).observe(nav);
  window.addEventListener('resize',place);
  place();
  state.legend = el('div', { id: 'mapLayerLegend', class: 'ml-legend' });
  ctl.append(state.legend);
  populateSelect();
  updateLegend();
  try { M.layerOverlay = drawOverlay; } catch { /* ignore */ }
  return { setLayer: setMapLayer, refresh: refreshMapData, state };
}

export function mapLayersState() {
  return {
    active: state.active,
    defs: state.defs,
    hasData: state.active === 'resources' ? !!state.resourceAtlas : !!state.data,
  };
}

export function refreshLayerDefs() {
  state.defs = layerDefs();
  populateSelect();
  updateLegend();
}
