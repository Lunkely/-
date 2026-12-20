import {icon} from '../icons.js';
/* Shared DOM building blocks for MERIDIAN panels. */
import { M, box, el, esc, fmt, toast, errorText, get, post } from '../api.js';
import { ui, adoptState, countryName, currency } from '../store.js';

export const PANEL_TITLES = [
  'Дипломатия', 'Страны', 'Новости', 'Строительство', 'Армия', 'Экономика',
  'Настройки', 'Действия', 'Время', 'Ресурсы и рынок', '', 'Сводка',
  'Наука и технологии',
];

let windowPosition = null;

function enableWindowDragging(panel, heading) {
  heading.classList.add('windowHandle');
  heading.addEventListener('pointerdown', event => {
    if (event.button !== 0 || event.target.closest('button')) return;
    const rect = panel.getBoundingClientRect();
    const startX = event.clientX;
    const startY = event.clientY;
    heading.setPointerCapture(event.pointerId);
    const move = current => {
      const left = Math.max(0, Math.min(window.innerWidth - Math.min(rect.width, 120), rect.left + current.clientX - startX));
      const top = Math.max(0, Math.min(window.innerHeight - 48, rect.top + current.clientY - startY));
      windowPosition = { left, top };
      panel.style.setProperty('left', left + 'px', 'important');
      panel.style.setProperty('top', top + 'px', 'important');
    };
    const stop = () => {
      heading.removeEventListener('pointermove', move);
      heading.removeEventListener('lostpointercapture', stop);
    };
    heading.addEventListener('pointermove', move);
    heading.addEventListener('lostpointercapture', stop);
  });
  if (windowPosition) {
    panel.style.setProperty('left', Math.min(windowPosition.left, window.innerWidth - 120) + 'px', 'important');
    panel.style.setProperty('top', Math.min(windowPosition.top, window.innerHeight - 48) + 'px', 'important');
  }
}

