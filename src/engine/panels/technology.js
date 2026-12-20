import { researchTree, resetGroup } from './researchTree.js';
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
let militaryResearch = false;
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

export function showFleet(kind) {
  militaryResearch = true;
  selectedTechId=null;
  selectedBranch='defense';
  const firstCategory = (ui.state?.production?.items || []).find(item => item.military && item.variants?.length);
  resetGroup(kind || firstCategory?.recipe || '');
  return technologyPanel();
}

export function civilianResearch() {
  militaryResearch = false;
  selectedBranch = 'all';
  selectedTechId = null;
  resetGroup();
  return technologyPanel();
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
  const activeProjects = d.active_projects || (d.active ? [d.active] : []);
  const b = panelHead(militaryResearch ? 'Военные исследования' : 'Наука и технологии',
    `Исследований: ${d.researched_count} · проектов: ${activeProjects.length}/${d.max_active_projects || 3} · лицензий: ${d.licenses_count}`);

  stat('Научные специалисты', `${fmt(d.specialists, 1)} тыс. чел.`);
  stat('Научная инфраструктура', fmt(d.science_infra, 1));
  stat('Действующие бонусы', bonusSummary(d.bonuses));

  /* Active research ------------------------------------------------------ */
  if (activeProjects.length) {
    sectionTitle('Активные исследования', `${activeProjects.length} из ${d.max_active_projects || 3}`);
    for (const project of activeProjects) {
      const box = el('div', {
        style: { background: '#ffffff08', border: '1px solid #ffffff12', borderRadius: '10px', padding: '7px 9px', marginBottom: '6px' },
      });
      b.append(box);
      box.append(el('div', { class: 'stat' }, el('span', {}, project.name || project.tech), el('b', {}, `${fmt(project.days_left, 0)} дн.`)));
      const pct = Math.round(Math.max(0, Math.min(1, Number(project.progress) || 0)) * 100);
      box.append(progress(pct));
      box.append(el('small', {}, `Прогресс ${pct}% · ×${fmt(project.funding, 2)} · ${fmt(project.daily_cost, 3)} ${d.currency_symbol || ''}/день · вложено ${money(project.spent, 2)}`));
      if ((project.partners || []).length) {
        box.append(el('div', { style: { fontSize: '11px', color: '#a9c2cf', marginTop: '3px' } },
          'Партнёры: ' + project.partners.map(countryLabel).join(' · ')));
      }
      const row = el('div', { class: 'row', style: { marginTop: '5px' } });
      box.append(row);
      action(row, 'Отменить проект', async () => {
        const res = await post('/api/technology/cancel', { tech_id: project.tech });
        await afterAction(res);
      });
    }
  }

  function changeBranch(id) {
    selectedBranch=id;
    selectedTechId=null;
    partnerPicks=new Set();
    technologyPanel();
  }
  const layout = el('div',{class:'rdLayout'},researchTree(militaryResearch ? {...d, branches: d.branches.filter(b=>b.id==='defense')} : {...d, branches: d.branches.filter(b=>b.id!=='defense')},militaryResearch ? (ui.state.production?.items||[]) : [],selectedBranch,selectedTechId,STATUS_LABEL,changeBranch,(id,branch)=>{
    if(branch)selectedBranch=branch;
    selectedTechId=id;
    partnerPicks=new Set();
    technologyPanel();
  }));
  b.append(layout);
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

    if (selected.status === 'available' && activeProjects.length < (d.max_active_projects || 3)) {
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
      if (!layout.isConnected) return;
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
    } else if (selected.status === 'available' && activeProjects.length >= (d.max_active_projects || 3)) {
      note('Достигнут лимит активных исследовательских проектов. Завершите или отмените один из них.');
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
        const res = await post('/api/technology/cancel', {tech_id:selected.id});
        await afterAction(res);
      });
    }
    const side = el('div',{class:'rdDetails'});
    while(layout.nextSibling) side.append(layout.nextSibling);
    layout.append(side);
    for(const id of selected.requires||[]) {
      const dep = d.technologies.find(t=>t.id===id);
      if(dep) side.append(el('button',{onclick:()=>{
        if(!id.startsWith('fleet_')) {resetGroup(); selectedBranch=dep.branch;}
        selectedTechId=id;
        partnerPicks=new Set();
        technologyPanel();
      }},'↗ '+dep.name));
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
