/* Science and technology panel: 12 branches, prerequisites, international projects and licenses. */
import { M, box, el, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState } from '../store.js';
import { panelHead, stat, action, note, sectionTitle, progress, ensureState, money } from './base.js';

const STATUS_LABEL = {
  researched: 'Изучено',
  licensed: 'По лицензии',
  active: 'В работе',
  available: 'Доступно',
  locked: 'Закрыто',
};

const EFFECT_LABELS = {
  production: 'Производство',
  power: 'Энергетика',
  growth: 'Рост ВВП',
  construction: 'Строительство',
  infrastructure: 'Инфраструктура',
  life: 'Качество жизни',
  stability: 'Стабильность',
  science: 'Наука',
  ecology: 'Экология',
  trade: 'Торговля',
  logistics: 'Логистика',
  agriculture: 'Сельское хозяйство',
  defense: 'Оборона',
};

let selectedTechId = null;
let selectedBranch = 'all';
let funding = 1.0;
let partnerPicks = new Set();
let partnerCache = {};
let openLicense = {};

function formatEffects(effects) {
  const entries = Object.entries(effects || {});
  if (!entries.length) return '—';
  return entries.map(([k, v]) => {
    const n = Number(v);
    const sign = n > 0 ? '+' : '';
    return `${EFFECT_LABELS[k] || k} ${sign}${fmt(n, Math.abs(n) < 1 ? 2 : 0)}`;
  }).join(' · ');
}

function bonusSummary(bonuses) {
  const entries = Object.entries(bonuses || {}).filter(([, v]) => Number(v) !== 0);
  if (!entries.length) return 'нет активных бонусов';
  return entries.map(([k, v]) => {
    const n = Number(v);
    return `${EFFECT_LABELS[k] || k} ${n > 0 ? '+' : ''}${fmt(n, Math.abs(n) < 1 ? 2 : 0)}`;
  }).join(' · ');
}

function countryLabel(cc) {
  return ui.state?.countries?.[cc]?.name || cc;
}

async function getPartners(techId) {
  if (partnerCache[techId]) return partnerCache[techId];
  try {
    const res = await get('/api/technology/partners/' + encodeURIComponent(techId));
    partnerCache[techId] = res.partners || [];
  } catch (e) {
    partnerCache[techId] = [];
    toast('Не удалось загрузить партнёров: ' + errorText(e));
  }
  return partnerCache[techId];
}

async function afterAction(res) {
  if (res && res.state) adoptState(res.state);
  try { window.refresh?.(); } catch { /* ignore */ }
  await technologyPanel();
}

