/* Construction and production panels. */
import { M, box, el, esc, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, countryName, currency, dateAt, buildingById, regionById } from '../store.js';
import { panelHead, line, stat, action, chip, note, select, rowButton, ensureState, money, sectionTitle, progress, afterState } from './base.js';

let constructionCatalog = null;
let constructionCategory = 'Все';
let factoryTab = 'military';

function deployedCount(units, recipe, model = null) {
  return units.reduce((total, unit) => {
    if (Array.isArray(unit.composition) && unit.composition.length) {
      if (!model && recipe === 'infantry') return total + (Number(unit.personnel) || 0);
      return total + unit.composition
        .filter(part => part.kind === recipe && (!model || part.name === model))
        .reduce((count, part) => count + (Number(part.quantity) || 0), 0);
    }
    return total + (unit.kind === recipe && (!model || unit.model === model) ? unit.quantity || 1 : 0);
  }, 0);
}

async function loadConstructionCatalog() {
  if (constructionCatalog) return constructionCatalog;
  try { constructionCatalog = (await get('/api/construction/catalog')).items || []; }
  catch { constructionCatalog = []; }
  return constructionCatalog;
}

function categories(items) {
  return ['Все', ...new Set(items.map(i => i.category).filter(Boolean))];
}

export async function industryPanel(factoryOnly=false) {
  if (!ensureState()) return;
  const items = await loadConstructionCatalog();
  const pc = ui.state.player_country;
  const b = panelHead(factoryOnly?'Специализация завода':'Строительство', `${countryName(ui.state.player)} · казна ${money(pc.cash)} · сталь ${fmt(pc.resources?.steel?.stock, 1)} тыс. т`,factoryOnly?()=>industryPanel():null);
  const top = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } });
  b.append(top);
  action(top, 'Производство', () => factoryPanel(), 'blue');
  action(top, 'Экономика', () => window.MEngine?.economy());
  action(top, 'Ресурсы', () => window.MEngine?.market());
  const regions = Object.values(ui.state.regions || {}).sort((a, c) => (a.name || '').localeCompare(c.name || '', 'ru'));
  if (!regions.length) note('У страны нет доступных регионов.');
  sectionTitle('Строящиеся и действующие объекты', `${(ui.state.buildings || []).length}`);
  const list = (ui.state.buildings || []).filter(x => x.status === 'building' || x.status === 'active').slice(0, 80);
  if (!list.length) note('Объектов пока нет. Выберите проект ниже и укажите место на карте.');
  for (const bl of list) {
    const pct = bl.status === 'building' ? Math.round((bl.progress || 0) * 100) : 100;
    rowButton(`${bl.type_name || bl.name} · ${bl.region_name || ''}`, `${bl.status === 'building' ? 'Строится' : 'Действует'} · ${pct}%${bl.status === 'building' ? ' · ' + bl.days_left + ' дн.' : ''} · уровень ${bl.level || 1}`, () => buildingPanel(bl.id));
    if (bl.status === 'building') {
      const pr = progress(pct);
      box().append(pr);
    }
  }
  sectionTitle('Новый объект', 'нажмите проект, затем выберите место');
  const cats = el('div', { style: { display: 'flex', gap: '5px', flexWrap: 'wrap' } });
  b.append(cats);
  for (const cat of categories(items)) chip(cats, cat, () => { constructionCategory = cat; industryPanel(); }, constructionCategory === cat);
  const isFactory=i=>i.category==='Промышленность';
  if(factoryOnly){
    for(const node of [...b.children].slice(1))node.remove();
  }
  const filtered = items.filter(i => factoryOnly ? isFactory(i) : !isFactory(i) && (constructionCategory === 'Все' || i.category === constructionCategory));
  const search=el('input',{type:'search',placeholder:'Поиск по названию и назначению'});
  const grid=el('div',{class:'catalogGrid'});
  b.append(search,grid);
  search.oninput=()=>{for(const n of grid.children)n.hidden=!n.textContent.toLowerCase().includes(search.value.trim().toLowerCase())};

  if(!factoryOnly && ['Все','Промышленность'].includes(constructionCategory)){
    const choose=rowButton('Завод','Выбрать специализацию предприятия',()=>industryPanel(true));
    choose.prepend(el('img',{class:'buildingArt',src:'/src/art/factory.webp',alt:''}));
    choose.dataset.buildType='factory';
    grid.append(choose);
  }
  for (const it of filtered.sort((a,b)=>a.category.localeCompare(b.category,'ru'))) {
    const group=it.category;
    const icon=({road:'↝',hospital:'✚',chemical_plant:'⚗',school:'✎',railway:'⇆',university:'▥'})[it.type] || ({'Промышленность':'','Транспорт':'⇄','Энергетика':'ϟ','Добыча ресурсов':'◆'})[group] || '▣';
    const est = it.estimate || {};
    const row = rowButton(icon+'  '+it.name, (it.type==='road'?'Наземная скорость +30% в 50 км · ':it.type==='chemical_plant'?'Выпуск товаров ↑ · настроение −1…8 вблизи городов · ':'')+`${it.category || ''} · ${money(it.cost_local ?? est.cost ?? it.cost, 2)} · ${it.days_local ?? est.days ?? it.days} дн. · сталь ${fmt(est.steel_need, 1)} · ${fmt(it.jobs, 0)} мест`, () => placementSetup(it.type));
    const illustration = /офис/i.test(it.name) ? 'office' : /завод/i.test(it.name) ? 'factory' : null;
    if (illustration) row.prepend(el('img', {class:'buildingArt', src:'/src/art/'+illustration+'.webp', alt:'', loading:'lazy'}));
    row.dataset.buildType = it.type;
    if(it.desc||est.description) row.append(el('small',{},it.desc||est.description));
    grid.append(row);
  }
  note('Стоимость, сталь и сроки пересчитываются движком для вашей экономики. Размещение возможно только на территории своей страны; рядом не должно быть другого объекта.');
}

