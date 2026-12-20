/* Countries, dossier, news, journal and summary panels. */
import { M, box, el, esc, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, countryName, currency, dateAt, player } from '../store.js';
import { panelHead, line, stat, action, chip, note, afterState, ensureState, money, sectionTitle, input } from './base.js';
import { openChatWith } from './diplomacy.js';

let countryList = null;
let countryQuery = '';
let countryContinent = '';
let countrySort = 'gdp';

async function loadWorldCountries() {
  if (!countryList) {
    try {
      const res = await get('/api/world/countries');
      countryList = res.countries || [];
    } catch (e) { toast(errorText(e)); countryList = []; }
  }
  return countryList;
}

import {flag} from '../flags.js';
export async function countriesPanel() {
  if (!ensureState()) return;
  const b = panelHead('Страны мира', `${Object.keys(ui.state.countries || {}).length} государств · отношения и досье`);
  const rows = (await loadWorldCountries()).map(r=>({...r,...ui.state.countries[r.cc]}));
  const bar = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' } });
  b.append(bar);
  const search = el('input', { placeholder: 'Поиск: название, столица…', value: countryQuery, style: { flex: '1 1 180px' } });
  bar.append(search);
  const continents = ['', ...new Set(rows.map(r => r.continent).filter(Boolean))];
  const cont = el('select', {});
  for (const c of continents) {
    const o = el('option', { value: c }, c || 'Все континенты');
    if (c === countryContinent) o.selected = true;
    cont.append(o);
  }
  bar.append(cont);
  const quick=el('div',{style:{display:'flex',flexWrap:'wrap',gap:'4px'}});b.append(quick);
  for(const area of continents){const tab=el('button',{},area||'Весь мир');tab.onclick=()=>{cont.value=area;render()};quick.append(tab)}
  const sort = el('select', {});
  for (const [v, t] of [['gdp', 'По ВВП'], ['name', 'По названию'], ['population', 'По населению'], ['relation', 'По отношениям']]) {
    const o = el('option', { value: v }, t);
    if (v === countrySort) o.selected = true;
    sort.append(o);
  }
  bar.append(sort);
  const list = el('div', { id: 'countryList' });
  b.append(list);
  const render = () => {
    countryQuery = search.value;
    countryContinent = cont.value;
    countrySort = sort.value;
    list.replaceChildren();
    const q = countryQuery.toLowerCase().trim();
    let items = rows.filter(r => {
      if (r.cc === player()) return false;
      if (countryContinent && r.continent !== countryContinent) return false;
      if (!q) return true;
      return (r.name || '').toLowerCase().includes(q) || (r.capital || '').toLowerCase().includes(q) || r.cc.toLowerCase().includes(q);
    });
    if (countrySort === 'name') items.sort((a, c) => (a.name || '').localeCompare(c.name || '', 'ru'));
    else if (countrySort === 'population') items.sort((a, c) => (c.population || 0) - (a.population || 0));
    else if (countrySort === 'relation') items.sort((a, c) => (c.relation ?? -1) - (a.relation ?? -1));
    else items.sort((a, c) => (c.gdp_usd || 0) - (a.gdp_usd || 0));
    for (const r of items) {
      const btn = el('button', { style: { display: 'block', width: '100%', textAlign: 'left', margin: '4px 0' } });
      btn.append(el('div', { class: 'stat' }, el('span', {}, flag(r.cc,r.flag), ` ${r.name} · ${r.cc}`), el('b', {}, r.relation != null ? `${fmt(r.relation, 0)} · ${r.relation_label || ''}` : '')));
      btn.append(el('small', {}, `${r.capital || ''} · ${r.continent || ''} · ВВП $${fmt(r.gdp_usd, 1)} млрд · ${fmt(r.population / 1e6, 1)} млн чел.`));
      btn.onclick = () => dossierPanel(r.cc);
      list.append(btn);
    }
    if (!items.length) list.append(el('small', {}, 'Страны не найдены.'));
  };
  search.oninput = render;
  cont.onchange = render;
  sort.onchange = render;
  render();
  note('Нажмите на страну, чтобы открыть досье. Дипломатические переговоры доступны из досье.');
}

