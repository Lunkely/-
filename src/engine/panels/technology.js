import {sciencePhoto,scienceIcon} from './science.js';
import {photoCredit} from '../equipment.js';
import { researchTree, resetGroup, currentGroup } from './researchTree.js';
import {icon} from '../icons.js';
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
let selectedBranch = 'energy';
let militaryResearch = false;
let funding = 1.0;
let partnerPicks = new Set();
let partnerCache = {};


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
  selectedBranch = 'energy';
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
    `Исследований: ${d.researched_count} · проектов: ${activeProjects.length}/${d.max_active_projects || 6}`,militaryResearch?()=>window.panel(4):null);

  const fleet = militaryResearch ? (ui.state.production?.items||[]).filter(i=>i.variants?.length) : [];
  const category = fleet.find(i=>i.recipe===currentGroup()) || fleet[0];
  if(category) resetGroup(category.recipe);
  const variants = category?.variants || [];
  if(category && !selectedTechId) {
    const first = variants.find(m=>d.technologies.some(t=>t.id===m.requires && t.status==='active')) ||
      variants.find(m=>d.technologies.some(t=>t.id===m.requires && t.status==='available')) || variants[0];
    selectedTechId=first.requires||first.name;
  }
  const model = variants.find(m=>(m.requires||m.name)===selectedTechId);
  {
    const choices = d.technologies.filter(t=>t.branch===selectedBranch);
    if (!militaryResearch && !choices.some(t=>t.id===selectedTechId)) {
      selectedTechId = (choices.find(t=>t.status==='active') ||
        choices.find(t=>t.status==='available' && !t.lacks_specialists && !t.lacks_infra) ||
        choices.find(t=>t.status==='available') || choices[0])?.id;
    }
    const stats = el('div',{class:'scienceStats'},
      el('span',{},'Специалисты ',el('b',{},fmt(d.specialists,1)+' тыс.')),
      el('span',{},'Инфраструктура ',el('b',{},fmt(d.science_infra,1))),
      el('details',{},el('summary',{},'Бонусы страны'),el('div',{},bonusSummary(d.bonuses))));
    b.children[1].prepend(stats);
  }

  /* Active research ------------------------------------------------------ */
  if (activeProjects.length) {
    sectionTitle('Активные исследования', `${activeProjects.length} из ${d.max_active_projects || 6}`);
    for (const project of activeProjects) {
      const box = el('div', {
        style: { background: '#ffffff08', border: '1px solid #ffffff12', borderRadius: '10px', padding: '7px 9px', marginBottom: '6px' },
      });
      b.append(box);
      box.append(el('div', { class: 'stat' }, el('span', {}, project.name || project.tech), el('b', {}, `${fmt(project.days_left, 0)} дн.`)));
      const pct = Math.round(Math.max(0, Math.min(1, Number(project.progress) || 0)) * 100);
      box.append(progress(pct));
      box.append(el('small', {}, `Прогресс ${pct}% · ×${fmt(project.funding, 2)} · ${money(project.daily_cost, 3)}/день · вложено ${money(project.spent, 2)}`));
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
  const layout = el('div',{class:'rdLayout scienceLab'},researchTree(militaryResearch ? {...d, branches: d.branches.filter(b=>b.id==='defense')} : {...d, branches: d.branches.filter(b=>b.id!=='defense')},fleet,selectedBranch,selectedTechId,STATUS_LABEL,changeBranch,(id,branch)=>{
    if(branch)selectedBranch=branch;
    selectedTechId=id;
    partnerPicks=new Set();
    technologyPanel();
  }));
  b.append(layout);
  /* Selected tech detail ------------------------------------------------ */
  const selected = selectedTechId ? (d.technologies || []).find(t => t.id === selectedTechId) : null;
  if (selected || model) {
    const detail = el('div', {
      style: { background: '#ffffff08', border: '1px solid #ffffff12', borderRadius: '12px', padding: '9px 11px', marginBottom: '6px' },
    });
    b.append(detail);
    if(militaryResearch){
      const kind=category?.recipe || 'defense';
      detail.append(el('div',{class:'scienceHero'},
        model?.photo ? el('img',{src:window.equipmentPhotoUrl(model.photo),alt:model.name}) : el('div',{class:'armySymbol'},icon(kind)),
        el('span',{},icon(kind),model?.role||selected?.branch_name||category.name)));
      if(model?.photo) detail.append(el('small',{},...photoCredit(model)));
      detail.append(el('h3',{},model?.name||selected.name));
      if(model?.description && model.description!==selected?.desc) detail.append(el('small',{},model.description));
      if(model?.unlocked && !category.missing_requires?.length) {
        action(detail,'К производству',()=>import('./industry.js').then(m=>m.orderSetup(category,undefined,model.name)),'blue');
      }
      if(!selected){
        const side=el('div',{class:'rdDetails'},detail);
        layout.append(side);
        for(const id of category.missing_requires||[]) {
          const dep=d.technologies.find(t=>t.id===id);
          if(dep) action(side,'↗ '+dep.name,()=>{selectedTechId=id;technologyPanel()});
        }
        return;
      }
    }
    if(!militaryResearch) {
      detail.append(el('div',{class:'scienceHero'},
        el('img',{src:sciencePhoto(selected),alt:selected.track||selected.branch_name}),
        el('span',{},scienceIcon(selected),selected.track||selected.branch_name)));
      detail.append(el('h3',{},selected.name));
    }
    detail.append(el('div', { style: { fontSize: '11.5px', color: '#a9c2cf', marginTop: '2px' } },
      `${selected.branch_name} · ${STATUS_LABEL[selected.status] || selected.status}`));
    if (selected.desc) detail.append(el('div', { style: { fontSize: '11.5px', color: '#c0d5df', marginTop: '4px' } }, selected.desc));

    const moneyRow = el('div', { class: 'stat' });
    moneyRow.append(el('span', {}, 'Стоимость / срок'),
      el('b', {}, `${money(selected.cost, 2)} · ${fmt(selected.days, 0)} дн. · ${money(selected.daily_cost, 3)}/день`));
    detail.append(moneyRow);

    const specOk = !selected.lacks_specialists;
    const infraOk = !selected.lacks_infra;
    const reqRow = el('div', { class: 'stat' });
    reqRow.append(el('span', {}, 'Требования'),
      el('b', {}, `${specOk ? '✓' : '✗'} ${fmt(d.specialists, 1)}/${selected.specialists_req} спец. · ${infraOk ? '✓' : '✗'} ${fmt(d.science_infra, 1)}/${selected.infra_req} инфра`));
    detail.append(reqRow);

    if (militaryResearch && (selected.requires || []).length) {
      const reqBits = selected.requires.map(id => {
        const rt = (d.technologies || []).find(x => x.id === id);
        const have = rt && ['researched', 'licensed', 'active'].includes(rt.status);
        return `${have ? '✓' : '✗'} ${rt?.name || id}`;
      });
      detail.append(el('div', { style: { fontSize: '11px', color: selected.missing_requires?.length ? '#ffb3a8' : '#a9d9c8', marginTop: '4px' } },
        'Предыдущие открытия: ' + reqBits.join(' · ')));
    }
    detail.append(el('div', { style: { fontSize: '11px', color: '#b7d2dd', marginTop: '4px' } },
      model?'Открывает производство · '+model.name:'Эффект: ' + formatEffects(selected.effects)));

    if (selected.status === 'available' && activeProjects.length < (d.max_active_projects || 6)) {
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
        const picker = el('div', {
          id:'sciencePartners', class:'sciencePartners', popover:'auto'
        });
        const names = partners.filter(p=>partnerPicks.has(p.cc)).map(p=>p.name||p.cc);
        setup.append(el('button',{popovertarget:'sciencePartners',class:'partnerToggle'},
          names.length ? 'Партнёры · '+names.join(', ') : 'Выбрать партнёров  +'), picker);
        picker.append(el('div', { style: { fontSize: '11px', color: '#9ebac7' } },
          'До двух партнёров ускорят проект и разделят расходы.'));
        const pWrap = el('div', { style: { display: 'flex', gap: '4px', flexWrap: 'wrap' } });
        picker.append(pWrap);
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
      } else {
        setup.append(el('div', { style: { fontSize: '11px', color: '#8fb4c4' } },
          'Партнёры для этого проекта не требуются или недоступны.'));
      }

      const startRow = el('div', { class: 'row', style: { marginTop: '2px' } });
      startRow.classList.add('researchStart');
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
    } else if (selected.status === 'available' && activeProjects.length >= (d.max_active_projects || 6)) {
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
    for(const id of new Set([...(selected.requires||[]), ...(model?.unlocked ? category.missing_requires||[] : [])])) {
      const dep = d.technologies.find(t=>t.id===id);
      if(dep) side.append(el('button',{onclick:()=>{
        const parent=fleet.find(i=>i.variants.some(m=>m.requires===id));
        if(parent) resetGroup(parent.recipe);
        if(!militaryResearch && !id.startsWith('fleet_')) {resetGroup(); selectedBranch=dep.branch;}
        selectedTechId=id;
        partnerPicks=new Set();
        technologyPanel();
      }},'↗ '+dep.name));
    }
  }

}