async function placementSetup(type) {
  if (!ensureState()) return;
  const items = await loadConstructionCatalog();
  const it = items.find(x => x.type === type);
  if (!it) return toast('Неизвестный тип объекта');
  ui.buildType = type;
  const b = panelHead('Размещение · ' + it.name, it.desc || '');
  if (it.resource_options?.length) {
    const choices = it.resource_options.map(item => [item.key, item.name]);
    let resource = ui.buildResource;
    if (!choices.some(([key]) => key === resource)) resource = type === 'mine' ? 'coal' : 'iron_ore';
    ui.buildResource = resource;
    select(b, 'Ископаемое', choices, resource, value => { resource = value; ui.buildResource = value; });
  } else {
    ui.buildResource = null;
  }
  const regions = Object.values(ui.state.regions || {}).sort((a, c) => (a.name || '').localeCompare(c.name || '', 'ru'));
  let rid = ui.buildRegion && ui.state.regions[ui.buildRegion] ? ui.buildRegion : regions[0]?.id;
  const sel = select(b, 'Регион', regions.map(r => [r.id, `${r.name} · ${fmt(r.population, 0)} чел.`]), rid, (v) => { rid = v; ui.buildRegion = v; });
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, 'Разместить в центре региона', async () => {
    const r = ui.state.regions[rid];
    if (!r) return toast('Выберите регион');
    let lon, lat;
    if (r.centroid) [lon, lat] = r.centroid;
    else if (r.bbox) { lon = (r.bbox[0] + r.bbox[2]) / 2; lat = (r.bbox[1] + r.bbox[3]) / 2; }
    else return toast('Нет координат региона — укажите точку на карте');
    await placementPanel(type, lon, lat, rid, ui.buildResource);
  }, 'blue');
  action(row, 'Указать точку на карте', () => {
    ui.buildType = type;
    ui.buildRegion = rid;
    const bb = panelHead('Выбор места · ' + it.name, 'Кликните на карте внутри своей страны. Панель закроется после подтверждения.');
    action(bb, 'Отмена', () => { ui.buildType = null; ui.buildResource = null; industryPanel(); });
  });
  action(row, 'Назад', () => { ui.buildType = null; industryPanel(); });
  note('Предпросмотр проверит стоимость, сталь, ограничения и свободное место. Строительство начнётся только после подтверждения.');
}

