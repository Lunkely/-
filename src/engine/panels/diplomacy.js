/* Diplomacy chats, agreements, advisor and free-form actions. */
import { M, box, el, esc, fmt, toast, errorText, get, post, postStream, del, uid } from '../api.js';
import { ui, adoptState, refreshState, countryName, player, dateAt, aiAvailable, ensureAi } from '../store.js';
import { panelHead, line, stat, action, chip, note, select, rowButton, afterState, ensureState, money, aiQueueMonitor } from './base.js';

/* ------------------------------------------------------------------------- */
/* Chats                                                                      */
/* ------------------------------------------------------------------------- */
import { flag } from '../flags.js';
let chatSearch = '';
let chatMonitor = null;
let advisorMonitor = null;

function otherParticipants(chat) {
  return (chat?.participants || []).filter(cc => cc !== player());
}

async function fetchChat(id) {
  const res = await get('/api/chats/' + encodeURIComponent(id));
  ui.activeChat = res.chat;
  return res.chat;
}

export async function openChatWith(cc) {
  const res = await post('/api/chats/create', { participants: [cc] });
  adoptState(res.state);
  ui.activeChatId = res.chat.id;
  ui.chatPickerOpen = false;
  ui.chatTab = 'chats';
  ui.activeChat = res.chat.messages ? res.chat : await fetchChat(res.chat.id);
  ui.panel = 0;
  window.panel?.(0);
}

export async function chatPanel() {
  if (!ensureState()) return;
  ui.chatTab = ui.chatTab || 'chats';
  const b = panelHead('Дипломатия');
  const tabs = el('div', { class: 'row', style: { display: 'flex', gap: '6px', marginBottom: '8px' } });
  b.append(tabs);
  chip(tabs, 'Чаты', () => { ui.chatPickerOpen = false; ui.chatTab = 'chats'; ui.activeChatId = null; ui.activeChat = null; window.panel(0); }, ui.chatTab === 'chats');
  chip(tabs, 'Соглашения', () => { ui.chatTab = 'agreements'; window.panel(0); }, ui.chatTab === 'agreements');

  if (ui.chatTab === 'agreements') return agreementsView();

  if (ui.activeChatId) {
    if (!ui.activeChat || ui.activeChat.id !== ui.activeChatId) {
      try { await fetchChat(ui.activeChatId); }
      catch (e) { ui.activeChatId = null; ui.activeChat = null; toast(errorText(e)); return chatPanel(); }
    }
    return chatView();
  }
  return chatListView();
}

function chatListView() {
  const b = box();
  if (ui.chatPickerOpen) return chatPicker(b);
  const tools = el('div', {class:'diplomacyTools'});
  const search = el('input', {type:'search', placeholder:'Найти страну…', value:chatSearch});
  tools.append(search);
  action(tools, 'Групповой чат', () => {
    ui.chatPickerOpen = true;
    ui.chatPicks = new Set();
    window.panel(0);
  });
  const countries = el('div', {class:'diplomacyCountries'});
  b.append(tools, countries);
  const entries = Object.entries(ui.state.countries).filter(([code]) => code !== player())
    .sort(([,a],[,b]) => a.name.localeCompare(b.name,'ru'));
  function filterCountries() {
    chatSearch = search.value;
    const query = chatSearch.trim().toLowerCase();
    countries.replaceChildren();
    for (const [code,country] of entries) {
      if (!country.name.toLowerCase().includes(query) && code.toLowerCase() !== query) continue;
      const button = action(countries, country.name, () => openChatWith(code));
      button.dataset.country = code;
      button.prepend(flag(code,country.flag) || code);
    }
    if (!countries.childElementCount) countries.append(el('small', {}, 'Страна не найдена'));
  }
  search.oninput = filterCountries;
  filterCountries();
  const chats = ui.state.chats || [];
  if (chats.length) sectionTitle('Переписка', String(chats.length));
  for (const c of chats) {
    const last = c.last_message;
    const preview = last ? `${last.date_label || ''} · ${(last.text || '').slice(0, 90)}` : 'Нет сообщений';
    rowButton(c.title || ('Чат · ' + (c.participants || []).map(countryName).join(', ')),
      `${(c.participants || []).map(countryName).join(' · ')}${preview ? ' — ' + preview : ''}`,
      async () => {
        ui.activeChatId = c.id;
        ui.chatPickerOpen = false;
        await fetchChat(c.id);
        window.panel(0);
      });
  }

}

function chatPicker(parent) {
  parent.append(el('div', { style: { height: '10px' } }));
  parent.append(el('div', { style: { margin: '6px 0', color: '#ade3da' } }, 'Новый чат: выберите страны'));
  const search = el('input', { placeholder: 'Поиск страны…', value: chatSearch });
  parent.append(search);
  const list = el('div', { class: 'countryList groupPicker' });
  parent.append(list);
  const make = () => ui.chatPicks.size ? `Создать чат (${ui.chatPicks.size})` : 'Создать чат';
  let createBtn = null;
  const render = () => {
    chatSearch = search.value;
    list.replaceChildren();
    if (createBtn) { createBtn.textContent = make(); createBtn.classList.toggle('blue', ui.chatPicks.size > 0); }
    const q = chatSearch.trim().toLowerCase();
    const entries = Object.entries(ui.state.countries || {})
      .filter(([cc, c]) => cc !== player() && (!q || (c.name || '').toLowerCase().includes(q) || cc.toLowerCase() === q))
      .sort((a, b) => (a[1].name || '').localeCompare(b[1].name || '', 'ru'));
    const areas = ['Европа','Северная Америка','Южная Америка','Азия','Африка','Океания','Антарктида','Другое'];
    for(const area of areas){
      const members=entries.filter(([,c])=>(areas.includes(c.continent)?c.continent:'Другое')===area);
      if(!members.length)continue;
      const block=el('details',{open:Boolean(q)},el('summary',{},area+' · '+members.length));
      list.append(block);
      for(const [cc,c] of members){
        const button=el('button',{'aria-pressed':String(ui.chatPicks.has(cc))},flag(cc,c.flag),c.name);
        button.onclick=()=>{
          if(ui.chatPicks.has(cc))ui.chatPicks.delete(cc);else ui.chatPicks.add(cc);
          button.setAttribute('aria-pressed',String(ui.chatPicks.has(cc)));
          createBtn.textContent=make();
          createBtn.classList.toggle('blue',ui.chatPicks.size>0);
        };
        block.append(button);
      }
    }
  };
  search.oninput = render;
  render();
  const row = el('div', { style: { display: 'flex', gap: '6px', marginTop: '8px' } });
  parent.append(row);
  createBtn = action(row, make(), async () => {
    if (!ui.chatPicks.size) return toast('Выберите хотя бы одну страну');
    const res = await post('/api/chats/create', { participants: [...ui.chatPicks] });
    adoptState(res.state);
    ui.chatPickerOpen = false;
    ui.chatPicks = new Set();
    ui.activeChatId = res.chat.id;
    ui.activeChat = await fetchChat(res.chat.id);
    window.panel(0);
  }, 'blue');
  action(row, 'Отмена', () => { ui.chatPickerOpen = false; window.panel(0); });
}