const resizable = new WeakSet();
function enableWindowResizing(panel) {
  if (resizable.has(panel)) return;
  resizable.add(panel);
  let drag;
  function edge(e) {
    const r = panel.getBoundingClientRect();
    const y = e.clientY < r.top+7 ? 'n' : e.clientY > r.bottom-7 ? 's' : '';
    const x = e.clientX < r.left+7 ? 'w' : e.clientX > r.right-7 ? 'e' : '';
    return y+x;
  }
  panel.addEventListener('pointerdown', e => {
    const dir = edge(e);
    if (!dir || e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const rect=panel.getBoundingClientRect();
    drag={dir,rect,x:e.clientX,y:e.clientY,id:e.pointerId};
    panel.setPointerCapture(e.pointerId);
  }, true);
  panel.addEventListener('pointermove', e => {
    const dir=drag?.dir || edge(e);
    panel.style.cursor=dir ? dir+'-resize' : '';
    if (!drag || e.pointerId!==drag.id) return;
    const r=drag.rect, dx=e.clientX-drag.x, dy=e.clientY-drag.y;
    const w=Math.min(320,r.width), h=Math.min(180,r.height);
    const left=dir.includes('w') ? Math.max(0,Math.min(r.right-w,r.left+dx)) : r.left;
    const top=dir.includes('n') ? Math.max(0,Math.min(r.bottom-h,r.top+dy)) : r.top;
    const right=dir.includes('e') ? Math.min(innerWidth,Math.max(left+w,r.right+dx)) : r.right;
    const bottom=dir.includes('s') ? Math.min(innerHeight,Math.max(top+h,r.bottom+dy)) : r.bottom;
    const scale=r.width/panel.offsetWidth || 1;
    windowPosition={left,top};
    panel.style.boxSizing='border-box';
    for(const [key,value] of Object.entries({left,top,width:right-left,height:bottom-top,
        'max-width':innerWidth-left,'max-height':innerHeight-top})){
      panel.style.setProperty(key, value/scale+'px','important');
    }
  },true);
  panel.addEventListener('lostpointercapture', e => {
    if(e.pointerId===drag?.id){drag=null;panel.style.cursor='';}
  });
}

export function panelHead(title, subtitle = '', onBack=null) {
  const b = box();
  if (!b) return null;
  if (b.dataset.sizeKey !== title) {
    for(const key of ['width','height','max-width','max-height','box-sizing']) b.style.removeProperty(key);
    b.dataset.sizeKey=title;
  }
  b.scrollTop = 0;
  b.innerHTML = '';
  const h = el('h2', {}, el('button', {
    id: 'close', style: { float: 'right', padding: '0 7px' },
    onclick: () => window.panel(-1),
  }, '×'), title);
  const back=el('button',{title:'Назад','aria-label':'Назад',onclick:onBack || (()=>window.MeridianBack?.())},icon('back'));
  h.prepend(back);
  b.append(h);
  enableWindowDragging(b, h);
  enableWindowResizing(b);
  if (subtitle) b.append(el('small', {}, subtitle));
  return b;
}

export function line(text, small = false) {
  const b = box();
  const p = el(small ? 'small' : 'div', {}, text);
  b.append(p);
  return p;
}

export function html(markup) {
  const d = el('div', { html: markup });
  box().append(d);
  return d;
}

export function stat(label, value, cls = '') {
  const d = el('div', { class: 'stat ' + cls });
  d.append(el('span', {}, label), el('b', {}, value));
  box().append(d);
  return d;
}

export function action(parent, title, cb, cls = '') {
  const b = el('button', { class: cls, onclick: async (ev) => {
    if (b.dataset.busy === '1') return;
    b.dataset.busy = '1';
    try { await cb(ev, b); }
    catch (e) { toast(errorText(e)); }
    finally { b.dataset.busy = '0'; }
  } }, title);
  (parent || box()).append(b);
  return b;
}

export function chip(parent, title, cb, active = false) {
  return action(parent, title, cb, active ? 'blue' : '');
}

export function input(parent, attrs = {}) {
  const n = el('input', attrs);
  (parent || box()).append(n);
  return n;
}

export function textarea(parent, attrs = {}) {
  const n = el('textarea', attrs);
  (parent || box()).append(n);
  return n;
}

export function select(parent, label, options, value, onChange) {
  if (label) box().append(el('label', {}, label));
  const s = el('select', {});
  for (const opt of options) {
    const [v, t] = Array.isArray(opt) ? opt : [opt, opt];
    const o = el('option', { value: v }, t);
    if (String(v) === String(value)) o.selected = true;
    s.append(o);
  }
  s.onchange = () => onChange?.(s.value);
  (parent || box()).append(s);
  return s;
}

export function rowButton(title, subtitle, cb, cls = '') {
  const b = el('button', { class: cls, style: { display: 'block', width: '100%', textAlign: 'left' } });
  b.append(el('div', {}, title));
  if (subtitle) b.append(el('small', { style: { color: '#a9bfca' } }, subtitle));
  b.onclick = async () => {
    if (b.dataset.busy === '1') return;
    b.dataset.busy = '1';
    try { await cb(); } catch (e) { toast(errorText(e)); } finally { b.dataset.busy = '0'; }
  };
  box().append(b);
  return b;
}

export function note(text) {
  return line(text, true);
}

export function money(v, digits = 1, country=ui.state?.player_country) {
  const fx=Number(country?.fx)||1;
  const n=Number(v||0);
  const amount=x=>fmt(x, Math.abs(x)>0 && Math.abs(x)<10**(-digits)?Math.min(7,Math.ceil(-Math.log10(Math.abs(x)))+1):digits);
  const usd='$'+amount(n/fx);
  return (country?.currency==='USD' ? usd : usd+' · '+amount(n)+' '+(country?.currency||currency()))+' млрд';

}

export function afterState(st, options = {}) {
  if (st) adoptState(st);
  try { window.refresh?.(); } catch { /* ignore */ }
  if (options.reopen !== false) {
    try { window.panel?.(ui.panel); } catch { /* ignore */ }
  }
}

export function rerenderPanel() {
  try { window.panel?.(ui.panel); } catch { /* ignore */ }
}

export function countriesMap() {
  return ui.state?.countries || {};
}

export function countryOptions() {
  return Object.entries(countriesMap())
    .sort((a, b) => (a[1].name || a[0]).localeCompare(b[1].name || b[0], 'ru'))
    .map(([cc, c]) => [cc, `${c.name || cc}${c.continent ? ' · ' + c.continent : ''}`]);
}

export function partyBars(parties, government) {
  const wrap = el('div');
  for (const p of parties || []) {
    const d = el('div', { style: { margin: '5px 0' } });
    const party = el('span', {}, (p.name === government ? '● ' : '') + (p.name || ''));
    d.append(el('div', { class: 'stat' }, party, el('b', {}, fmt(p.support, 1) + '%')));
    const bar = el('div', { style: { height: '5px', borderRadius: '3px', background: '#ffffff14', overflow: 'hidden' } });
    bar.append(el('div', { style: { width: Math.max(0, Math.min(100, Number(p.support) || 0)) + '%', height: '100%', background: p.color || '#5d93a8' } }));
    d.append(bar);
    wrap.append(d);
  }
  box().append(wrap);
  return wrap;
}

export function progress(value) {
  return el('progress', { max: 100, value: Math.max(0, Math.min(100, Number(value) || 0)) });
}

export function ensureState() {
  if (!ui.state) {
    panelHead('Нет активной игры');
    note('Создайте новую игру или загрузите сохранение через главное меню.');
    action(box(), 'Главное меню', () => window.MEngine?.openMenu('main'), 'blue');
    return false;
  }
  return true;
}

export { sectionTitle } from '../api.js';

/* Live AI queue indicator + cancel button. Polls the cheap /api/ai/queue endpoint
 * only while a local operation is busy; the server exposes queue/busy/waiting. */
export function aiQueueMonitor(parent, opts = {}) {
  const wrap = el('div', {
    class: 'ai-queue', id: opts.id || undefined,
    style: { display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', fontSize: '11px', color: '#8fb4c4', margin: '6px 0' },
  });
  const text = el('span', { class: 'ai-queue-text' }, opts.idleText || '');
  const btn = el('button', { class: 'ai-cancel-btn', style: { display: 'none', fontSize: '11px', padding: '2px 8px' } }, opts.cancelLabel || 'Отменить генерацию');
  wrap.append(text, btn);
  (parent || box()).append(wrap);
  let timer = 0;
  let busy = false;
  let rid = null;
  let info = null;
  const render = () => {
    const qbusy = !!(info?.busy || info?.waiting);
    const active = info?.active;
    if (!busy && !qbusy) {
      text.textContent = opts.idleText || '';
      btn.style.display = 'none';
      return;
    }
    const parts = [];
    if (active) {
      parts.push(`Генерация: ${active.label || 'ИИ'} · приоритет ${active.priority ?? '—'} · ${Math.round(Number(active.elapsed || 0))} с`);
    } else if (busy) {
      parts.push('Запрос ИИ выполняется…');
    } else {
      parts.push('Очередь ИИ активна');
    }
    if (info?.waiting) parts.push(`в очереди: ${info.waiting}`);
    text.textContent = parts.join(' · ');
    btn.style.display = (rid || busy || qbusy) ? '' : 'none';
    btn.dataset.requestId = rid || '';
  };
  const stop = () => { if (timer) { clearInterval(timer); timer = 0; } };
  const refresh = async () => {
    if (!wrap.isConnected) { stop(); return null; }
    try { info = await get('/api/ai/queue'); } catch { /* ignore */ }
    render();
    return info;
  };
  const start = () => {
    if (!timer) timer = setInterval(refresh, 650);
    refresh();
  };
  const setBusy = (value, requestId = null) => {
    busy = !!value;
    rid = value ? (requestId || rid) : null;
    render();
    if (busy) start();
    else { refresh(); stop(); }
  };
  btn.onclick = async () => {
    btn.disabled = true;
    try {
      if (opts.onCancel) await opts.onCancel(rid);
      else await post('/api/ai/cancel', rid ? { request_id: rid } : {});
      toast('Отмена запрошена');
      await refresh();
    } catch (e) { toast(errorText(e)); }
    finally { btn.disabled = false; }
  };
  return { el: wrap, text, button: btn, refresh, setBusy, stop, render };
}