export async function placementPanel(type, lon, lat, region, resource = ui.buildResource) {
  if (!ensureState()) return;
  let res;
  try {
    res = await post('/api/construction/preview', { building_type: type, lon, lat, region, resource });
  } catch (e) {
    toast(errorText(e));
    return placementSetup(type);
  }
  const p = res.preview;
  const b = panelHead('Подтверждение · ' + p.name, `${p.region_name || ''} · ${p.lat.toFixed(3)}, ${p.lon.toFixed(3)}`);
  stat('Стоимость', `${money(p.total_cost ?? p.cost, 2)}${p.materials_cost ? ' · в т.ч. материалы ' + money(p.materials_cost, 2) : ''}`);
  stat('Срок', `${p.days} дн. · до ${dateAt(ui.state.day + p.days)}`);
  stat('Сталь', `${fmt(p.steel_need, 1)} тыс. т · на складе ${fmt(p.steel_stock, 1)} · докупить ${fmt(p.steel_shortfall, 1)}`);
  stat('Мощность / рабочие места', `${fmt(p.power, 0)} · ${fmt(p.jobs, 0)}`);
  stat('Содержание', `${money(p.maintenance, 3)} / день`);
  if(p.service_km)stat('Радиус влияния',p.service_km+' км · эффект с учётом ближайшего города');
  if(p.efficiency!=null)stat(p.district||'Сырьевая зона отсутствует',fmt(p.efficiency*100,1)+'% · '+p.output+' / сутки');
  if(p.efficiency===0){
    note('Добыча здесь невозможна. Включите слой «Ресурсы» и выберите другую точку.');
    action(b,'Выбрать другое место',()=>placementSetup(type));
    return;
  }
  if (p.effects && Object.keys(p.effects).length) {
    stat('Эффекты', Object.entries(p.effects).map(([k,v])=>(({
      education:'Образование',mood:'Настроение',life:'Качество жизни',healthcare:'Медицина',ecology:'Экология',science:'Наука',tech_bonus:'Исследования',power:'Энергия',infrastructure:'Инфраструктура',industry:'Промышленность',military_lines:'Линии',resources:'Выпуск'
    })[k]||k)+' '+(typeof v==='object'?Object.entries(v).map(([r,n])=>r+' '+fmt(n*0.35,3)).join(', '):fmt(v,3))).join(' · '));
  }
  if (p.restrictions?.length) note(p.restrictions.join(' · '));
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, 'Начать строительство', async () => {
    try {
      const out = await post('/api/construction/start', { building_type: type, lon, lat, region: p.region, funding: 1.0, resource });
      adoptState(out.state);
      ui.buildType = null;
      ui.buildResource = null;
      toast('Строительство начато: ' + (out.building?.type_name || p.name));
      industryPanel();
    } catch (e) {
      toast(errorText(e));
    }
  }, 'blue');
  action(row, 'Отмена', () => { ui.buildType = null; ui.buildResource = null; industryPanel(); });
}