export async function technologyPanel() {
  if (!ensureState()) return;
  let d;
  try {
    d = await get('/api/technology');
  } catch (e) {
    panelHead('Наука и технологии', 'Не удалось загрузить каталог исследований');
    note(errorText(e));
    const row = el('div', { class: 'row', style: { marginTop: '8px' } });
    box().append(row);
    action(row, 'Повторить', () => technologyPanel(), 'blue');
    return;
  }
  const b = panelHead('Наука и технологии',
    `Исследований: ${d.researched_count} · лицензий: ${d.licenses_count} · 12 направлений`);

  stat('Научные специалисты', `${fmt(d.specialists, 1)} тыс. чел.`);
  stat('Научная инфраструктура', fmt(d.science_infra, 1));
  stat('Действующие бонусы', bonusSummary(d.bonuses));

  /* Active research ------------------------------------------------------ */
  if (d.active) {
    sectionTitle('Текущее исследование', d.active.name || d.active.tech || '');
    const pct = Math.round(Math.max(0, Math.min(1, Number(d.active.progress) || 0)) * 100);
    b.append(progress(pct));
    stat('Прогресс', `${pct}% · осталось ${fmt(d.active.days_left, 0)} дн.`);
    stat('Финансирование',
      `×${fmt(d.active.funding, 2)} · ${fmt(d.active.daily_cost, 3)} ${d.currency_symbol || ''}/день`);
    if ((d.active.partners || []).length) {
      stat('Партнёры проекта', d.active.partners.map(countryLabel).join(' · '));
    }
    stat('Скорость', `×${fmt(d.active.speed, 2)} · вложено ${money(d.active.spent, 2)}`);
    const row = el('div', { class: 'row', style: { marginTop: '6px' } });
    b.append(row);
    action(row, 'Отменить исследование', async () => {
      const res = await post('/api/technology/cancel', {});
      await afterAction(res);
    });
  }

  /* Branch filter -------------------------------------------------------- */
  const filterWrap = el('div', { style: { display: 'flex', gap: '6px', alignItems: 'center', margin: '8px 0 2px' } });
  b.append(filterWrap);
  filterWrap.append(el('span', { style: { fontSize: '11px', color: '#8fb4c4' } }, 'Направление:'));
  const branchSel = el('select', { id: 'techBranch', style: { flex: '1 1 auto' } });
  const allOpt = el('option', { value: 'all' }, 'Все 12 направлений');
  if (selectedBranch === 'all') allOpt.selected = true;
  branchSel.append(allOpt);
  for (const br of d.branches || []) {
    const o = el('option', { value: br.id }, br.name);
    if (selectedBranch === br.id) o.selected = true;
    branchSel.append(o);
  }
  branchSel.onchange = () => { selectedBranch = branchSel.value; technologyPanel(); };
  filterWrap.append(branchSel);

  if (selectedBranch !== 'all' && !(d.branches || []).some(br => br.id === selectedBranch)) selectedBranch = 'all';

  /* Selected tech detail ------------------------------------------------ */
  const selected = selectedTechId ? (d.technologies || []).find(t => t.id === selectedTechId) : null;
  if (selected) {
    sectionTitle('Технология', selected.name);
    const detail = el('div', {
      style: { background: '#ffffff08', border: '1px solid #ffffff12', borderRadius: '12px', padding: '9px 11px', marginBottom: '6px' },
    });
    b.append(detail);
    detail.append(el('div', { style: { fontWeight: '600', fontSize: '13px' } }, `${selected.name} · ур. ${selected.tier}`));
    detail.append(el('div', { style: { fontSize: '11.5px', color: '#a9c2cf', marginTop: '2px' } },
      `${selected.branch_name} · ${STATUS_LABEL[selected.status] || selected.status}`));
    if (selected.desc) detail.append(el('div', { style: { fontSize: '11.5px', color: '#c0d5df', marginTop: '4px' } }, selected.desc));

    const moneyRow = el('div', { class: 'stat' });
    moneyRow.append(el('span', {}, 'Стоимость / срок'),
      el('b', {}, `${money(selected.cost, 2)} · ${fmt(selected.days, 0)} дн. · ${fmt(selected.daily_cost, 3)}/день`));
    detail.append(moneyRow);

    const specOk = !selected.lacks_specialists;
    const infraOk = !selected.lacks_infra;
    const reqRow = el('div', { class: 'stat' });
    reqRow.append(el('span', {}, 'Требования'),
      el('b', {}, `${specOk ? '✓' : '✗'} ${fmt(d.specialists, 1)}/${selected.specialists_req} спец. · ${infraOk ? '✓' : '✗'} ${fmt(d.science_infra, 1)}/${selected.infra_req} инфра`));
    detail.append(reqRow);

    if ((selected.requires || []).length) {
      const reqBits = selected.requires.map(id => {
        const rt = (d.technologies || []).find(x => x.id === id);
        const have = rt && ['researched', 'licensed', 'active'].includes(rt.status);
        return `${have ? '✓' : '✗'} ${rt?.name || id}`;
      });
      detail.append(el('div', { style: { fontSize: '11px', color: selected.missing_requires?.length ? '#ffb3a8' : '#a9d9c8', marginTop: '4px' } },
        'Предыдущие открытия: ' + reqBits.join(' · ')));
    }
    detail.append(el('div', { style: { fontSize: '11px', color: '#b7d2dd', marginTop: '4px' } },
      'Эффект: ' + formatEffects(selected.effects)));

    if (selected.status === 'available' && !d.active) {
      const setup = el('div', { style: { marginTop: '6px', display: 'flex', flexDirection: 'column', gap: '5px' } });
      detail.append(setup);
      const fRow = el('label', { style: { display: 'flex', alignItems: 'center', gap: '6px', fontSize: '11px', color: '#9ebac7', margin: 0 } });
      fRow.append(el('span', {}, 'Финансирование'));
      const fSel = el('select', { id: 'techFunding' });
      for (const [v, label] of [['0.5', '×0.5 · экономно'], ['0.75', '×0.75'], ['1.0', '×1.0 · обычно'], ['1.25', '×1.25'], ['1.5', '×1.5 · ускоренно']]) {
        const o = el('option', { value: v }, label);
        if (Math.abs(Number(v) - Number(funding)) < 1e-6) o.selected = true;
        fSel.append(o);
      }
      fSel.onchange = () => { funding = Number(fSel.value) || 1.0; };
      fRow.append(fSel);
      setup.append(fRow);

      const partners = await getPartners(selected.id);
      if (partners.length) {
        setup.append(el('div', { style: { fontSize: '11px', color: '#9ebac7' } },
          'Международный проект (до 2 партнёров — ускоряет и делит расходы):'));
        const pWrap = el('div', { style: { display: 'flex', gap: '4px', flexWrap: 'wrap' } });
        setup.append(pWrap);
        for (const p of partners.slice(0, 12)) {
          const chosen = partnerPicks.has(p.cc);
          const chip = el('button', {
            class: chosen ? 'blue' : '',
            dataset: { partnerCc: p.cc },
            title: `Отношения ${fmt(p.relation, 0)}${p.has_tech ? ' · уже владеет технологией' : ''}`,
            onclick: () => {
              if (partnerPicks.has(p.cc)) partnerPicks.delete(p.cc);
              else if (partnerPicks.size >= 2) { toast('В международном проекте не более двух партнёров'); return; }
              else partnerPicks.add(p.cc);
              technologyPanel();
            },
          }, `${p.name || p.cc}${p.has_tech ? ' ★' : ''}`);
          pWrap.append(chip);
        }
        if (partnerPicks.size) {
          setup.append(el('div', { style: { fontSize: '10.5px', color: '#8fd4c8' } },
            'Выбраны: ' + [...partnerPicks].map(countryLabel).join(', ')));
        }
      } else {
        setup.append(el('div', { style: { fontSize: '11px', color: '#8fb4c4' } },
          'Партнёры для этого проекта не требуются или недоступны.'));
      }

      const startRow = el('div', { class: 'row', style: { marginTop: '2px' } });
      setup.append(startRow);
      action(startRow, 'Начать исследование', async () => {
        let chosen = [...partnerPicks].filter(cc => partners.some(p => p.cc === cc));
        if (!chosen.length && partners.length) chosen = [];
        const res = await post('/api/technology/research', {
          tech_id: selected.id,
          funding: Number(funding) || 1.0,
          partners: chosen,
        });
        partnerPicks = new Set();
        await afterAction(res);
      }, 'blue');
    } else if (selected.status === 'locked') {
      const reasons = [];
      if ((selected.missing_requires || []).length) {
        const names = selected.missing_requires.map(id => (d.technologies || []).find(x => x.id === id)?.name || id);
        reasons.push('не выполнены: ' + names.join(', '));
      }
      if (selected.lacks_specialists) reasons.push('не хватает научных специалистов');
      if (selected.lacks_infra) reasons.push('не хватает научной инфраструктуры (университеты и центры)');
      detail.append(el('div', { style: { fontSize: '11px', color: '#ffb3a8', marginTop: '4px' } },
        'Недоступно: ' + (reasons.join(' · ') || 'требования не выполнены')));
    } else if (selected.status === 'available' && d.active) {
      detail.append(el('div', { style: { fontSize: '11px', color: '#8fb4c4', marginTop: '4px' } },
        'Сначала завершите или отмените текущее исследование.'));
    } else if (selected.status === 'active') {
      const row = el('div', { class: 'row', style: { marginTop: '5px' } });
      detail.append(row);
      action(row, 'Отменить исследование', async () => {
        const res = await post('/api/technology/cancel', {});
        await afterAction(res);
      });
    }
  } else {
    note('Выберите технологию в списке, чтобы увидеть требования, эффект и начать исследование.');
  }

  /* Technologies by branch ---------------------------------------------- */
  const techs = d.technologies || [];
  const branches = (d.branches || []).filter(br => selectedBranch === 'all' || br.id === selectedBranch);
  for (const br of branches) {
    const list = techs.filter(t => t.branch === br.id && !t.id.startsWith('fleet_')).sort((a, c) => a.tier - c.tier || a.name.localeCompare(c.name, 'ru'));
    const done = list.filter(t => ['researched', 'licensed'].includes(t.status)).length;
    sectionTitle(br.name, `${done}/${list.length}`);
    if(br.id==='defense'){
      const fleet=ui.state.production.items || [];
      for(const it of fleet.filter(i=>i.variants?.length)){
        const families=new Map();
        for(const v of it.variants){
          if(!families.has(v.photo))families.set(v.photo,[]);
          families.get(v.photo).push(v);
        }
        for(const [photo,models] of families){
          const line=el('div',{style:{display:'flex',alignItems:'center',gap:'6px',flexWrap:'wrap'}});
          line.append(el('img',{src:'photos/'+photo+'.jpg',style:{width:'60px',height:'38px',objectFit:'cover',borderRadius:'6px'}}));
          if(ui.state.player==='RU'&&['t80','t90'].includes(photo))line.append(el('small',{},photo==='t80'?'Т-64 →':'Т-72 →'));
          for(const v of models){
            const badge=el('button',{style:{color:v.unlocked?'#96e6ca':'#efbc7e'}},v.name+(v.unlocked?'':' ◇'));
            badge.onclick=()=>{if(v.unlocked)window.factory();else{selectedTechId=v.requires;technologyPanel()}};
            line.append(badge);
          }
          b.append(line);
        }
      }
    }
    const lane = el('div', {class:'researchLane'});
    b.append(lane);
    for (const t of list) {
      const active = t.id === selectedTechId;
      const btn = el('button', {
        dataset: { techId: t.id, status: t.status },
        style: {
          display: 'block', width: '100%', textAlign: 'left', margin: '3px 0',
          boxShadow: active ? 'inset 0 0 0 1px #8fd4c8' : '',
        },
      });
      btn.append(el('div', {}, `${t.name}${active ? ' ●' : ''}`));
      btn.append(el('small', {},
        `${STATUS_LABEL[t.status] || t.status} · ур. ${t.tier} · ${money(t.cost, 1)} · ${fmt(t.days, 0)} дн.`));
      btn.onclick = () => {
        selectedTechId = t.id;
        partnerPicks = new Set();
        technologyPanel();
      };
      btn.style.gridColumn = String(t.tier);
      btn.style.gridRow = t.id.endsWith('_alt') ? '2' : '1';
      const req = (t.requires || []).map(id=>techs.find(z=>z.id===id)?.name).join(' + ');
      if(req) btn.append(el('small', {style:{color:'#81c7bc'}}, '↳ '+req));
      lane.append(btn);
    }
  }

  /* License market ------------------------------------------------------- */
  sectionTitle('Лицензии', `Покупка готовых технологий · интерес к вашим лицензиям: ${d.license_sellers_interest}`);
  const market = d.license_market || [];
  if (!market.length) {
    note('Лицензии пока недоступны: другие страны ещё не открыли технологии, которых нет у вас.');
  } else {
    note('Лицензия стоит 60% стоимости исследования и не требует времени и специалистов.');
    for (const m of market.slice(0, 16)) {
      const card = el('div', {
        style: { margin: '5px 0', padding: '7px 9px', borderRadius: '10px', background: '#ffffff08', border: '1px solid #ffffff10' },
      });
      b.append(card);
      card.append(el('div', { style: { fontWeight: '600', fontSize: '12.5px' } }, `${m.name} · ${m.branch_name}`));
      card.append(el('small', {}, `Цена: ${money(m.price, 2)} · продавцы: ${m.sellers.slice(0, 3).map(s => s.name || s.cc).join(', ')}${m.sellers.length > 3 ? ' …' : ''}`));
      const row = el('div', { style: { display: 'flex', gap: '5px', alignItems: 'center', flexWrap: 'wrap', marginTop: '5px' } });
      card.append(row);
      const sel = el('select', { id: 'licSeller-' + m.id, style: { flex: '1 1 130px' } });
      for (const s of m.sellers) {
        const o = el('option', { value: s.cc }, `${s.name || s.cc} (${s.cc})`);
        if (openLicense[m.id] === s.cc) o.selected = true;
        sel.append(o);
      }
      sel.onchange = () => { openLicense[m.id] = sel.value; };
      row.append(sel);
      action(row, 'Купить лицензию', async () => {
        const res = await post('/api/technology/license', { tech_id: m.id, seller: sel.value });
        await afterAction(res);
      }, 'blue');
    }
    if (market.length > 16) note(`Показаны первые 16 из ${market.length} доступных лицензий.`);
  }
  note('Исследования расходуют средства в день и требуют специалистов, инфраструктуры (университеты, научные центры) и предыдущих открытий. Открытые технологии усиливают производство, экономику и инфраструктуру.');
}