export async function dossierPanel(cc, zone = null) {
  if (!ensureState()) return;
  cc = String(cc || '').toUpperCase();
  if (cc === player()) { economyOrCountry(); return; }
  let res;
  try { res = await get('/api/world/countries/' + encodeURIComponent(cc)); }
  catch (e) { toast(errorText(e)); return countriesPanel(); }
  const d = res.dossier || res.country || {};
  const b = panelHead(d.name || countryName(cc), `${d.capital || ''} · ${d.continent || ''} · ${d.regime || ''}`);
  b.querySelector('h2').prepend(flag(cc,d.flag));
  if (zone && Number.isInteger(zone.i) && cc !== player()) {
    const battle = ui.state.conflicts?.[zone.i];
    const controls = el('div', {class:'campaignControls'});
    b.append(controls);
    controls.append(el('strong', {}, zone.name));
    const homes = ui.state.damaged_homes?.[zone.i];
    if (homes) controls.append(el('small', {}, 'Повреждено домов · ' + homes + ' (игровая оценка)' +
      (battle ? '' : ' · идёт восстановление')));
    if (battle?.pending) controls.append(el('small', {}, battle.pending.label));
    async function command(action, model) {
      const result = await post('/api/conflict', {action, model, zone:zone.i});
      adoptState(result.state);
      M.redraw?.();
      await dossierPanel(cc, zone);
    }
    if (battle) {
      controls.append(el('span', {}, battle.controlled ? 'Под контролем' : 'Контроль · ' + fmt(battle.progress,1) + '%'),
        el('progress', {max:100,value:battle.progress}),
        el('small', {}, 'Ущерб инфраструктуре · ' + fmt(battle.damage,1)));
      for (const city of battle.cities || []) {
        const held = battle.held_cities?.includes(city);
        controls.append(el('small', {}, city + (held ? ' · под контролем' : ' · местная администрация')));
      }
      if (!battle.controlled) {
        controls.append(el('small', {}, 'Для удержания региона нужны сухопутные части на месте.'));
        for (const kind of ['missile','drone']) {
          for (const [model, count] of Object.entries(ui.state.production.model_stock?.[kind] || {})) {
            if (count < 1) continue;
            const button = action(controls, 'Поддержка · ' + model + ' (−1 из ' + count + ')', () => command(kind,model));
            button.disabled = battle.support_day === ui.state.day;
          }
        }
      }
      action(controls, 'Прекратить огонь и вернуть контроль', () => command('peace'));
    } else {
      action(controls, 'Начать конфликт за регион', () => {
        if (confirm('Начать конфликт за регион «' + zone.name + '»? Отношения ухудшатся на 50 очков.')) return command('begin');
      });
    }
  }
  if(cc==='RU'||cc==='UA') note('Крым и Севастополь · территория Украины под контролем России. Пунктир на востоке и юге отмечает области с оккупированными территориями, без линии фронта. Справка ООН, 2022.');
  if(d.staff)stat('Военнослужащие · справочно',fmt(d.staff,0));
  if(ui.state.scenario==='world2027') note('2027 · прогноз МВФ для доступных показателей. После старта — игровая динамика.');
  const rel = d.relation_to_player;
  if (rel != null) {
    stat('Отношения с вами', `${fmt(rel, 0)} / 100 · ${d.relation_label || ''}`);
    if ((d.relation_reasons || []).length) note(d.relation_reasons.join(' · '));
  }
  stat('Население', `${fmt(d.population / 1e6, 1)} млн чел.` + (d.population_year ? ` · ${d.population_year}` : ''));
  stat('ВВП', `$${fmt(d.gdp_usd, 1)} млрд` + (d.gdp_year ? ` · ${d.gdp_year}` : ''));
  stat('ВВП на душу', `$${fmt(d.gdp_per_capita, 0)}`);
  if (d.government) stat('Правительство', `${d.government}` + (d.gov_support != null ? ` · поддержка ${fmt(d.gov_support, 0)}%` : ''));
  if (d.leader || d.gov_leader) stat('Лидеры', [d.leader, d.gov_leader].filter(Boolean).join(' · '));
  if (d.stability != null) stat('Стабильность / жизнь', `${fmt(d.stability, 0)}% · ${fmt(d.life, 1)}` + (d.inflation != null ? ` · инфляция ${fmt(d.inflation, 1)}%` : ''));
  if (d.unemployment != null) stat('Безработица', fmt(d.unemployment, 1) + '%');
  if (d.currency) stat('Валюта', `${d.currency}${d.symbol ? ' (' + d.symbol + ')' : ''}`);
  if (d.regions_count != null) stat('Регионы / города', `${d.regions_count} · ${d.cities_count ?? '—'}`);
  if (d.orgs?.length) stat('Организации', d.orgs.join(' · '));
  if (d.industries) note('Отрасли: ' + d.industries);
  if (d.religions) note('Религии: ' + d.religions);
  if (d.trade_balance) {
    const t = d.trade_balance;
    const bal = Number(t.balance || 0);
    stat('Торговый баланс', `экспорт ${fmt(t.export, 2)} · импорт ${fmt(t.import, 2)} · сальдо ${bal >= 0 ? '+' : ''}${fmt(bal, 2)}`);
  }
  if ((d.agreements || []).length) {
    sectionTitle('Действующие соглашения');
    for (const a of d.agreements) line(a.title || a.type_label || a.type, true);
  }
  if ((d.parties || []).length) {
    sectionTitle('Партии и поддержка');
    for (const p of d.parties) {
      line(`${p.name} · ${fmt(p.support, 1)}%${p.ideology ? ' · ' + p.ideology : ''}`, true);
    }
  }
  if ((d.last_news || []).length) {
    sectionTitle('Последние новости');
    for (const n of d.last_news) line(`${n.date_label || n.date || ''} · ${n.title}`, true);
  }
  if (d.note) note(d.note);
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' } });
  b.append(row);
  action(row, '✉ Написать', async () => { await openChatWith(cc); }, 'blue');
  action(row, 'Показать на карте', () => {
    try {
      if (d.lat != null && d.lon != null && M.view) M.view.setView([Number(d.lat), Number(d.lon)], 5.5);
      else {
        const st = ui.state?.countries?.[cc];
        if (st?.capital_lat != null) M.view.setView([st.capital_lat, st.capital_lon], 6);
      }
    } catch { /* ignore */ }
    window.panel(-1);
  });
  action(row, '‹ Страны', () => countriesPanel());
  action(row, 'Главное меню', () => window.MEngine?.openMenu('main'));
}

