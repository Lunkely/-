/* Budget, politics and world market panels. */
import { M, box, el, esc, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, countryName, currency, dateAt } from '../store.js';
import { panelHead, line, stat, action, note, afterState, ensureState, money, partyBars, sectionTitle } from './base.js';

const BUDGET_LABELS = {
  tax: 'Налоговая нагрузка', social: 'Социальные выплаты', health: 'Здравоохранение',
  edu: 'Образование', def: 'Оборона', infra: 'Инфраструктура', science: 'Наука',
};

export async function economyPanel() {
  if (!ensureState()) return;
  let e;
  try { e = await get('/api/economy'); } catch (err) { toast(errorText(err)); return; }
  const b = panelHead('Экономика и бюджет', `${e.name} · ${dateAt(ui.state.day)} · ${e.currency}`);
  stat('ВВП', `${fmt(e.gdp, 1)} млрд ${e.currency} · $${fmt(e.gdp_usd, 1)} млрд`);
  stat('Казна', money(e.cash, 1));
  stat('Долг', `${fmt(e.debt, 1)} млрд · ${fmt(e.debt_pct, 1)}% ВВП · рейтинг ${e.credit_rating}`);
  stat('Годовой баланс', `${e.annual.balance >= 0 ? '+' : ''}${fmt(e.annual.balance, 1)} млрд`);
  stat('Доходы / расходы · год', `${fmt(e.annual.revenue, 1)} / ${fmt(e.annual.spending, 1)} млрд`);
  stat('Рост / инфляция / безработица', `${fmt(e.growth, 2)}% · ${fmt(e.inflation, 1)}% · ${fmt(e.unemployment, 1)}%`);
  stat('Жизнь / стабильность / поддержка', `${fmt(e.life, 1)} · ${fmt(e.stability, 1)}% · ${fmt(e.gov_support, 1)}%`);
  stat('Правительство / выборы', `${e.government || '—'} · ${dateAt(e.election_day)}`);
  stat('Торговля ресурсами', `${e.resource_trade_daily >= 0 ? '+' : ''}${fmt(e.resource_trade_daily, 3)} / день · всего ${fmt(e.resource_trade_total, 1)} млрд`);

  sectionTitle('Бюджетные параметры', 'в % ВВП');
  const controls = el('div');
  b.append(controls);
  const pending = { tax: Number(e.tax), ...Object.fromEntries(Object.entries(e.spending || {}).map(([k, v]) => [k, Number(v)])) };
  for (const [key, label] of Object.entries(BUDGET_LABELS)) {
    const lim = e.limits?.[key] || [0, 100];
    const row = el('div', { style: { margin: '7px 0' } });
    const head = el('div', { class: 'stat' });
    const out = el('b', {}, fmt(pending[key] ?? 0, 2) + '%');
    head.append(el('span', {}, label), out);
    row.append(head);
    const slider = el('input', { type: 'range', min: lim[0], max: lim[1], step: key === 'tax' ? 0.5 : 0.1, value: pending[key] ?? 0, style: { width: '100%', padding: 0 } });
    slider.oninput = () => { pending[key] = Number(slider.value); out.textContent = fmt(slider.value, 2) + '%'; };
    row.className='budgetLine';
    const render=()=>{out.textContent=fmt(slider.value,2)+'% · '+money((ui.state.player_country.gdp||0)*slider.value/100,2)};
    slider.addEventListener('input',render);render();
    row.append(slider);
    controls.append(row);
  }
  note('Казна и потоки ресурсов — игровые оценки. Ползунки показывают долю ВВП и сумму за год.');
  const applyRow = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(applyRow);
  action(applyRow, 'Применить бюджет', async () => {
    const body = { tax: pending.tax, spending: {} };
    for (const k of Object.keys(BUDGET_LABELS)) if (k !== 'tax') body.spending[k] = pending[k];
    const res = await post('/api/budget', body);
    adoptState(res.state);
    toast(res.changes?.length ? 'Бюджет изменён: ' + res.changes.join(', ') : 'Бюджет без изменений');
    economyPanel();
  }, 'blue');
  action(applyRow, 'Сбросить', () => economyPanel());
  action(applyRow, 'Выборы и партии', () => politicsPanel());
  action(applyRow, 'Ресурсы и рынок', () => marketPanel());
  action(applyRow, 'Строительство', () => window.MEngine?.industry());
  note('Изменение налогов и расходов влияет на рост, стабильность, поддержку и обслуживание долга. Дефицит финансируется долгом; казна не может уйти в бесконечный минус.');
  if ((e.history || []).length > 1) {
    sectionTitle('Динамика', `точек: ${e.history.length}`);
    const last = e.history.slice(-8).reverse();
    for (const h of last) {
      line(`${dateAt(h.day)} · ВВП ${fmt(h.gdp, 1)} · казна ${fmt(h.cash, 1)} · стабильность ${fmt(h.stability, 1)}%`, true);
    }
  }
}