export async function buildingPanel(bid) {
  if (!ensureState()) return;
  const bl = buildingById(bid);
  if (!bl) { toast('Объект не найден'); return industryPanel(); }
  const b = panelHead(bl.type_name || bl.name, `${bl.region_name || ''} · ${bl.status_label || bl.status}`,()=>industryPanel());
  stat('Уровень / статус', `${bl.level || 1} · ${bl.status_label || bl.status}${bl.paused ? ' · пауза' : ''}`);
  if (bl.status === 'building') {
    stat('Готовность', `${Math.round((bl.progress || 0) * 100)}% · осталось ${bl.days_left} из ${bl.total_days} дн.`);
    box().append(progress(Math.round((bl.progress || 0) * 100)));
  }
  if (bl.upgrade) stat('Модернизация', `${bl.upgrade.days_left} дн. · до ${dateAt(bl.upgrade.end_day)}`);
  stat('Стоимость / содержание', `${money(bl.cost, 2)} · ${money(bl.maintenance, 3)}/день`);
  stat('Финансирование / приоритет', `${fmt(bl.funding, 2)}× · ${bl.priority || 'balanced'}`);
  stat('Мощность / рабочие места', `${fmt(bl.power, 0)} · ${fmt(bl.jobs, 0)}`);
  if (bl.desc) note(bl.desc);
  if(bl.status==='active'&&!bl.upgrade){
    const factories=(await loadConstructionCatalog()).filter(i=>i.category==='Промышленность');
    if(factories.some(i=>i.type===bl.type)){
      const menu=el('details',{},el('summary',{},'Сменить специализацию'));
      b.append(menu);
      for(const target of factories.filter(i=>i.type!==bl.type)){
        const est=target.estimate||target;
        const cost=money(.35*est.cost*(bl.level||1),2);
        const days=Math.max(1,Math.round(est.days/4));
        action(menu,target.name+' · '+cost+' · '+days+' дн.',async()=>{
          if(!confirm('Переоснастить предприятие? На время работ выпуск остановится.'))return;
          const out=await post('/api/construction/'+encodeURIComponent(bid)+'/retool',{type:target.type});
          adoptState(out.state);buildingPanel(bid);
        });
      }
    }
  }
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  if (bl.status === 'building' || bl.status === 'active') {
    const prio = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '4px' } });
    b.append(prio);
    for (const [key, label] of [['low', 'Низкий приоритет'], ['balanced', 'Обычный приоритет'], ['high', 'Высокий приоритет']]) {
      chip(prio, label, async () => {
        const out = await post(`/api/construction/${encodeURIComponent(bid)}/priority`, { priority: key });
        adoptState(out.state);
        buildingPanel(bid);
      }, (bl.priority || 'balanced') === key);
    }
  }
  if (bl.status === 'building') {
    action(row, bl.paused ? 'Возобновить' : 'Приостановить', async () => {
      const out = await post(`/api/construction/${encodeURIComponent(bid)}/${bl.paused ? 'resume' : 'pause'}`, {});
      adoptState(out.state);
      buildingPanel(bid);
    });
    action(row, 'Финансирование +10%', async () => {
      const out = await post(`/api/construction/${encodeURIComponent(bid)}/funding`, { funding: Math.min(1.5, (Number(bl.funding) || 1) + 0.1) });
      adoptState(out.state); buildingPanel(bid);
    });
    action(row, 'Финансирование −10%', async () => {
      const out = await post(`/api/construction/${encodeURIComponent(bid)}/funding`, { funding: Math.max(0.5, (Number(bl.funding) || 1) - 0.1) });
      adoptState(out.state); buildingPanel(bid);
    });
    action(row, 'Отменить стройку', async () => {
      if (!confirm('Отменить строительство? Часть средств вернётся.')) return;
      const out = await post(`/api/construction/${encodeURIComponent(bid)}/cancel`, {});
      adoptState(out.state);
      toast('Строительство отменено');
      industryPanel();
    });
  } else if (bl.status === 'active') {
    action(row, 'Модернизировать', async () => {
      const out = await post(`/api/construction/${encodeURIComponent(bid)}/upgrade`, {});
      adoptState(out.state);
      toast(out.building?.upgrade ? 'Модернизация начата' : 'Модернизация запущена');
      buildingPanel(bid);
    });
    action(row, 'Закрыть объект', async () => {
      if (!confirm('Закрыть объект? Эффекты прекратятся.')) return;
      const out = await post(`/api/construction/${encodeURIComponent(bid)}/close`, {});
      adoptState(out.state);
      industryPanel();
    });
  }
  action(row, 'К списку объектов', () => industryPanel());
  action(row, 'Показать на карте', () => {
    try { M.view.setView([Number(bl.lat), Number(bl.lon)], 9); } catch { /* ignore */ }
    window.panel(-1);
  });
}