function economyOrCountry() {
  return window.MEngine?.economy?.();
}

export async function newsPanel() {
  if (!ensureState()) return;
  let items = ui.state.news || [];
  let category = 'Все';
  let q = '';
  const b = panelHead('Новости мира', `${items.length} публикаций`);
  const eventIndex = new Map((ui.state.events || []).map(event => [event.id, event]));
  const pending = news => eventIndex.get(news.event_id)?.decision_status === 'pending';
  const decisionCount = items.filter(pending).length;
  let onlyDecisions = false;
  const effectNames = {growth:'Рост ВВП', support:'Поддержка', inflation:'Инфляция', stability:'Стабильность', life:'Уровень жизни', unemployment:'Безработица', relation_all:'Отношения'};
  const activeEventMods = (ui.state.modifiers || []).filter(m => /^(event|decision):/.test(m.source || ''));
  if (activeEventMods.length) {
    const labels = { growth: 'рост ВВП', inflation: 'инфляция', stability: 'стабильность', life: 'уровень жизни', support: 'поддержка', unemployment: 'безработица', relation_all: 'отношения' };
    sectionTitle('Активные эффекты событий', String(activeEventMods.length));
    for (const m of activeEventMods.slice(0, 12)) {
      const left = Math.max(0, Number(m.expires_day || 0) - Number(ui.state.day || 0));
      const delta = Number(m.delta || 0);
      line(`${String(m.source || '').replace(/^(event|decision):/, '')} · ${labels[m.field] || m.field} ${delta >= 0 ? '+' : ''}${fmt(delta, 2)} · ещё ${left} дн.`, true);
    }
  }
  const bar = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginBottom: '6px' } });
  b.append(bar);
  const search = el('input', { placeholder: 'Поиск по новостям…', style: { flex: '1 1 160px' } });
  bar.append(search);
  if (decisionCount) action(bar, 'Ждут решения · ' + decisionCount, (_, button) => {
    onlyDecisions = !onlyDecisions;
    button.classList.toggle('blue', onlyDecisions);
    render();
  });
  const list = el('div');
  b.append(list);
  const cats = ['Все', ...new Set(items.map(n => n.category).filter(Boolean))];
  const catRow = el('div', { style: { display: 'flex', gap: '5px', flexWrap: 'wrap', marginBottom: '6px' } });
  b.insertBefore(catRow, list);
  const render = () => {
    if (q) {
      const ql = q.toLowerCase();
      items = (ui.state.news || []).filter(n => (n.title || '').toLowerCase().includes(ql) || (n.text || '').toLowerCase().includes(ql));
    } else items = ui.state.news || [];
    list.replaceChildren();
    const shown = items.filter(n => (!onlyDecisions || pending(n)) && (category === 'Все' || n.category === category));
    if (!shown.length) { list.append(el('small', {}, 'Новостей пока нет.')); return; }
    for (const n of shown) {
      const d = el('div', { style: { padding: '8px 0', borderBottom: '1px solid #ffffff10' } });
      d.append(el('div', { class: 'stat' }, el('span', { style: { fontWeight: 600 } }, n.title || ''), el('b', { style: { fontSize: '11px' } }, n.date_label || n.date || '')));
      if (n.text && n.text !== n.title) d.append(el('div', { style: { fontSize: '12px', color: '#bfd0d8' } }, n.text));
      d.append(el('small', {}, `${n.category || 'Мир'}${n.country ? ' · ' + countryName(n.country) : ''}${n.importance ? ' · важность ' + n.importance : ''}${n.realism_score != null ? ` · правдоподобие ${fmt(n.realism_score, 0)}/100` : ''}`));
      const event = eventIndex.get(n.event_id);
      d.className = pending(n) ? 'newsItem pendingDecision' : 'newsItem';
      if (event?.realism_note) d.append(el('small', { style: { display: 'block', color: '#94aab6', marginTop: '3px' } }, `${event.realism_note} Оценка ИИ не является проверкой фактов.`));
      if (event?.decision_status === 'pending' && event.choices?.length) {
        const choices = el('div', { style: { display: 'grid', gap: '4px', marginTop: '7px' } });
        d.append(choices);
        for (const choice of event.choices) {
          const button = el('button', { style: { textAlign: 'left', whiteSpace: 'normal' } });
          button.append(el('span', { style: { fontWeight: 600 } }, choice.title), el('small', { style: { display: 'block', whiteSpace: 'normal' } }, choice.description || ''));
          const effects = Object.entries(choice.effects || {}).filter(([,value]) => value)
            .map(([key,value]) => (effectNames[key] || key) + ' ' + (value > 0 ? '+' : '') + fmt(value, 2));
          if (effects.length) button.append(el('small', {class:'decisionEffects'}, effects.join(' · ') + ' на ' + choice.duration + ' дн.'));
          if (choice.relation_delta && event.country && event.country !== player()) {
            button.append(el('small', {class:'decisionEffects'}, 'Отношения · ' + countryName(event.country) + ' ' + (choice.relation_delta > 0 ? '+' : '') + fmt(choice.relation_delta,2)));
          }
          button.onclick = async () => {
            try {
              const out = await post(`/api/events/${encodeURIComponent(event.id)}/decision`, { choice_id: choice.id });
              adoptState(out.state);
              toast('Решение принято: ' + choice.title);
              window.panel(2);
            } catch (e) { toast(errorText(e)); }
          };
          choices.append(button);
        }
        const custom = el('textarea', { placeholder: 'Или опишите собственный вариант решения…', style: { width: '100%', minHeight: '54px', marginTop: '3px' } });
        const customRow = el('div', { style: { display: 'flex', gap: '5px', alignItems: 'center' } });
        const customButton = el('button', {}, 'Оценить и применить свой вариант');
        customButton.onclick = async () => {
          if (!custom.value.trim()) return toast('Опишите собственный вариант');
          customButton.disabled = true;
          try {
            const out = await post(`/api/events/${encodeURIComponent(event.id)}/decision`, { custom_text: custom.value.trim() });
            adoptState(out.state);
            toast(`Вариант оценён: ${fmt(out.decision?.assessment_score, 0)}/100`);
            window.panel(2);
          } catch (e) {
            customButton.disabled = false;
            toast(errorText(e));
          }
        };
        customRow.append(customButton);
        d.append(custom, customRow);
      } else if (event?.decision_status === 'resolved' && event.decision) {
        d.append(el('small', { style: { display: 'block', color: '#ade3da', marginTop: '5px' } }, `Решение: ${event.decision.title}${event.decision.assessment_score != null ? ` · оценка ${fmt(event.decision.assessment_score, 0)}/100` : ''}`));
      }
      if (n.country && n.country !== player()) {
        d.append(el('button', { style: { marginTop: '5px' }, onclick: () => dossierPanel(n.country) }, 'Досье · ' + countryName(n.country)));
      }
      list.append(d);
    }
  };
  const renderCats = () => {
    catRow.replaceChildren();
    for (const c of cats) {
      catRow.append(el('button', {
        class: category === c ? 'blue' : '',
        onclick: () => { category = c; renderCats(); render(); },
      }, c));
    }
  };
  search.oninput = () => { q = search.value; render(); };
  renderCats();
  render();
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '8px' } });
  b.append(row);
  action(row, 'Обновить', async () => { await refreshStateSafe(); window.panel(2); });
  action(row, 'Журнал', () => journalPanel());
  action(row, '📰 Событие ИИ', async () => {
    const res = await post('/api/ai/event', {});
    adoptState(res.state);
    toast('Событие: ' + (res.event?.title || res.event?.text || 'создано'));
    window.panel(2);
  });
}

