/* MERIDIAN 1.0 — shared API and DOM helpers for the authoritative client. */
export const M = window.M;

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const box = () => document.querySelector('section');

export function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(n.style, v);
    else if (k === 'dataset' && v && typeof v === 'object') Object.assign(n.dataset, v);
    else if (k === 'html') n.innerHTML = v;
    else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat(3)) {
    if (k === undefined || k === null || k === false) continue;
    n.append(k.nodeType ? k : document.createTextNode(String(k)));
  }
  return n;
}

export function clear(node) {
  while (node && node.firstChild) node.removeChild(node.firstChild);
}

export function fmt(n, digits = 0) {
  if (n === null || n === undefined || n === '' || Number.isNaN(Number(n))) return '—';
  return Number(n).toLocaleString('ru', { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

export function fmt1(n) { return fmt(n, 1); }

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
}

export function money(v, symbol = '€', digits = 1) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  const n = Number(v);
  return (n < 0 ? '−' : '') + symbol + ' ' + fmt(Math.abs(n), digits);
}

export function pct(v, digits = 1) {
  if (v === null || v === undefined) return '—';
  return fmt(v, digits) + '%';
}

export class ApiError extends Error {
  constructor(message, status = 0, data = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

export async function api(path, opts = {}) {
  const { method = 'GET', body, signal } = opts;
  const init = { method, signal, headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new ApiError('Нет связи с локальным сервером MERIDIAN', 0);
  }
  let data = null;
  const text = await res.text().catch(() => '');
  if (text) {
    try { data = JSON.parse(text); } catch { data = { raw: text }; }
  }
  if (!res.ok || (data && data.ok === false && data.error)) {
    throw new ApiError((data && data.error) || `Ошибка сервера (${res.status})`, res.status, data);
  }
  if(data?.queued)toast("В очереди · исполнение на следующем ходу");
  return data;
}

export const get = (path, opts = {}) => api(path, opts);
export const post = (path, body = {}, opts = {}) => api(path, { method: 'POST', body, ...opts });
export const del = (path, opts = {}) => api(path, { method: 'DELETE', ...opts });

/* Read an NDJSON stream. The backend emits one JSON object per line. */
export async function postStream(path, body, onEvent, signal) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
    signal,
  });
  if (!res.ok) {
    let data = null;
    try { data = await res.json(); } catch { /* ignore */ }
    throw new ApiError((data && data.error) || `Ошибка ${res.status}`, res.status, data);
  }
  if (!res.body) throw new ApiError('Потоковый ответ недоступен');
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  let finished = false;
  const emit = (line) => {
    const s = line.trim();
    if (!s) return;
    let ev;
    try { ev = JSON.parse(s); } catch { return; }
    if (ev && ev.type === 'done') finished = true;
    onEvent(ev);
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, idx);
      buf = buf.slice(idx + 1);
      emit(line);
    }
  }
  buf += decoder.decode();
  emit(buf);
  return { finished };
}

export function toast(text, ms) {
  try {
    if (window.M && typeof window.M.toast === 'function') {
      window.M.toast(String(text));
      return;
    }
  } catch { /* ignore */ }
  console.log('[meridian]', text);
  if (!ms) return;
  const n = document.getElementById('message');
  if (n) {
    n.textContent = String(text);
    n.hidden = false;
    setTimeout(() => { n.hidden = true; }, ms);
  }
}

export function uid(prefix = 'ui') {
  return prefix + '-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 9);
}

export function debounce(fn, wait = 250) {
  let t = 0;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), wait);
  };
}

/* Small progress bar node used by panels. */
export function progressBar(value, cls = '') {
  const p = el('progress', { max: 100, value: Math.max(0, Math.min(100, Number(value) || 0)), class: cls });
  return p;
}

/* Compact section header inside the panel. */
export function sectionTitle(text, extra = '') {
  const h = el('div', { style: { margin: '14px 0 6px', fontSize: '11px', letterSpacing: '1.2px', textTransform: 'uppercase', color: '#8fb4c4' } }, text);
  if (extra) h.append(el('span', { style: { float: 'right', letterSpacing: 0, textTransform: 'none', color: '#a9bfca' } }, extra));
  const b = box();
  if (b) b.append(h);
  return h;
}

export function errorText(e) {
  if (!e) return 'Неизвестная ошибка';
  if (e.name === 'AbortError') return 'Отменено';
  return e.message || String(e);
}