export async function politicsPanel() {
  if (!ensureState()) return;
  let e;
  try { e = await get('/api/economy'); } catch (err) { toast(errorText(err)); return; }
  const b = panelHead('Политика и выборы', `${e.name} · правительство «${e.government || '—'}»`);
  stat('Поддержка правительства', fmt(e.gov_support, 1) + '%');
  stat('Стабильность', fmt(e.stability, 1) + '%');
  stat('Доверие / жизнь', `${fmt(e.life, 1)} · инфляция ${fmt(e.inflation, 1)}%`);
  stat('Следующие выборы', `${dateAt(e.election_day)} · через ${Math.max(0, e.election_day - ui.state.day)} дн.`);
  const politics = e.politics || {};
  stat('Политическая сила', `${fmt(politics.political_power, 1)} / 200`);
  const lawSpending = Number(politics.modifiers?.spending || 0);
  if (lawSpending) stat('Нагрузка законов на бюджет', `${lawSpending > 0 ? '+' : ''}${fmt(lawSpending, 1)}% ВВП`);
  sectionTitle('Рейтинги партий');
  partyBars(e.parties, e.government);
  for (const p of e.parties || []) line(`${p.name} · ${p.ideology || 'идеология не указана'}`, true);
  if (politics.campaign) {
    stat('Предвыборная кампания', politics.campaign.party);
  } else if (e.parties?.length > 1) {
    const choice = el('select', {'aria-label':'Поддержать партию'},
      ...e.parties.map(p => el('option', {value:p.name}, p.name)));
    b.append(choice);
    note('Одна кампания до выборов. К рейтингу партии при подсчёте голосов прибавится 8 очков до нормализации.');
    const start = action(b, 'Начать кампанию · 30 силы', async () => {
      const result = await post('/api/politics/campaign', {party:choice.value});
      adoptState(result.state);
      await politicsPanel();
    }, 'blue');
    start.disabled = politics.political_power < 30;
  }
  sectionTitle('Законы');
  for (const [law, config] of Object.entries(politics.law_options || {})) {
    const row = el('div', { style: { display: 'grid', gap: '5px', margin: '8px 0', padding: '7px', border: '1px solid #ffffff18', borderRadius: '6px' } });
    const current = politics.laws?.[law];
    const choices = Object.entries(config.choices || {});
    const select = el('select', { 'aria-label': config.label },
      ...choices.map(([key, choice]) => el('option', { value: key }, choice.label)));
    select.value = current || '';
    const description = el('small', {}, `${config.label} · цена ${config.cost} силы`);
    const detail = el('small', {});
    const updateDetail = () => {
      const choice = config.choices?.[select.value];
      detail.textContent = `${choice?.description || ''}${select.value === current ? ' · действует' : ''}`;
    };
    select.onchange = updateDetail;
    updateDetail();
    row.append(description, select, detail);
    action(row, 'Принять закон', async () => {
      const res = await post('/api/politics/law', { law, choice: select.value });
      adoptState(res.state);
      toast('Закон принят');
      politicsPanel();
    }, 'blue');
    b.append(row);
  }
  sectionTitle('Кабинет · назначение министров');
  for (const [ministry, label] of Object.entries(politics.ministries || {})) {
    const row = el('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '6px', margin: '6px 0' } });
    row.append(el('span', {}, `${label}:`));
    const select = el('select', { 'aria-label': `${label} · партия` },
      ...(e.parties || []).map(p => el('option', { value: p.name }, p.name)));
    select.value = politics.cabinet?.[ministry] || e.government || '';
    row.append(select);
    action(row, 'Назначить · 20', async () => {
      const res = await post('/api/politics/cabinet', { ministry, party: select.value });
      adoptState(res.state);
      toast('Министр назначен');
      politicsPanel();
    });
    b.append(row);
  }
  note('Политическая сила накапливается со временем. Законы и назначения требуют поддержки парламента; выборы обновляют правительство и его кабинет.');
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, '‹ Бюджет', () => economyPanel());
  action(row, 'Строительство', () => window.MEngine?.industry());
  action(row, 'Новости', () => window.panel(2));
}