async function refreshStateSafe() {
  try {
    const st = await get('/api/game/state');
    adoptState(st);
  } catch (e) { toast(errorText(e)); }
}

export async function journalPanel() {
  if (!ensureState()) return;
  const b = panelHead('Журнал решений', `записей: ${(ui.state.journal || []).length}`);
  if (ui.state.summary) action(b, 'Итоги последней перемотки', () => summaryPanel(ui.state.summary), 'blue');
  action(b, 'Новости мира', () => window.panel(2));
  action(b, 'Обзор и статистика', () => summaryPanel());
  const items = ui.state.journal || [];
  if (!items.length) note('Журнал пока пуст.');
  for (const j of items.slice(0, 150)) {
    const d = el('div', { style: { padding: '5px 0', borderBottom: '1px solid #ffffff0c', fontSize: '12px' } });
    d.append(el('small', {}, (j.date_label || dateAt(j.day)) + ' · ' + (j.kind || '')));
    d.append(el('div', {}, j.text || ''));
    b.append(d);
  }
}

export function summaryPanel(summary = null) {
  if (!ensureState()) return;
  const s = summary || ui.state.summary;
  const b = panelHead(s ? 'Итоги перемотки' : 'Сводка', s ? `${s.from_label || ''} → ${s.to_label || ''}` : `${ui.state.player_country?.name || ''} · ${dateAt(ui.state.day)}`);
  if (s) {
    stat('Прошло дней', `${s.days}${s.stop_reason ? ' · остановка: ' + (s.stop_detail || s.stop_reason) : ''}`);
    if (s.delta) {
      const names = { gdp: 'ВВП', cash: 'Казна', stability: 'Стабильность', inflation: 'Инфляция', unemployment: 'Безработица', life: 'Уровень жизни', debt: 'Долг', debt_pct: 'Долг % ВВП', gov_support: 'Поддержка' };
      const bits = Object.entries(s.delta).filter(([k]) => names[k]).map(([k, v]) => `${names[k]} ${v >= 0 ? '+' : ''}${fmt(v, 2)}`);
      if (bits.length) stat('Изменения', bits.join(' · '));
    }
    if ((s.projects || []).length) {
      sectionTitle('Завершённые проекты');
      for (const p of s.projects) line(`${p.type === 'order' ? 'Заказ' : 'Объект'}: ${p.name}${p.region ? ' · ' + p.region : ''}${p.quantity ? ' × ' + p.quantity : ''}`, true);
    }
    const operations = s.operations || {};
    if (operations.construction?.length) {
      sectionTitle('Ещё строится', `${operations.construction.length}`);
      for (const p of operations.construction.slice(0, 10)) {
        line(`${p.name}${p.region ? ' · ' + p.region : ''} · ${p.progress}% · ${p.paused ? 'пауза' : `${p.days_left} дн.`}`, true);
      }
    }
    if (operations.production_orders?.length) {
      sectionTitle('Заказы в производстве', `${operations.production_orders.length}`);
      for (const p of operations.production_orders.slice(0, 10)) {
        line(`${p.name} × ${p.quantity} · ${p.days_left} дн.`, true);
      }
    }
    if (operations.shortages?.length) {
      sectionTitle('Риски и нехватка');
      for (const shortage of operations.shortages) line(shortage, true);
    }
    if (operations.production_lines) {
      const p = operations.production_lines;
      stat('Производственные линии', `${p.used}/${p.capacity} занято · свободно ${p.free} · личный состав ${fmt(operations.manpower_available, 0)}`);
    }
    if (s.news_generation) {
      const g = s.news_generation;
      stat('Сводка событий', `${g.count || 0} новостей · ${g.source === 'ai' ? 'ИИ' : 'движок'}${g.accepted_by_model ? ` · принято ${g.accepted_by_model}` : ''}`);
      if (g.warning) note(g.warning);
    }
    if ((s.events || []).length) {
      sectionTitle('События');
      for (const e of s.events) line(`${e.date_label || ''} · ${e.title || e.text || ''}`, true);
    }
    if ((s.new_news || []).length) {
      sectionTitle('Новые публикации', `${s.new_news.length}`);
      for (const n of s.new_news.slice(0, 20)) line(`${n.category || ''} · ${n.title || ''}`, true);
    }
    const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' } });
    b.append(row);
    action(row, 'Пропустить время', () => window.panel(8), 'blue');
    action(row, 'Армия', () => window.panel(4));
    action(row, 'Строительство', () => window.panel(3));
    if (typeof summary === 'object' && summary !== ui.state.summary) action(row, 'Закрыть', () => window.panel(-1));
    return;
  }
  const pc = ui.state.player_country || {};
  const st = ui.state.stats || {};
  stat('Держава', `${pc.name || ''} · ${pc.regime || ''} · лидер ${pc.gov_leader || pc.leader || '—'}`);
  stat('Население', `${fmt(pc.population / 1e6, 2)} млн чел.`);
  stat('ВВП / рост', `${fmt(pc.gdp, 1)} млрд ${pc.currency || ''} · $${fmt(pc.gdp_usd, 1)} млрд · ${fmt(pc.growth, 2)}%`);
  stat('Казна / долг', `${money(pc.cash)} · долг ${fmt(pc.debt, 1)} млрд (${fmt(pc.debt_pct, 1)}% ВВП)`);
  stat('Стабильность / поддержка / жизнь', `${fmt(pc.stability, 0)}% · ${fmt(pc.gov_support, 0)}% · ${fmt(pc.life, 1)}`);
  stat('Инфляция / безработица', `${fmt(pc.inflation, 1)}% · ${fmt(pc.unemployment, 1)}%`);
  stat('Правительство / выборы', `${pc.government || '—'} · ${dateAt(pc.election_day)}`);
  sectionTitle('Активы');
  stat('Объекты', `${(ui.state.buildings || []).filter(b => b.status === 'active').length} действующих · ${(ui.state.buildings || []).filter(b => b.status === 'building').length} строится`);
  stat('Производство', `линии ${ui.state.production?.used || 0}/${ui.state.production?.capacity || 0} · личный состав ${fmt(ui.state.production?.manpower_available, 0)}`);
  stat('Формирования', `${(ui.state.units || []).length} шт.`);
  stat('Соглашения', `${(ui.state.agreements || []).filter(a => a.status === 'active').length} действующих`);
  if (ui.state.branch_info) note('Альтернативная ветвь истории · создана ' + (ui.state.branch_info.created || ''));
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '10px' } });
  b.append(row);
  action(row, 'Пропустить время', () => window.panel(8), 'blue');
  action(row, 'Журнал', () => journalPanel());
  action(row, 'Новости', () => window.panel(2));
  action(row, 'Экономика', () => window.MEngine?.economy());
  action(row, 'Строительство', () => window.panel(3));
}