/* ------------------------------------------------------------------------- */
/* Production                                                                 */
/* ------------------------------------------------------------------------- */
export async function factoryPanel() {
  if (!ensureState()) return;
  const p = ui.state.production || {};
  const b = panelHead('Производство', `${countryName(ui.state.player)} · линии ${p.used || 0}/${p.capacity || 0} · свободно ${p.free || 0}`);
  stat('Личный состав доступен', fmt(p.manpower_available, 0));
  const stock = p.stock || {};
  const stockBits = Object.entries(stock).filter(([, v]) => Number(v) > 0).map(([k, v]) => `${k}: ${fmt(v, 0)}`);
  if (stockBits.length) stat('Склад', stockBits.join(' · '));
  sectionTitle('Активные заказы', `${(p.orders || []).length}`);
  if (!(p.orders || []).length) note('Нет активных заказов. Выберите продукцию ниже.');
  for (const o of p.orders || []) {
    const d = el('div', { style: { padding: '7px 0', borderBottom: '1px solid #ffffff10' } });
    d.append(el('div', { class: 'stat' }, el('span', {}, `${o.name || o.recipe} × ${o.quantity || 1}`), el('b', {}, `${o.days_left} дн.`)));
    d.append(progress(Math.round((o.progress || 0) * 100)));
    d.append(el('small', {}, `${o.status_label || o.status}${o.status==='queued'?'':' · до '+dateAt(o.end_day)} · стоимость ${money(o.cost, 2)}`));
    box().append(d);
    action(box(), 'Отменить заказ · ' + (o.name || o.recipe), async () => {
      if (!confirm('Отменить заказ? Часть средств вернётся.')) return;
      const out = await post('/api/production/cancel', { order_id: o.id });
      adoptState(out.state);
      factoryPanel();
    });
  }
  const tabs = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' } });
  b.append(tabs);
  chip(tabs, 'Военные заказы', () => { factoryTab = 'military'; factoryPanel(); }, factoryTab === 'military');
  chip(tabs, 'Гражданская продукция', () => { factoryTab = 'civil'; factoryPanel(); }, factoryTab === 'civil');
  const items = (p.items || []).filter(i => factoryTab === 'military' ? i.military : !i.military);
  sectionTitle(factoryTab === 'military' ? 'Военная продукция' : 'Гражданская продукция', `свободных линий: ${p.free || 0}`);
  const grid=el('div',{class:'catalogGrid'});
  b.append(grid);
  for (const it of items) {
    const deployed = deployedCount(ui.state.units || [], it.recipe);
    const btn=rowButton(`${it.available === false ? '◇ ' : ''}${it.name}${it.units > 1 ? ' · ' + it.units + ' шт.' : ''}`, `${money(it.cost, 2)} · ${it.days} дн. · сталь ${fmt(it.steel, 1)} · людей ${fmt(it.manpower, 0)} · ${deployed?'в строю '+fmt(deployed,0):'на складе '+fmt(stock[it.stock] || 0, 0)}`, () => {
      if(it.available===false && !it.military) import('./technology.js').then(m=>m.civilianResearch());
      else if (it.available === false) import('./technology.js').then(m=>m.showFleet(it.recipe));
      else orderSetup(it, p);
    });
    if(it.factory_name)btn.append(el('small',{},it.factory_name));
    if(it.missing_requires?.length)btn.append(el('small',{},'Нужно исследовать · '+it.missing_requires.join(', ')));
    btn.dataset.recipe=it.recipe;
    grid.append(btn);
  }
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, 'Строительство', () => industryPanel());
  action(row, 'Экономика', () => window.MEngine?.economy());
  action(row, 'Армия', () => window.panel(4));
  note('Заказ занимает производственную линию. Готовая техника поступает на склад и может быть развёрнута в формирования; гражданская продукция идёт в экономику.');
}

