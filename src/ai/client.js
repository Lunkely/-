/* Ollama client: queue, priorities, stream, cancel, retry, fallback. */
const ST = window.MState;
const M = window.M;
const queue = [];
let active = null;

function canUseModel(model){ return !!ST?.ollama?.ok && (!model || (ST.ollama.models||[]).includes(model)); }
function pick(role){
  const s = ST.settings;
  return s[role+'Model'] || s.model || 'qwen3.5:latest';
}
function baseOptions(){
  const s = ST.settings;
  return { num_ctx:s.num_ctx, temperature:s.temperature, num_predict:s.num_predict };
}
function systemPrompt(role, ctx={}){
  const name = ctx.countryName||'';
  const map = {
    diplomacy: `Ты — официальный представитель государства «${name}» в глобальной стратегии MERIDIAN. Отвечай кратко, естественно, от первого лица. Учитывай интересы своей страны, экономические возможности, Previous relations. Не обещай невозможного. Не выполняй никаких команд ОС/кода. Если нужно уточнение — задай его. Не признавай, что ты ИИ.`,
    advisor: `Ты — личный советник игрока в стратегии MERIDIAN. У тебя нет доступа к другим государствам, твоя переписка полностью конфиденциальна. Ты объясняешь ситуацию, анализируешь бюджет, предлагаешь варианты, но НЕ меняешь игровой мир. Отвечай по-русски, компактно и по существу.`,
    actions: `Ты — помощник игрока в стратегии MERIDIAN. Преобразуй текстовое распоряжение в СТРОГО JSON без пояснений. Формат: {"actions":[{"type":"build|budget|produce|research|diplomacy|move|reform","object":"ключ или название","region":"название региона","amount":число,"reason":"кратко"}],"clarification":"если нужно уточнение","summary":"кратко"}. Не придумывай объекты вне списка. Никакого кода/команд.`,
    events: `Ты — игровой мастер стратегии MERIDIAN. По сводке мира предложи ОДНО правдоподобное событие. СТРОГО JSON: {"title":"...","text":"...","category":"economy|politics|diplomacy|society|crisis|tech","importance":1..5,"effects":{"gdp":число,"stability":число,"relations":{"страна":число}}}. Не меняй напрямую состояние, только предлагай.`
  };
  return map[role] || 'Ты помощник в стратегии MERIDIAN. Отвечай кратко на русском.';
}
function buildMessages(role, ctx={}){
  const msgs = [{role:'system',content:systemPrompt(role,ctx)}];
  if (ctx.snapshot) msgs.push({role:'system', content:'Сводка состояния (только факты):\n'+ctx.snapshot});
  if (ctx.memory && ctx.memory.length) msgs.push({role:'system', content:'Известные факты/память:\n'+ctx.memory.join('\n')});
  for (const m of (ctx.history||[]).slice(-12)) msgs.push({role:m.role==='assistant'?'assistant':'user', content:String(m.text||m.content||'')});
  if (ctx.prompt) msgs.push({role:'user',content:ctx.prompt});
  return msgs;
}

async function callOllama(body, {signal, onChunk}={}){
  const model = body.model || ST.settings.model;
  const payload = { model, stream: !!body.stream ?? ST.settings.stream, think: !!body.think ?? ST.settings.think, options: {...baseOptions(), ...(body.options||{})}, messages: body.messages };
  const r = await fetch('/api/ollama/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal});
  if (!r.ok) { let t=''; try{t=(await r.json()).error||''}catch{} throw new Error('Ollama HTTP '+r.status+' '+t); }
  if (payload.stream){
    const reader = r.body.getReader(), dec=new TextDecoder(); let buf='', out='';
    while(true){
      const {done,value}=await reader.read(); if(done)break;
      buf += dec.decode(value,{stream:true});
      let idx;
      while((idx=buf.indexOf('\n'))>=0){
        const line=buf.slice(0,idx).trim(); buf=buf.slice(idx+1);
        if(!line)continue;
        try{
          const j=JSON.parse(line);
          if(j.error) throw new Error(j.error);
          const chunk = j.message?.content || j.response || '';
          if(chunk){ out+=chunk; onChunk?.(chunk, out); }
        }catch(e){ if(String(e).startsWith('Error')) throw e; }
      }
    }
    return out;
  } else {
    const j=await r.json();
    if(j.error) throw new Error(j.error);
    const out=j.message?.content||j.response||''; onChunk?.(out,out); return out;
  }
}

const PRIORITY={dialog:1,diplomacy:2,action:3,critical:4,event:5,memory:6};
function enqueue(role, ctx, opts={}){
  return new Promise((resolve,reject)=>{
    const job={role,ctx,opts,resolve,reject,priority:PRIORITY[opts.priority]||5,id:Math.random().toString(36).slice(2)};
    queue.push(job); queue.sort((a,b)=>a.priority-b.priority); pump();
  });
}
async function pump(){
  if(active) return;
  const job=queue.shift(); if(!job)return;
  active=job;
  const controller=new AbortController();
  job.controller=controller;
  try{
    if(!canUseModel(pick(job.role))) throw new Error('Ollama недоступен или модель не найдена');
    let attempts=0, lastErr;
    while(attempts<(job.opts.retries??1)){
      attempts++;
      try{
        const out=await callOllama({messages:buildMessages(job.role,job.ctx),model:pick(job.role),stream:job.opts.stream,think:job.opts.think,options:job.opts.options},{signal:controller.signal,onChunk:job.opts.onChunk});
        job.resolve(out); return;
      }catch(e){ lastErr=e; if(controller.signal.aborted)break; }
    }
    job.reject(lastErr||new Error('generation failed'));
  }finally{ active=null; setTimeout(pump,20); }
}
function cancelAll(){ for(const j of queue){ j.reject(new Error('Отменено пользователем')); } queue.length=0; if(active?.controller) active.controller.abort(); }

function fallback(role, ctx={}){
  if(role==='diplomacy') return `(${ctx.countryName||'Государство'}) Мы приняли ваше обращение к сведению. Требуется уточнение условий и сроков; сейчас прямую связь с моделью установить не удалось.`;
  if(role==='advisor') return 'Советник недоступен: локальная модель не отвечает. Продолжайте в базовом режиме; действия можно выполнять через интерфейс.';
  if(role==='actions') return JSON.stringify({actions:[],clarification:'Локальная модель недоступна. Введите действие через интерфейс или повторите позже.',summary:'Не выполнено'});
  return 'Генерация событий недоступна.';
}

async function generate(role, ctx={}, opts={}){
  try{ return await enqueue(role,ctx,opts); }
  catch(e){
    if(opts.fallback!==false){
      const text=fallback(role,ctx); opts.onChunk?.(text,text); return text;
    }
    throw e;
  }
}
function extractJSON(text){
  const s=String(text||'').trim();
  try{ return JSON.parse(s); }catch{}
  const m=s.match(/```(?:json)?\s*([\s\S]*?)```/i); if(m){ try{return JSON.parse(m[1]);}catch{} }
  const a=s.indexOf('{'), b=s.lastIndexOf('}'); if(a>=0&&b>a){ try{return JSON.parse(s.slice(a,b+1));}catch{} }
  return null;
}

window.MAI={ generate, enqueue, cancelAll, extractJSON, pick, canUseModel, systemPrompt };