function chatView() {
  const chat = ui.activeChat;
  if (!chat) { ui.activeChatId = null; return window.panel(0); }
  const b = box();
  const parts = (chat.participants || []).map(countryName);
  const head = el('div', { style: { display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap', marginBottom: '6px' } });
  b.append(head);
  action(head, '‹ Чаты', () => { ui.activeChatId = null; ui.activeChat = null; window.panel(0); });
  action(head, 'Соглашения', () => { ui.chatTab = 'agreements'; window.panel(0); });
  b.append(el('div', { style: { color: '#ade3da', margin: '6px 0' } }, parts.join(' · ')));

  const thread = el('div', {
    id: 'chatThread',
    style: { overflow: 'auto', minHeight: '120px', height: 'clamp(140px, 32vh, 360px)', display: 'flex', flexDirection: 'column', gap: '7px', paddingRight: '5px' },
  });
  b.append(thread);
  for (const m of chat.messages || []) thread.append(messageBubble(chat, m));
  thread.scrollTop = thread.scrollHeight;

  const compose = el('div', { id: 'compose' });
  b.append(compose);
  const ta = el('textarea', { id: 'chatMsg', placeholder: 'Дипломатическое послание…' });
  const sendBtn = el('button', { class: 'blue', title: 'Отправить' }, '↑');
  compose.append(ta, sendBtn);
  const hint = el('small', {}, 'Enter — отправить · Shift + Enter — новая строка. Ответ генерирует локальная модель; движок проверяет все последствия.');
  b.append(hint);

  const others = otherParticipants(chat);
  const replyRow = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', marginTop: '4px' } });
  b.append(replyRow);
  action(replyRow, 'Ответить', async () => {
    if (!others.length) return toast('В чате нет других участников');
    await requestReply(chat.id, others[0]);
  });
  if (others.length > 1) action(replyRow, 'Ответы всех участников', async () => {
    for (const cc of others) await requestReply(chat.id, cc);
  });
  action(replyRow, 'Обновить', async () => { await refreshState(); await fetchChat(chat.id); window.panel(0); });
  chatMonitor = aiQueueMonitor(b, { id: 'chatQueue', cancelLabel: 'Отменить ответ' });

  const send = async () => {
    if (ui.chatBusy) return;
    const text = ta.value.trim();
    if (!text) return;
    sendBtn.disabled = true;
    try {
      const res = await post('/api/chats/' + encodeURIComponent(chat.id) + '/message', { text });
      adoptState(res.state);
      await fetchChat(chat.id);
      ta.value = '';
      ui.chatBusy = true;
      window.panel(0);
      if (others.length) await requestReply(chat.id, others[0], true);
      else ui.chatBusy = false;
    } catch (e) {
      ui.chatBusy = false;
      sendBtn.disabled = false;
      toast(errorText(e));
    }
  };
  sendBtn.onclick = send;
  ta.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
  if (ui.chatBusy) { sendBtn.disabled = true; hint.textContent = 'Идёт обмен сообщениями…'; }
}

function messageBubble(chat, m) {
  const mine = m.role === 'player' || m.sender === player();
  const d = el('div', { class: 'msg' + (mine ? ' mine' : '') });
  d.append(el('small', {}, `${countryName(m.sender)} · ${m.date_label || dateAt(m.day)}`));
  d.append(el('div', { style: { whiteSpace: 'pre-wrap' } }, m.text || ''));
  if (m.proposal) d.append(proposalCard(chat, m));
  return d;
}

function proposalCard(chat, m) {
  const p = m.proposal;
  const card = el('div', {
    style: {
      marginTop: '7px', padding: '9px', borderRadius: '10px', background: '#ffffff0e',
      border: '1px solid #ffffff18',
    },
  });
  const status = { proposed: 'На рассмотрении', accepted: 'Принято', declined: 'Отклонено', superseded: 'Заменено' }[p.status] || p.status;
  card.append(el('div', { style: { fontWeight: 600 } }, 'Предложение: ' + (p.title || p.type || '')));
  card.append(el('small', {}, `${p.description || ''} · ${p.duration_days ? p.duration_days + ' дн.' : 'бессрочно'} · ${status}`));
  if ((p.terms || []).length) card.append(el('div', { style: { fontSize: '12px', color: '#a9bfca' } }, 'Условия: ' + p.terms.join('; ')));
  if (p.status === 'proposed') {
    if (p.proposed_by === player()) {
      card.append(el('small', { style: { color: '#f0c674' } }, 'Ожидает ответа партнёра.'));
    } else {
      const row = el('div', { style: { display: 'flex', gap: '6px', marginTop: '6px' } });
      card.append(row);
      action(row, 'Принять', async () => {
        const res = await post(`/api/chats/${encodeURIComponent(chat.id)}/proposal/${encodeURIComponent(m.id)}`, { accept: true });
        adoptState(res.state);
        await fetchChat(chat.id);
        toast('Подписание в очереди ·  ' + (res.agreement?.title || ''));
        window.panel(0);
      }, 'blue');
      action(row, 'Отклонить', async () => {
        const res = await post(`/api/chats/${encodeURIComponent(chat.id)}/proposal/${encodeURIComponent(m.id)}`, { accept: false });
        adoptState(res.state);
        await fetchChat(chat.id);
        window.panel(0);
      });
    }
  }
  return card;
}

async function requestReply(chatId, cc, force = false) {
  if (ui.chatBusy && !force) return;
  ui.chatBusy = true;
  const thread = document.getElementById('chatThread');
  if (!thread) { ui.chatBusy = false; return; }
  const bubble = el('div', { class: 'msg' });
  const meta = el('small', {}, `${countryName(cc)} · печатает…`);
  const live = el('div', { style: { whiteSpace: 'pre-wrap' } }, '');
  bubble.append(meta, live);
  thread.append(bubble);
  thread.scrollTop = thread.scrollHeight;
  let text = '';
  let error = '';
  let cancelled = false;
  const reqId = uid('chat-reply');
  const ctrl = new AbortController();
  ui.chatRequestId = reqId;
  ui.chatAbort = ctrl;
  chatMonitor?.setBusy(true, reqId);
  try {
    await ensureAi();
    const stream = ui.aiSettings?.settings?.stream !== false;
    await postStream(`/api/chats/${encodeURIComponent(chatId)}/reply`,
      { responder: cc, stream, request_id: reqId }, (ev) => {
        if (ev.type === 'token') {
          text += ev.content || '';
          live.textContent = text + ' ▌';
          thread.scrollTop = thread.scrollHeight;
        } else if (ev.type === 'progress' && !text) {
          meta.textContent = `${countryName(cc)} · думает…`;
        } else if (ev.type === 'done') {
          if (ev.message?.text) text = ev.message.text;
          live.textContent = text;
        } else if (ev.type === 'cancelled') {
          cancelled = true;
        } else if (ev.type === 'error') {
          error = ev.error || 'Ошибка генерации';
        }
      }, ctrl.signal);
    if (cancelled) {
      bubble.remove();
      ui.chatBusy = false;
      toast('Генерация отменена');
      await refreshState().catch(() => {});
      try { await fetchChat(chatId); } catch { /* ignore */ }
      window.panel(0);
      return;
    }
    if (error) throw new Error(error);
    const st = await get('/api/game/state');
    adoptState(st);
    await fetchChat(chatId);
    ui.chatBusy = false;
    window.panel(0);
  } catch (e) {
    bubble.remove();
    ui.chatBusy = false;
    if (e && e.name === 'AbortError') {
      toast('Генерация отменена');
      try { await fetchChat(chatId); } catch { /* ignore */ }
      window.panel(0);
    } else {
      toast('Ответ не получен: ' + errorText(e));
    }
  } finally {
    ui.chatBusy = false;
    if (ui.chatRequestId === reqId) { ui.chatRequestId = null; ui.chatAbort = null; }
    chatMonitor?.setBusy(false);
  }
}

function agreementsView() {
  const b = box();
  const list = ui.state.agreements || [];
  const active = list.filter(a => a.status === 'active');
  const inactive = list.filter(a => a.status !== 'active');
  b.append(el('div', { style: { color: '#ade3da', marginBottom: '6px' } }, `Действующие соглашения · ${active.length}`));
  if (!active.length) note('Действующих соглашений нет. Их предлагают партнёры в переговорах; принятие создаёт реальный объект движка.');
  for (const a of active) agreementRow(a, true);
  if (inactive.length) {
    b.append(el('div', { style: { color: '#8fb4c4', margin: '10px 0 4px' } }, 'Архив'));
    for (const a of inactive.slice(0, 40)) agreementRow(a, false);
  }
  action(b, '‹ Чаты', () => { ui.chatTab = 'chats'; window.panel(0); });
}

function agreementRow(a, canTerminate) {
  const d = el('div', { style: { padding: '8px 0', borderBottom: '1px solid #ffffff12' } });
  d.append(el('div', { style: { fontWeight: 600 } }, `${a.title || a.type_label || 'Соглашение'} · ${a.status === 'active' ? 'действует' : a.status}`));
  d.append(el('small', {}, `${(a.parties || []).map(countryName).join(' · ')}${a.end_day ? ' · до ' + dateAt(a.end_day) : ''}`));
  if (a.description) d.append(el('div', { style: { fontSize: '12px', color: '#a9bfca' } }, a.description));
  box().append(d);
  if (canTerminate) {
    action(box(), 'Расторгнуть · ' + (a.title || a.type_label), async () => {
      if (!confirm('Расторгнуть соглашение? Это ухудшит отношения.')) return;
      const res = await post(`/api/agreements/${encodeURIComponent(a.id)}/terminate`, {});
      adoptState(res.state);
      toast('Расторжение в очереди');
      window.panel(0);
    });
  }
}

/* ------------------------------------------------------------------------- */
/* Advisor                                                                    */
/* ------------------------------------------------------------------------- */
export async function advisorPanel() {
  if (!ensureState()) return;
  const b = panelHead('Советник', 'Личный канал. Переписка хранится только в вашем государстве и не влияет на дипломатию.');
  let adv = ui.state.advisor;
  if (!adv) {
    try { adv = (await get('/api/advisor')).advisor; } catch (e) { toast(errorText(e)); adv = { messages: [] }; }
  }
  const thread = el('div', {
    id: 'advThread',
    style: { overflow: 'auto', minHeight: '100px', height: 'clamp(120px, 30vh, 320px)', display: 'flex', flexDirection: 'column', gap: '7px' },
  });
  b.append(thread);
  for (const [index,m] of (adv.messages || []).entries()) {
    const d = el('div', { class: 'msg' + (m.role === 'user' ? ' mine' : '') });
    d.append(el('small', {}, (m.role === 'user' ? 'Вы' : 'Советник') + ' · ' + dateAt(m.day)));
    d.append(el('div', { style: { whiteSpace: 'pre-wrap' } }, m.text || ''));
    if (m.meta?.fallback) d.append(el('small', { style: { color: '#f0c674' } }, (m.meta.model||'Ollama')+' · '+(m.meta.ai_error||'Пустой ответ модели')));
    if (m.meta?.cancelled) d.append(el('small', { style: { color: '#f0c674' } }, 'Отменено пользователем.'));
    d.oncontextmenu=e=>{
      e.preventDefault();
      if(ui.advisorBusy)return;
      thread.querySelector('.messageTools')?.remove();
      const tools=el('div',{class:'messageTools'});
      const own=m.role==='user'?index:index-1;
      const source=adv.messages[own];
      if(source?.role!=='user')return;
      const change=async(mode)=>{
        if(ui.advisorBusy)return;
        const question=mode==='edit'?prompt('Изменить вопрос',source.text):source.text;
        if(!question?.trim())return;
        const data={index:own,original:source.text,question:question.trim(),mode};
        if(mode==='delete'){
          await post('/api/advisor/message',data);
          adoptState(await get('/api/game/state'));
          return advisorPanel();
        }
        ta.value=data.question;
        await ask(data);
      };
      if(m.role==='user'){
        action(tools,'Изменить',()=>change('edit'));
        action(tools,'Удалить',()=>change('delete'));
      }
      action(tools,'Повторить ответ',()=>change('retry'));
      action(tools,'Закрыть',()=>tools.remove());
      d.append(tools);
      tools.scrollIntoView({block:'nearest'});
    };
    thread.append(d);
  }
  thread.scrollTop = thread.scrollHeight;
  const compose = el('div', { id: 'compose' });
  b.append(compose);
  const ta = el('textarea', { id: 'advMsg', placeholder: 'Спросите советника…' });
  const btn = el('button', { class: 'blue', title: 'Отправить' }, '↑');
  compose.append(ta, btn);
  b.append(el('small', { id: 'advTyping', style: { color: '#8fd4c8' } }, ''));
  advisorMonitor = aiQueueMonitor(b, { id: 'advisorQueue', cancelLabel: 'Отменить ответ' });
  const row = el('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } });
  b.append(row);
  action(row, 'Перенести в действия', () => {
    const last = [...(adv.messages || [])].reverse().find(m => m.role === 'assistant');
    if (!last) return toast('Сначала задайте вопрос советнику');
    ui.actionText = last.text || '';
    ui.panel = 7;
    window.panel(7);
  });
  b.append(compose);
  const ask = async (edit={}) => {
    if (ui.advisorBusy) return;
    const q = ta.value.trim();
    if (!q) return;
    ui.advisorBusy = true;
    btn.disabled = true;
    const live = el('div', { class: 'msg' });
    const lm = el('small', {}, 'Советник · печатает…');
    const lt = el('div', { style: { whiteSpace: 'pre-wrap' } }, '');
    live.append(lm, lt);
    thread.append(live);
    thread.scrollTop = thread.scrollHeight;
    ta.value = '';
    let text = '';
    let err = '';
    let cancelled = false;
    const reqId = uid('advisor');
    const ctrl = new AbortController();
    ui.advisorRequestId = reqId;
    ui.advisorAbort = ctrl;
    advisorMonitor?.setBusy(true, reqId);
    try {
      const stream = ui.aiSettings?.settings?.stream !== false;
      await postStream('/api/advisor/ask', { ...edit, question: q, stream, request_id: reqId }, (ev) => {
        if (ev.type === 'token') { text += ev.content || ''; lt.textContent = text + ' ▌'; thread.scrollTop = thread.scrollHeight; }
        else if (ev.type === 'done') { if (ev.text) text = ev.text; lt.textContent = text; }
        else if (ev.type === 'cancelled') cancelled = true;
        else if (ev.type === 'error') err = ev.error || 'Ошибка';
      }, ctrl.signal);
      if (cancelled) {
        live.remove();
        const st = await get('/api/game/state');
        adoptState(st);
        ui.advisorBusy = false;
        toast('Генерация отменена');
        advisorPanel();
        return;
      }
      if (err) throw new Error(err);
      const st = await get('/api/game/state');
      adoptState(st);
      ui.advisorBusy = false;
      if(thread.isConnected)advisorPanel();
    } catch (e) {
      live.remove();
      if (e && e.name === 'AbortError') {
        toast('Генерация отменена');
        try { const st = await get('/api/game/state'); adoptState(st); advisorPanel(); } catch { /* ignore */ }
      } else {
        toast('Советник недоступен: ' + errorText(e));
      }
    } finally {
      ui.advisorBusy = false;
      if (ui.advisorRequestId === reqId) { ui.advisorRequestId = null; ui.advisorAbort = null; }
      btn.disabled = false;
      advisorMonitor?.setBusy(false);
      try { window.refresh?.(); } catch { /* ignore */ }
    }
  };
  btn.onclick = ()=>ask();
  ta.onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(); } };
}

/* ------------------------------------------------------------------------- */
/* Free actions                                                               */
/* ------------------------------------------------------------------------- */
const PRIORITY_LABELS = { high: 'высокий', normal: 'обычный', low: 'низкий' };
const BUDGET_OPTIONS = [
  ['tax', 'Налоги'], ['social', 'Социальная сфера'], ['health', 'Здравоохранение'],
  ['edu', 'Образование'], ['def', 'Оборона'], ['infra', 'Инфраструктура'], ['science', 'Наука'],
];
let actionsMonitor = null;

function formatDetailsBits(d) {
  const bits = [];
  if (d.cost != null) bits.push('стоимость ' + money(d.cost, 2));
  if (d.days != null) bits.push(d.days + ' дн.');
  if (d.steel_need != null) bits.push('сталь ' + fmt(d.steel_need, 1));
  if (d.steel_shortfall != null && Number(d.steel_shortfall) > 0) bits.push('докупить стали ' + fmt(d.steel_shortfall, 1));
  if (d.quantity != null) bits.push('количество ' + d.quantity);
  if (d.count != null) bits.push('объектов ' + d.count);
  if (d.region_name) bits.push(d.region_name);
  if (d.field_label && d.new != null) bits.push(`${d.field_label}: ${fmt(d.current, 2)}% → ${fmt(d.new, 2)}%`);
  if (d.refund != null) bits.push('возврат ' + money(d.refund, 2));
  return bits;
}

export async function actionsPanel() {
  if (!ensureState()) return;
  const sid = ui.state.save_id || null;
  if (ui.actionStateSaveId !== sid) {
    ui.actionStateSaveId = sid;
    ui.pendingActions = null;
    ui.actionRes = null;
    ui.actionExplain = null;
    ui.actionNotice = '';
    ui.editingDraftId = null;
    ui.actionResults = null;
  }
  if (!ui.actionCapabilities) {
    try { ui.actionCapabilities = await get('/api/actions/capabilities'); } catch { ui.actionCapabilities = null; }
  }
  if (!ensureState()) return;
  const b = panelHead('Ваше решение');
  const st = ui.state;
  const targets = el('div', {class:'planBox'});
  const picked = el('div',{class:'planTools'});
  function picker(label, values, callback) {
    const field = el('select', {'aria-label':label},el('option',{value:''},label));
    for(const [id,v] of Object.entries(values).sort((a,b)=>a[1].name.localeCompare(b[1].name,'ru'))) {
      if(id!==st.player) field.append(el('option',{value:id},v.name));
    }
    field.onchange=()=>{callback(field.value); editText(ta.value); renderPicked()};
    targets.append(field);
    return field;
  }
  const partner=picker('Страна для переговоров',st.countries,id=>ui.planPartner=id);
  partner.value=ui.planPartner||'';
  const region=picker('Добавить регион',st.regions,id=>{
    if(id && !ui.planRegions.includes(id))ui.planRegions.push(id);
    region.value='';
  });
  function renderPicked(){
    picked.replaceChildren();
    for(const [i,id] of (ui.planRegions||[]).entries())action(picked,(i+1)+' · '+st.regions[id].name+' ×',()=>{
      ui.planRegions.splice(i,1); editText(ta.value); renderPicked();
    });
  }
  renderPicked();
  targets.append(picked);
  b.append(targets);
  const ta = el('textarea', {
    id: 'actionText', placeholder: 'Что вы хотите сделать?',
    style: { minHeight: '96px' },
  });
  ta.value = ui.actionText || '';
  function editText(text) {
    ta.value = text;
    ui.actionText = text;
    ui.pendingActions = null;
    ui.actionRes = null;
    ui.actionExplain = null;
    ui.actionResults = null;
    result.replaceChildren();
    explainEl.replaceChildren();
    setNotice('');
  }
  ta.oninput = () => editText(ta.value);
  b.append(ta);
  const confirmed=st.plans||[];
  if(confirmed.length){
    const sum=confirmed.reduce((n,x)=>n+Number(x.details.cost||0),0);
    const list=el('div',{class:'planBox',id:'planQueue'},
      el('strong',{},'Очередь · '+confirmed.length+'  /  '+money(sum,3)));
    const factories=confirmed.reduce((n,x)=>n+Number(x.details.factories||0),0);
    const steel=confirmed.reduce((n,x)=>n+Number(x.details.steel||x.details.steel_need||0),0);
    if(factories||steel)list.append(el('small',{},'Заводы · '+factories+'   Сталь · '+fmt(steel,1)));
    if(sum>st.player_country.cash) list.append(el('b',{style:{color:'#ffc57e'}},'Денег на все решения не хватит. Проверьте порядок.'));
    for(const [i,item] of confirmed.entries()){
      const row=el('article',{},el('div',{},(i+1)+'. '+item.title));
      const tools=el('div',{class:'planTools'});
      const change=async(mode)=>{
        const res=await post('/api/plans/'+item.id,{mode,revision:st.revision});
        adoptState(res.state);window.panel(7);
      };
      if(item.status==='counter'){
        row.append(el('b',{},'Партнёр предлагает '+item.offer+' % · до '+dateAt(item.deadline)));
        action(tools,'Принять',()=>change('accept'),'blue');
      }
      if(i)action(tools,'В начало',()=>change('first'));
      if(i)action(tools,'Выше',()=>change('up'));
      if(i+1<confirmed.length)action(tools,'Ниже',()=>change('down'));
      if(item.due>st.day+1)row.append(el('small',{},'Не раньше '+dateAt(item.due)));
      if(item.text)action(tools,'Изменить',()=>{
        ui.replacePlan=item.id;editText(item.text);ta.focus();
        setNotice('После подтверждения решение заменит приказ № '+(i+1));
      });
      action(tools,item.status==='counter'?'Отклонить':'Снять',()=>change('remove'));
      row.append(tools);list.append(row);
    }
    action(list,'Следующий ход  →',()=>{ui.lastReport=null;window.panel(8)},'blue');
    ta.before(list);
  }

  const opts = el('label', { style: { display: 'flex', gap: '6px', alignItems: 'center', fontSize: '12px', margin: '6px 0' } });
  const useAi = el('input', { id: 'actionUseAi', type: 'checkbox' });
  useAi.checked = ui.actionUseAi !== undefined ? !!ui.actionUseAi : aiAvailable();
  useAi.onchange = () => { ui.actionUseAi = useAi.checked; };
  opts.append(useAi, document.createTextNode(' Использовать локальную модель (иначе — разбор по правилам)'));
  b.append(opts);

  const row = el('div', { id: 'actionTools', style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } });
  b.append(row);
  actionsMonitor = aiQueueMonitor(b, {
    id: 'actionQueue',
    cancelLabel: 'Отменить генерацию',
    onCancel: async (rid) => {
      await post('/api/ai/cancel', rid ? { request_id: rid } : {});
      setNotice('Запрошена отмена генерации…');
    },
  });

  const noticeEl = el('div', { id: 'actionNotice', style: { color: '#f0c674', fontSize: '12px', margin: '6px 0' } }, ui.actionNotice || '');
  b.append(noticeEl);
  const result = el('div', { id: 'actResult', style: { marginTop: '10px' } });
  b.append(result);
  const explainEl = el('div', { id: 'actionExplain', style: { marginTop: '8px' } });
  b.append(explainEl);

  const draftsEl = el('div', { id: 'actionDrafts', style: { marginTop: '8px' } });
  b.append(draftsEl);

  function setNotice(text) {
    ui.actionNotice = text || '';
    noticeEl.textContent = ui.actionNotice;
  }
  const getActions = () => (Array.isArray(ui.pendingActions) ? ui.pendingActions : []);

  async function withAiBusy(rid, fn) {
    ui.actionBusy = true;
    ui.actionRequestId = rid;
    actionsMonitor?.setBusy(true, rid);
    try { return await fn(); }
    finally {
      ui.actionBusy = false;
      if (ui.actionRequestId === rid) ui.actionRequestId = null;
      actionsMonitor?.setBusy(false);
    }
  }

  function updateAction(idx, patch) {
    const list = getActions().map(a => ({ ...a }));
    if (!list[idx]) return;
    list[idx] = { ...list[idx], ...patch };
    ui.pendingActions = list;
    refreshPreview();
  }

  function removeAction(idx) {
    const list = getActions().filter((_, i) => i !== idx);
    ui.pendingActions = list.length ? list : null;
    if (!list.length) {
      ui.actionRes = null;
      ui.actionExplain = null;
      result.replaceChildren(el('small', {}, 'Все действия удалены.'));
      renderExplain();
      return;
    }
    refreshPreview();
  }

  function buildEditor(p) {
    const idx = p.index;
    const a = { ...(p.raw || {}), ...(getActions()[idx] || {}) };
    const ed = el('div', { class: 'action-editor', style: { display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center', marginTop: '6px' } });
    const mkSelect = (field, options, value) => {
      const sel = el('select', { dataset: { actionField: field }, title: field });
      for (const [v, t] of options) {
        const o = el('option', { value: v }, t);
        if (String(value ?? '') === String(v)) o.selected = true;
        sel.append(o);
      }
      sel.onchange = () => updateAction(idx, { [field]: sel.value });
      ed.append(sel);
      return sel;
    };
    const mkInput = (field, attrs) => {
      const inp = el('input', { dataset: { actionField: field }, ...attrs });
      inp.value = a[field] ?? attrs.value ?? '';
      inp.onchange = () => {
        let v = inp.value;
        if (attrs.type === 'number') {
          const n = Number(v);
          if (!Number.isFinite(n)) return;
          v = String(attrs.step ?? '').includes('.') ? n : Math.round(n);
        }
        updateAction(idx, { [field]: v });
      };
      ed.append(inp);
      return inp;
    };
    mkSelect('priority', [['high', 'приоритет: высокий'], ['normal', 'приоритет: обычный'], ['low', 'приоритет: низкий']], a.priority || 'normal');
    if (a.action === 'invite') {
      const choices = Object.entries(ui.state.countries || {}).filter(([cc]) => cc !== player())
        .map(([cc,c]) => [cc,c.name || cc]).sort((x,y) => x[1].localeCompare(y[1],'ru'));
      mkSelect('country', [['','Выберите страну'], ...choices], a.country || '');
      mkInput('topic', {type:'text',maxLength:500,style:{flex:'1'}});
    } else if (a.action === 'campaign' || a.action === 'civic') {
      mkInput('order', {type:'text',maxLength:180,style:{flex:'1'}});
    } else if (a.action === 'build') {
      const cat = ui.actionCapabilities?.buildings || [];
      const bopts = cat.length ? cat.map(x => [x.type, x.name]) : [[a.building_type || '', a.building_type || 'объект']];
      mkSelect('building_type', bopts, a.building_type || '');
      const regionOpts = [['', 'регион по умолчанию']];
      for (const r of Object.values(ui.state.regions || {})) regionOpts.push([r.id, r.name]);
      mkSelect('region', regionOpts, a.region || '');
      mkInput('count', { type: 'number', min: 1, max: 5, step: 1, title: 'Количество объектов' });
    } else if (a.action === 'budget') {
      mkSelect('field', BUDGET_OPTIONS, a.field || 'edu');
      mkSelect('mode', [['delta', 'изменить на'], ['set', 'установить']], a.mode || 'delta');
      mkInput('value', { type: 'number', min: -50, max: 50, step: 0.5, title: 'Значение, п.п.' });
    } else if (a.action === 'produce') {
      const recs = ui.actionCapabilities?.recipes || [];
      const ropts = recs.length ? recs.map(x => [x.recipe, x.name]) : [[a.recipe || '', a.recipe || 'рецепт']];
      mkSelect('recipe', ropts, a.recipe || '');
      mkInput('quantity', { type: 'number', min: 1, step: 1, title: 'Количество' });
    } else if (a.action === 'diplomacy') {
      const countries = Object.entries(ui.state.countries || {})
        .filter(([cc]) => cc !== player())
        .sort((x, y) => (x[1].name || x[0]).localeCompare(y[1].name || y[0], 'ru'))
        .map(([cc, c]) => [cc, c.name || cc]);
      mkSelect('country', countries, a.country || '');
      const msg = el('input', { dataset: { actionField: 'message' }, placeholder: 'Текст сообщения', value: a.message || '', style: { minWidth: '180px' } });
      msg.onchange = () => updateAction(idx, { message: msg.value });
      ed.append(msg);
    } else if (a.action === 'cancel_build') {
      const q = el('input', { dataset: { actionField: 'query' }, placeholder: 'Название стройки (необязательно)', value: a.query || '' });
      q.onchange = () => updateAction(idx, { query: q.value });
      ed.append(q);
    }
    const delBtn = el('button', { class: 'action-delete', dataset: { actionDelete: String(idx) } }, 'Удалить действие');
    delBtn.onclick = () => removeAction(idx);
    ed.append(delBtn);
    return ed;
  }

  function renderPreview(parent, res) {
    parent.replaceChildren();
    const meta = el('div', { style: { display: 'flex', gap: '8px', flexWrap: 'wrap', marginBottom: '6px' } });
    meta.append(el('span', { class: 'pill' }, 'Разбор: ' + (res.parser === 'ai' ? 'локальная модель' : 'правила')));
    if (res.notice) meta.append(el('span', { class: 'pill' }, res.notice));
    if (res.cancelled) meta.append(el('span', { class: 'pill' }, 'отменено'));
    parent.append(meta);
    if (res.clarification) {
      parent.append(el('div', { id: 'actionClarification', style: { color: '#f0c674', marginBottom: '4px' } }, 'Уточнение: ' + res.clarification));
      const optsList = res.clarification_options || [];
      if (optsList.length) {
        const orow = el('div', { class: 'action-clar-options', style: { display: 'flex', gap: '5px', flexWrap: 'wrap', marginBottom: '6px' } });
        for (const opt of optsList.slice(0, 6)) {
          action(orow, opt, async () => {
            editText(opt); ui.editingDraftId = null;
            await parseCurrent(opt);
          });
        }
        parent.append(orow);
      }
    }
    const preview = res.preview || [];
    if (!preview.length) return;
    const ordered = [...preview].sort((a, b2) => Number(a.order ?? 0) - Number(b2.order ?? 0));
    for (const p of ordered) {
      const card = el('div', {
        class: 'action-card', dataset: { actionIndex: String(p.index), status: p.status || '' },
        style: { padding: '8px', margin: '5px 0', borderRadius: '9px', background: p.status === 'ok' ? '#ffffff0d' : '#bf92221a', border: '1px solid #ffffff12' },
      });
      const head = el('div', { style: { display: 'flex', gap: '6px', alignItems: 'center', flexWrap: 'wrap' } });
      head.append(el('div', { style: { fontWeight: 600, flex: '1 1 auto' } }, `${p.status === 'ok' ? '✓' : '◇'} ${actionLabel(p)}`));
      head.append(el('span', { class: 'pill action-priority' }, 'приоритет: ' + (PRIORITY_LABELS[p.priority] || p.priority || 'обычный')));
      card.append(head);
      card.append(el('small', {style:{color:p.status === 'ok' ? '#aae2d6' : '#f4d49a'}}, p.message || ''));
      if (p.raw?.dilemma) card.append(el('div', {}, p.raw.dilemma));
      if (p.raw?.pilot) card.append(el('small', {}, 'Первый шаг · ' + p.raw.pilot));
      if (p.details && Object.keys(p.details).length) {
        const bits = formatDetailsBits(p.details);
        if (bits.length) card.append(el('small', { style: { color: '#8fb4c4', display: 'block' } }, bits.join(' · ')));
      }
      if (p.alternative) card.append(el('div', { class: 'action-alternative', style: { color: '#f0c674', fontSize: '12px', marginTop: '4px' } }, 'Вариант: ' + p.alternative));
      card.append(buildEditor(p));
      parent.append(card);
    }
    const ok = preview.filter(p => p.status === 'ok').length;
    const power = preview.reduce((sum,p) => sum + Number(p.details?.power || 0), 0);
    const totalCost = preview.filter(p => p.status === 'ok').reduce((sum, p) => sum + Number(p.details?.cost || 0), 0);
    const maxDays = preview.filter(p => p.status === 'ok').reduce((m, p) => Math.max(m, Number(p.details?.days || 0)), 0);
    parent.append(el('div', { id: 'actionSummary', style: { color: '#ade3da', fontSize: '12px', marginTop: '6px' } },
      `Готово ${ok} из ${preview.length}${power ? ' · политическая власть −'+power : ''}${totalCost ? ' · '+money(totalCost,2) : ''}${maxDays ? ' · до '+maxDays+' дн.' : ''}`));
    const row2 = el('div', { style: { display: 'flex', gap: '6px', marginTop: '8px', flexWrap: 'wrap' } });
    parent.append(row2);
    if (ok && ok===preview.length) action(row2, `В очередь (${ok})`, async () => {
      if (getActions() !== res.actions) return;
      const res2 = await post('/api/actions/execute', {
        actions: getActions().filter((_,i) => preview.some(p => p.index === i && p.status === 'ok')),
        day: ui.state.day, replace_id:ui.replacePlan, text:ta.value, revision:res.revision||st.revision,
        request_id: uid('action'),
      });
      adoptState(res2.state);
      ui.actionResults = res2.results || [];
      ui.pendingActions = null;
      ui.actionRes = null;
      ui.actionExplain = null;
      ui.editingDraftId = null;
      setNotice('');
      ui.replacePlan=null; ui.actionText=''; toast('Решение добавлено в очередь');
      window.panel(7);
    }, 'blue');
    action(row2, 'Отмена', () => {
      ui.pendingActions = null; ui.actionRes = null; ui.actionExplain = null;
      parent.replaceChildren();
      renderExplain();
    });
  }

  function renderExecutionResults(parent, results) {
    parent.replaceChildren(el('div', { style: { color: '#9fe3c3', marginBottom: '4px' } }, 'Результат выполнения:'));
    for (const r of results) {
      const d = el('div', { class: 'action-result', style: { fontSize: '12px', padding: '3px 0' } }, `${r.status === 'ok' ? '✓' : '◇'} ${r.message || r.action}`);
      if (r.alternative) d.append(el('small', { style: { display: 'block', color: '#f0c674' } }, 'Вариант: ' + r.alternative));
      parent.append(d);
    }
  }

  function renderExplain() {
    explainEl.replaceChildren();
    const ex = ui.actionExplain;
    if (!ex) return;
    explainEl.append(el('div', { class: 'action-explain-head', style: { margin: '8px 0 4px', color: '#8fb4c4', fontSize: '12px' } }, 'Последствия и оценка: ' + (ex.summary || '')));
    for (const item of ex.items || []) {
      const d = el('div', { class: 'action-explain-item', style: { padding: '6px 8px', margin: '4px 0', borderRadius: '8px', background: '#ffffff0a', border: '1px solid #ffffff12' } });
      d.append(el('div', { style: { fontWeight: 600 } }, `${item.status === 'ok' ? '✓' : '◇'} ${actionLabel({ action: item.action, raw: getActions()[item.index] || {} })} · ${money(item.cost || 0, 2)} · ${item.days || 0} дн.`));
      d.append(el('small', {}, item.consequence || item.message || ''));
      if (item.alternative) d.append(el('div', { style: { color: '#f0c674', fontSize: '12px' } }, 'Вариант: ' + item.alternative));
      explainEl.append(d);
    }
  }

  async function refreshPreview(meta = {}) {
    const actions = getActions();
    if (!actions.length) {
      ui.actionRes = null;
      if (!meta.keepEmpty) result.replaceChildren(el('small', {}, meta.emptyText || 'Опишите цель.'));
      renderExplain();
      return;
    }
    try {
      const pv = await post('/api/actions/preview', { actions });
      if (actions !== ui.pendingActions) return;
      const prev = ui.actionRes || {};
      ui.actionRes = {
        ...prev,
        actions,
        preview: pv.preview || [],
        parser: meta.parser || prev.parser || 'rules',
        notice: meta.notice !== undefined ? meta.notice : (prev.notice ?? null),
        clarification: meta.clarification !== undefined ? meta.clarification : (prev.clarification ?? null),
        clarification_options: meta.clarification_options !== undefined ? meta.clarification_options : (prev.clarification_options || []),
      };
      renderPreview(result, ui.actionRes);
      if (ui.actionExplain) {
        try { ui.actionExplain = await post('/api/actions/explain', { actions }); } catch { ui.actionExplain = null; }
      }
      renderExplain();
    } catch (e) { toast(errorText(e)); }
  }

  async function parseCurrent(textOverride) {
    const text = (textOverride ?? ta.value).trim();
    if (!text) { toast('Опишите приказ'); return; }
    ui.actionUseAi = useAi.checked;
    ta.value = text;
    ui.actionText = text;
    ui.actionResults = null;
    const rid = uid('parse');
    const ctrl = new AbortController();
    ui.actionAbort = ctrl;
    result.replaceChildren(el('small', {}, 'Разбираем приказ… Локальная модель может думать до минуты; при её недоступности используется разбор по правилам.'));
    explainEl.replaceChildren();
    ui.actionExplain = null;
    setNotice('');
    try {
      const res = await withAiBusy(rid, () => post('/api/actions/parse', {
        text, partner:ui.planPartner, region_ids:ui.planRegions||[], use_ai: useAi.checked, request_id: rid,
      }, { signal: ctrl.signal }));
      if (ta.value.trim() !== text || !ta.isConnected) return;
      ui.pendingActions = res.actions || [];
      ui.actionRes = { ...res, actions: ui.pendingActions };
      setNotice('');
      renderPreview(result, ui.actionRes);
    } catch (e) {
      const msg = e && e.name === 'AbortError' ? 'Разбор отменён.' : 'Ошибка разбора: ' + errorText(e);
      setNotice(msg);
      result.replaceChildren(el('small', {}, msg));
    } finally {
      if (ui.actionAbort === ctrl) ui.actionAbort = null;
    }
  }

  async function refineCurrent() {
    const text = ta.value.trim();
    if (!text) { toast('Опишите приказ'); return; }
    ui.actionUseAi = useAi.checked;
    const rid = uid('refine');
    const ctrl = new AbortController();
    ui.actionAbort = ctrl;
    setNotice('Улучшаем формулировку…');
    try {
      const res = await withAiBusy(rid, () => post('/api/actions/refine', {
        text, use_ai: useAi.checked, request_id: rid,
      }, { signal: ctrl.signal }));
      if (ta.value.trim() !== text || !ta.isConnected) return;
      if (res.text) { ta.value = res.text; ui.actionText = res.text; }
      ui.actionResults = null;
      ui.actionExplain = null;
      if (res.actions?.length) {
        ui.pendingActions = res.actions;
        ui.actionRes = { parser: res.parser || 'rules', notice: res.notice || null, preview: [], clarification: null, clarification_options: [], actions: res.actions };
        setNotice(res.notice || (res.changed ? 'Формулировка улучшена.' : 'Формулировка уже ясна.'));
        await refreshPreview({ parser: res.parser || 'rules', notice: res.notice ?? null, clarification: null, clarification_options: [] });
      } else {
        ui.pendingActions = null;
        ui.actionRes = null;
        setNotice(res.notice || (res.changed ? 'Формулировка улучшена.' : 'Формулировка уже ясна.'));
        result.replaceChildren(el('small', {}, res.notice || 'Нажмите «Разобрать и проверить», чтобы рассмотреть идею.'));
      }
    } catch (e) {
      const msg = e && e.name === 'AbortError' ? 'Улучшение отменено.' : 'Ошибка улучшения: ' + errorText(e);
      setNotice(msg);
    } finally {
      if (ui.actionAbort === ctrl) ui.actionAbort = null;
    }
  }

  async function explainCurrent() {
    const actions = getActions();
    if (!actions.length) { toast('Сначала разберите приказ'); return; }
    try {
      ui.actionExplain = await post('/api/actions/explain', { actions });
      renderExplain();
    } catch (e) { toast(errorText(e)); }
  }

  async function splitCurrent() {
    const text = ta.value.trim();
    const actions = getActions();
    if (!actions.length && !text) { toast('Опишите приказ'); return; }
    try {
      const res = await post('/api/actions/split', actions.length ? { actions } : { text });
      if (ta.value.trim() !== text || !ta.isConnected) return;
      ui.pendingActions = res.actions || [];
      if (res.text) { ta.value = res.text; ui.actionText = res.text; }
      ui.actionResults = null;
      ui.actionExplain = null;
      const notice = res.split ? 'Сложный приказ разделён на элементарные действия.' : 'Действие уже элементарное.';
      ui.actionRes = {
        parser: ui.actionRes?.parser || 'rules', notice,
        preview: res.preview || [], clarification: null, clarification_options: [], actions: ui.pendingActions,
      };
      setNotice(notice);
      renderPreview(result, ui.actionRes);
      renderExplain();
    } catch (e) { toast(errorText(e)); }
  }

  async function saveCurrentDraft() {
    const text = ta.value.trim();
    const actions = getActions();
    if (!text && !actions.length) { toast('Черновик пуст: введите приказ'); return; }
    const payload = { text, actions };
    if (ui.editingDraftId) payload.id = ui.editingDraftId;
    try {
      const res = await post('/api/action-drafts', payload);
      adoptState(res.state);
      ui.editingDraftId = res.draft?.id || null;
      setNotice('Черновик сохранён: ' + (res.draft?.title || ''));
      renderDrafts();
      toast('Черновик сохранён');
    } catch (e) { toast(errorText(e)); }
  }

  async function loadDraft(d) {
    const text = d.text || '';
    ta.value = text;
    ui.actionText = text;
    ui.pendingActions = (d.actions || []).map(a => ({ ...a, priority: a.priority || 'normal' }));
    ui.editingDraftId = d.id;
    ui.actionResults = null;
    ui.actionExplain = null;
    if (ui.pendingActions.length) {
      ui.actionRes = { parser: 'rules', notice: null, preview: [], clarification: null, clarification_options: [], actions: ui.pendingActions };
      await refreshPreview({ parser: 'rules', notice: null, clarification: null, clarification_options: [] });
    } else {
      ui.actionRes = null;
      result.replaceChildren(el('small', {}, 'В черновике только текст приказа — нажмите «Разобрать и проверить».'));
    }
    setNotice('Черновик загружен: ' + (d.title || d.id));
    renderDrafts();
  }

  function renderDrafts() {
    draftsEl.replaceChildren();
    const drafts = ui.state?.action_drafts || [];
    draftsEl.append(el('div', { style: { color: '#8fb4c4', fontSize: '11px', textTransform: 'uppercase', letterSpacing: '1px', marginBottom: '4px' } }, `Черновики (${drafts.length})`));
    if (!drafts.length) { draftsEl.append(el('small', {}, 'Сохранённых черновиков нет.')); return; }
    for (const d of [...drafts].reverse()) {
      const rowEl = el('div', { class: 'action-draft', dataset: { draftId: d.id }, style: { padding: '6px 8px', margin: '4px 0', borderRadius: '8px', background: '#ffffff0a', border: '1px solid #ffffff12' } });
      rowEl.append(el('div', { style: { fontWeight: 600 } }, (d.id === ui.editingDraftId ? '● ' : '') + (d.title || 'Черновик')));
      rowEl.append(el('small', {}, `день ${d.day ?? 0} · действий: ${(d.actions || []).length}${d.text ? ' · ' + d.text.slice(0, 90) : ''}`));
      const brow = el('div', { style: { display: 'flex', gap: '6px', marginTop: '4px', flexWrap: 'wrap' } });
      rowEl.append(brow);
      action(brow, 'Загрузить', () => loadDraft(d));
      action(brow, 'Удалить', async () => {
        const res = await del('/api/action-drafts/' + encodeURIComponent(d.id));
        adoptState(res.state);
        if (ui.editingDraftId === d.id) ui.editingDraftId = null;
        toast('Черновик удалён');
        renderDrafts();
      });
      draftsEl.append(rowEl);
    }
  }

  action(row, 'Разобрать и проверить', () => parseCurrent(), 'blue');
  action(row, 'Улучшить формулировку', () => refineCurrent());
  action(row, 'Объяснить последствия', () => explainCurrent());
  action(row, 'Разделить', () => splitCurrent());
  action(row, 'Сохранить черновик', () => saveCurrentDraft());
  action(row, 'Очистить', () => {
    ui.actionText = ''; ui.pendingActions = null; ui.actionRes = null; ui.actionExplain = null;
    ui.actionResults = null; ui.actionNotice = ''; ui.editingDraftId = null;
    window.panel(7);
  });
  action(row, 'Проекты строительства', () => { ui.panel = 3; window.panel(3); });
  action(row, 'Журнал', () => window.MEngine?.journal());
  const queue = ui.state.player_country?.initiatives || [];
  if (queue.length) {
    const list = el('div', {id:'initiativeQueue', style:{marginTop:'12px',padding:'10px',background:'#132734',borderRadius:'8px'}});
    list.append(el('strong',{},'На рассмотрении'));
    for (const q of queue) {
      const item = el('div',{style:{padding:'7px 0',borderTop:'1px solid #ffffff19',overflowWrap:'anywhere'}});
      item.append(el('small',{style:{color:'#8adac7'}},dateAt(q.due)+' · '+(q.action === 'invite' ? countryName(q.country) : q.category)),
                  el('div',{},q.topic));
      list.append(item);
    }
    b.append(list);
  }
  renderDrafts();
  if (ui.actionResults?.length) {
    renderExecutionResults(result, ui.actionResults);
  } else if (getActions().length) {
    if (ui.actionRes?.preview?.length) renderPreview(result, ui.actionRes);
    else await refreshPreview();
  } else if (ui.actionRes) {
    renderPreview(result, ui.actionRes);
  } else if (ui.editingDraftId) {
    result.replaceChildren(el('small', {}, 'Черновик загружен. Нажмите «Разобрать и проверить», чтобы обновить предпросмотр.'));
  }
  if (ui.actionExplain) renderExplain();
}

function actionLabel(p) {
  if(p.action==='joint_build')return 'Совместное строительство';
  if(p.action==='create_polity')return 'Создание государства';
  const a = p.raw || {};
  if (p.action === 'initiative') return 'Инициатива · ' + a.topic;
  if (p.action === 'invite') return 'Приглашение · ' + (a.country ? countryName(a.country) : 'Выберите страну');
  if (p.action === 'civic') return 'Управление · ' + a.order;
  if (p.action === 'campaign') return 'Штаб · ' + a.order;
  if (p.action === 'build') return `Строительство: ${a.building_type || 'объект'}`;
  if (p.action === 'produce') return `Производство: ${a.recipe || 'заказ'}`;
  if (p.action === 'budget') return `Бюджет: ${a.field || ''}`;
  if (p.action === 'diplomacy') return `Дипломатия: ${countryName(a.country)}`;
  if (p.action === 'cancel_build') return 'Отмена строительства';
  if (p.action === 'none') return 'Нужно уточнение';
  return p.action || 'Действие';
}