export function orderSetup(it, catalog = ui.state.production, preselected=null, returnTo=factoryPanel) {
  const maxQty = catalog.max_quantity || Number.MAX_SAFE_INTEGER;
  const steelHave = Math.max(0, Number(catalog.steel_available) || 0);
  const steelPrice = Math.max(0, Number(catalog.steel_price) || 0);
  const b = panelHead('Заказ · ' + it.name, `${money(it.cost, 2)} за единицу · ${it.days} дн. на линии`,returnTo);
  if(it.factory_name)stat('Требуется',it.factory_name);
  note('При нехватке линий заказ ждёт в очереди. Средства, материалы и работники резервируются сразу.');
  stat('Ресурсы на единицу', `сталь ${fmt(it.steel, 1)} · личный состав ${fmt(it.manpower, 0)}`);
  stat('Сталь на складе', `${fmt(steelHave, 1)} · импорт ${money(steelPrice, 3)} / ед.`);
  const materials = it.materials || {};
  const materialResources = catalog.material_resources || {};
  if (Object.keys(materials).length) {
    stat('Сырьё на единицу', Object.entries(materials).map(([key, amount]) =>
      `${key} ${fmt(amount, 3)} · склад ${fmt(materialResources[key]?.stock, 3)}`
    ).join(' · '));
  }
  let model=null;
  if(it.variants?.length){
    const variants=it.variants;
    model=preselected||variants.find(v=>v.unlocked)?.name;
    const preview=el('img',{style:{width:'100%',height:'115px',objectFit:'cover',borderRadius:'10px'}});
    preview.onerror=()=>{preview.hidden=true;};
    const info=el('small',{});
    b.append(info);
    const show=()=>{
      const v=variants.find(v=>v.name===model);
      preview.hidden = !v.photo;
      if (v.photo) preview.src='photos/'+v.photo+'.jpg';
      const pace = ['tank','apc','artillery','launcher','aircraft','helicopter','ship'].includes(it.recipe)
        ? ' · темп движения: '+v.pace+' км/день' : '';
      info.textContent=(v.fictional?v.description+' ':'')+model+' · в строю: '+fmt(deployedCount(ui.state.units||[],it.recipe,model),0)+' · на складе: '+fmt(catalog.model_stock?.[it.recipe]?.[model]||catalog.stock_by_model?.[model]||0,0)+pace;
    };
    if(model){show();b.append(preview)}
    select(b,'Модель',variants.filter(v=>v.unlocked).map(v=>[v.name,v.name]),model,v=>{model=v;show();update()});
    note(it.recipe==='ship'?'Схематический силуэт · игровая последовательность освоения.':'Фотография семейства · стоимость по классу.');
    if(variants.some(v=>!v.unlocked))action(b,'◇ Исследовать модификации',()=>import('./technology.js').then(m=>m.showFleet(it.recipe)));
  }
  if(it.military && it.recipe!=='ammo')stat('В строю · вся категория',fmt(deployedCount(ui.state.units||[],it.recipe),0));
  else stat('На складе', fmt((ui.state.production?.stock || {})[it.stock] || 0, 0));
  const row = el('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', marginTop: '8px' } });
  b.append(row);
  row.append(el('span', {}, 'Количество:'));
  const qty = el('input', { type: 'number', min: 1, max: maxQty, value: 1, style: { width: '70px' } });
  row.append(qty);
  const factories = el('input', {type:'number', min:1,  value:1, style:{width:'70px'}});
  row.append(el('label', {}, 'Заводы', factories));
  const total = el('b', {}, '');
  row.append(total);
  const quote = (n) => {
    const base = Number(it.cost) * n;
    const steelNeed = Number(it.steel) * n;
    const shortfall = Math.max(0, steelNeed - steelHave);
    const steelImportCost = shortfall * steelPrice;
    const materialImportCost = Object.entries(materials).reduce((sum, [key, perUnit]) => {
      const resource = materialResources[key] || {};
      const need = Number(perUnit) * n;
      return sum + Math.max(0, need - Number(resource.stock || 0)) * Number(resource.price || 0);
    }, 0);
    return { base, steelNeed, shortfall, importCost: steelImportCost + materialImportCost,
      materialImportCost, total: base + steelImportCost + materialImportCost };
  };
  const update = () => {
    const n = Math.max(1, Math.min(maxQty, Number(qty.value) || 1));
    qty.value = n;
    const q = quote(n);
    total.textContent = `${money(q.total, 2)}${q.importCost > 0 ? ' (сырьевой импорт ' + money(q.importCost, 2) + ')' : ''} · ${Math.ceil(it.days * n * 100 / (it.variants?.find(v=>v.name===model)?.efficiency||100) / Math.max(1, Number(factories.value) || 1))} дн. · сталь ${fmt(q.steelNeed, 1)} · людей ${fmt(Number(it.manpower) * n, 0)}`;
  };
  qty.oninput = update;
  factories.oninput = update;
  update();
  const actions = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(actions);
  action(actions, 'Заказать', async () => {
    const n = Math.max(1, Math.min(maxQty, Number(qty.value) || 1));
    try {
      const out = await post('/api/production/order', { recipe: it.recipe, model, quantity: n, factories: Number(factories.value) });
      adoptState(out.state);
      toast('Заказ принят: ' + (out.order?.name || it.name));
      returnTo();
    } catch (e) {
      toast(errorText(e));
    }
  }, 'blue');
  action(actions, 'Назад', returnTo);
  note('Стоимость, импорт стали и сроки рассчитаны движком с учётом вашей экономики, оборонного бюджета и загрузки линий.');
}