let marketKey='';
export async function marketPanel() {
  if (!ensureState()) return;
  let m;
  try { m = await get('/api/world/market'); } catch (err) { toast(errorText(err)); return; }
  const b = panelHead('Ресурсы и мировой рынок', `${countryName(m.country)} · ${dateAt(ui.state.day)}`);
  stat('Торговля ресурсами', `${m.resource_trade_daily >= 0 ? '+' : ''}${fmt(m.resource_trade_daily, 3)} / день · всего ${fmt(m.resource_trade_total, 1)} млрд`);
  const filter=el('select',{'aria-label':'Выбор ресурса'},m.market.map(r=>el('option',{value:r.key},r.name)));
  b.append(filter);
  const narrow=()=>b.querySelectorAll('[data-resource]').forEach(n=>n.hidden=Boolean(filter.value && filter.value!==n.dataset.resource));
  filter.value=m.market.some(r=>r.key===marketKey)?marketKey:(m.market[0]?.key||'');
  filter.onchange=()=>{marketKey=filter.value;narrow()};
  for (const r of m.market || []) {
    const res = m.resources?.[r.key] || {};
    const d = el('div', { style: { padding: '7px 0', borderBottom: '1px solid #ffffff10' } });
    const trend = Number(r.change_pct || 0);
    d.append(el('div', { class: 'stat' },
      el('span', {}, r.name || r.key),
      el('b', { style: { color: trend > 0 ? '#f0a58f' : trend < 0 ? '#9fe3c3' : '#fff' } },
        `${fmt(r.price, 2)} ${r.unit || ''} · ${trend >= 0 ? '+' : ''}${fmt(trend, 1)}%`)));
    d.append(el('small', {}, `Запас ${fmt(res.stock, 3)} · добыча ${fmt(res.production, 3)} · потребление ${fmt(res.consumption, 3)} · импорт ${fmt(res.import, 3)} · экспорт ${fmt(res.export, 3)}`));
    if (Math.abs(Number(r.change_30d || 0)) > 0.05) d.append(el('small', {}, `За 30 дней: ${r.change_30d >= 0 ? '+' : ''}${fmt(r.change_30d, 1)}%`));
    const modes={auto:'Автобаланс',import:'Импорт',export:'Экспорт',stop:'Остановлено'};
    const mode=el('select',{'aria-label':'Торговля · '+r.name},Object.entries(modes).map(([value,label])=>el('option',{value},label)));
    mode.value=res.order?.mode||'auto';
    const qty=el('input',{type:'number',min:0,max:1000000,step:'any',value:res.order?.amount||0,'aria-label':'Объём за день · '+r.name,style:{width:'112px'}});
    const price=el('small',{});
    const quote=()=>{
      qty.disabled=['stop','auto'].includes(mode.value);
      const available=Math.max(0,res.stock+res.production-res.consumption);
      const amount=mode.value==='export'?Math.min(+qty.value,available):-qty.value;
      price.textContent=qty.disabled?modes[mode.value]:money(amount*r.local_price,5)+' / день · по текущей цене';
    };
    mode.onchange=qty.oninput=quote;
    quote();
    const controls=el('div',{class:'tradeOrder',style:{display:'flex',flexWrap:'wrap',alignItems:'center',gap:'8px'}},mode,qty,price);
    async function save(stop){
      try{
        await post('/api/world/trade',{key:r.key,mode:stop?'stop':mode.value,amount:stop?0:Number(qty.value)});
        const y=box().scrollTop;
        await marketPanel();
        box().scrollTop=y;
        toast('Условия изменены со следующего дня');
      }catch(e){toast(errorText(e))}
    }
    action(controls,'Применить',()=>save(false),'blue');

    if(res.shortage) d.append(el('small',{},'Дефицит за сутки · '+fmt(res.shortage,4)));
    d.dataset.resource=r.key;
    d.append(controls);
    box().append(d);
  }
  narrow();
  if (m.trade_balance && Object.keys(m.trade_balance).length) {
    sectionTitle('Торговый баланс', 'крупнейшие партнёры');
    for (const [cc, t] of Object.entries(m.trade_balance)) {
      const bal = Number(t?.balance || 0);
      line(`${countryName(cc)} · экспорт ${fmt(t?.export, 2)} · импорт ${fmt(t?.import, 2)} · сальдо ${bal >= 0 ? '+' : ''}${fmt(bal, 2)}`, true);
    }
  }
  note('Мировые цены меняются ежедневно. Автобаланс покрывает дефицит и продаёт избыток сверх резерва. В ручном режиме выполняется только ваш приказ. Экспорт ограничен остатком после потребления. Объёмы — игровые агрегаты.');
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, '‹ Экономика', () => economyPanel());
  action(row, 'Производство', () => window.MEngine?.factory());
  action(row, 'Обновить', () => marketPanel());
}
