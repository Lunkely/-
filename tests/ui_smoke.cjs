/* MERIDIAN 1.0 — end-to-end UI smoke test (Playwright + headless Chrome/Chromium).
 * Run via tests/run_ui_tests.sh (starts a temporary backend on a free port).
 * AI is disabled through the API for deterministic, fast fallback-mode checks.
 */
const path = require('path');
const fs = require('fs');
const os = require('os');
const assert = require('assert');
const { chromium } = require(path.join(__dirname, '..', 'node_modules', 'playwright-core'));

const BASE = process.argv[2] || process.env.MERIDIAN_URL || 'http://127.0.0.1:8797';

function chromePath() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  for (const p of ['/usr/bin/google-chrome', '/usr/bin/chromium-browser', '/usr/bin/chromium', '/snap/bin/chromium']) {
    if (fs.existsSync(p)) return p;
  }
  return undefined;
}

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: chromePath(),
    args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
  });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  const page = await ctx.newPage();
  let beforeFree;
  const processButton = async (target) => {
    await page.waitForFunction(()=>MERIDIAN.ui.state.plans?.length>0);
    await page.evaluate(async target=>{
      const {ui,adoptState}=await import('/src/engine/store.js');
      const out=await MERIDIAN.api.post('/api/game/advance',{days:1,operation_id:crypto.randomUUID(),revision:ui.state.revision});
      if(!out.summary.plan_results.every(x=>x.status==='done'))throw Error(out.summary.plan_results.map(x=>x.message).join());
      adoptState(out.state);
      ui.lastReport=null;
      if(target==='factory')return window.factory();
      if(typeof target==='string')return (await import('/src/engine/panels/industry.js')).buildingPanel(target);
      return window.panel(target);
    },target);
  };
  const errors = [];
  page.on('console', m => { if (m.type() === 'error') { errors.push(m.text()); console.log('  [console error]', m.text().slice(0, 250)); } });
  page.on('pageerror', e => { errors.push(e.message); console.log('  [pageerror]', e.message); });

  let promptAnswers = [];
  page.on('dialog', async d => {
    if (d.type() === 'prompt') await d.accept(promptAnswers.length ? promptAnswers.shift() : d.defaultValue());
    else await d.accept();
  });

  const step = async (name, fn) => {
    process.stdout.write(`• ${name} ... `);
    await fn();
    console.log('ok');
  };

  // Disable Ollama-backed paths through the public API for deterministic fallback checks.
  const dis = await ctx.request.post(BASE + '/api/ai/settings', { data: { settings: { ai_enabled: false } } });
  assert.strictEqual(dis.status(), 200);

  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => window.MERIDIAN && window.MERIDIAN.ui.ready, null, { timeout: 15000 });
  await page.waitForTimeout(900);

  await step('главное меню и вкладки', async () => {
    assert(await page.locator('#meridianMenu').isVisible());
    for (const [tab, title] of [['Справка', 'Справка'], ['Настройки', 'Интерфейс и масштаб'], ['ИИ', 'Локальный ИИ'], ['Сохранения', 'Сохранения'], ['Сценарии', 'Редактор сценариев']]) {
      await page.locator('.mm-nav button').filter({ hasText: new RegExp('^' + tab + '$') }).first().click();
      await page.waitForSelector('.mm-title');
      assert((await page.locator('.mm-title').first().innerText()).includes(title));
    }
  });

  await step('ИИ: панель очереди и фоновой памяти (ИИ отключён)', async () => {
    await page.evaluate(() => window.openMenu('ai'));
    await page.waitForSelector('#aiQueuePanel');
    await page.waitForFunction(() => {
      const t = document.getElementById('aiQueuePanel')?.innerText || '';
      return t.includes('Очередь ИИ');
    }, null, { timeout: 10000 });
    const qtext = await page.locator('#aiQueuePanel').innerText();
    assert(qtext.includes('очередь свободна') || qtext.includes('выполняется'), qtext);
    const bstat = await page.locator('#aiBatchStatus').innerText();
    assert(bstat.includes('Фоновая задача') || bstat.includes('Фоновых задач'), bstat.slice(0, 200));
    assert.strictEqual(await page.locator('#aiBatchStart').count(), 1);
    assert.strictEqual(await page.locator('#aiBatchCancel').count(), 1);
    assert(await page.locator('#aiBatchCancel').isDisabled(), 'cancel batch must be disabled when idle');
    assert.strictEqual(await page.locator('#aiCancelAll').count(), 1);
    const retries = page.locator('.mm-field', { hasText: 'Повторы при ошибке' }).locator('input');
    assert.strictEqual(await retries.count(), 1);
    await page.locator('#aiQueueRefresh').click();
    await page.waitForTimeout(200);
    await page.evaluate(() => window.closeMenu());
  });

  await step('масштаб интерфейса', async () => {
    await page.locator('.mm-nav button', { hasText: 'Настройки' }).click();
    await page.waitForSelector('.mm-field input[type=range]');
    const before = await page.evaluate(() => getComputedStyle(document.documentElement).fontSize);
    assert.strictEqual(before, '13px');
    await page.locator('.mm-field input[type=range]').evaluate((el) => {
      el.value = '120';
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await page.waitForTimeout(120);
    assert.strictEqual(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize), '15.6px');
    assert.strictEqual(await page.evaluate(() => JSON.parse(localStorage.getItem('meridian_ui_settings') || '{}').uiScale), 120);
    await page.locator('.mm-actions button', { hasText: 'Масштаб 100%' }).click();
    await page.waitForTimeout(250);
    assert.strictEqual(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize), '13px');
  });

  await step('редактор сценариев: шаблон, проверка, правка JSON, экспорт и импорт', async () => {
    await page.locator('.mm-nav button').filter({ hasText: /^Сценарии$/ }).click();
    await page.waitForSelector('#scenarioJson');
    assert.strictEqual(await page.locator('.mm-scen-row').count(), 3);
    assert.strictEqual(await page.locator('.mm-scen-badge.custom').count(), 0);

    await page.locator('#scenTemplateBtn').click();
    await page.waitForFunction(() => document.getElementById('scenarioJson').value.includes('cold-peace-2030'));
    assert.strictEqual(await page.locator('#scenName').inputValue(), 'Холодный мир 2030');
    assert.strictEqual(await page.locator('#scenStart').inputValue(), '2030-03-01');
    assert.strictEqual(await page.locator('#scenPlayer').inputValue(), 'DE');
    assert.strictEqual(await page.locator('#scenRuleHistorical').isChecked(), false);
    assert.strictEqual(await page.locator('#scenRuleAlt').isChecked(), true);

    // Edit via the form and make sure the documented JSON is updated.
    await page.locator('#scenName').fill('Холодный мир 2030 (UI)');
    await page.locator('#scenName').dispatchEvent('change');
    await page.waitForFunction(() => document.getElementById('scenarioJson').value.includes('Холодный мир 2030 (UI)'));
    // Add a foreign license seller and enough treasury for the new country via JSON.
    const edited = await page.locator('#scenarioJson').inputValue();
    const scObj = JSON.parse(edited);
    scObj.technologies = scObj.technologies || {};
    scObj.technologies.PL = ['energy_1', 'energy_2'];
    scObj.countries.NEW.cash = 30;
    await page.locator('#scenarioJson').fill(JSON.stringify(scObj, null, 2));
    await page.locator('#scenarioJson').dispatchEvent('input');

    await page.locator('#scenValidateBtn').click();
    await page.waitForFunction(() => /Проверка пройдена/.test(document.getElementById('scenarioResult').innerText), null, { timeout: 10000 });

    await page.locator('#scenSaveBtn').click();
    await page.waitForFunction(() => /Сохранён|сохранён/.test(document.getElementById('scenarioResult').innerText), null, { timeout: 10000 });
    await page.waitForFunction(() => document.querySelectorAll('.mm-scen-row').length === 4);
    const savedRow = page.locator('.mm-scen-row', { hasText: 'Холодный мир 2030 (UI)' });
    assert.strictEqual(await savedRow.count(), 1);
    assert((await savedRow.innerText()).includes('мой'));

    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 10000 }),
      page.locator('#scenExportBtn').click(),
    ]);
    const exportPath = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'meridian-scen-')), 'scenario.json');
    await download.saveAs(exportPath);
    const exported = JSON.parse(fs.readFileSync(exportPath, 'utf8'));
    assert.strictEqual(exported.format, 'meridian-scenario');
    assert.strictEqual(exported.id, 'cold-peace-2030');
    assert.strictEqual(exported.name, 'Холодный мир 2030 (UI)');
    assert.strictEqual(exported.countries.NEW.flag, '⚓');
    assert.strictEqual(exported.countries.NEW.cash, 30);
    assert(exported.regions['DE-117'] === 'NEW');
    assert(exported.technologies.PL.includes('energy_2'));
    assert((await page.locator('#scenarioResult').innerText()).includes('экспортирован') || (await page.locator('#scenarioResult').innerText()).includes('Файл'));

    // Invalid JSON is rejected with explicit validation errors.
    await page.locator('#scenarioJson').fill('{"format":"meridian-scenario","version":1,"id":"BAD ID","countries":{"X":{"population":-5}}}');
    await page.locator('#scenarioJson').dispatchEvent('input');
    await page.locator('#scenValidateBtn').click();
    await page.waitForFunction(() => {
      const t = document.getElementById('scenarioResult').innerText;
      return /Проверка не пройдена/.test(t) && t.includes('id:');
    }, null, { timeout: 10000 });

    // Import from a file, save under another id, then delete it from the list.
    await page.locator('#scenImportFile').setInputFiles(exportPath);
    await page.waitForFunction(() => document.getElementById('scenarioJson').value.includes('Холодный мир 2030 (UI)'));
    const imported = JSON.parse(fs.readFileSync(exportPath, 'utf8'));
    imported.id = 'ui-imported';
    imported.name = 'Импорт UI';
    const importPath = path.join(path.dirname(exportPath), 'imported.json');
    fs.writeFileSync(importPath, JSON.stringify(imported, null, 2));
    await page.locator('#scenImportFile').setInputFiles(importPath);
    await page.waitForFunction(() => document.getElementById('scenarioJson').value.includes('ui-imported'));
    await page.locator('#scenSaveBtn').click();
    await page.waitForFunction(() => [...document.querySelectorAll('.mm-scen-row')].some(r => r.innerText.includes('Импорт UI')), null, { timeout: 10000 });
    const impRow = page.locator('.mm-scen-row', { hasText: 'Импорт UI' });
    await impRow.locator('button', { hasText: 'Удалить' }).click();
    await page.waitForFunction(() => ![...document.querySelectorAll('.mm-scen-row')].some(r => r.innerText.includes('Импорт UI')), null, { timeout: 10000 });
    assert.strictEqual(await page.locator('.mm-scen-row').count(), 4);
  });

  await step('пользовательский сценарий: новая страна, флаг, дата старта и исследования', async () => {
    const row = page.locator('.mm-scen-row', { hasText: 'Холодный мир 2030 (UI)' });
    await row.locator('button', { hasText: 'Играть' }).click();
    await page.waitForSelector('.mm-country-row');
    assert.strictEqual(await page.locator('.mm-setup select').first().inputValue(), 'cold-peace-2030');
    const newRow = page.locator('.mm-country-row', { hasText: 'Балтийский союз' });
    assert.strictEqual(await newRow.count(), 1);
    assert((await newRow.innerText()).includes('⚓'));
    await newRow.click();
    await page.waitForSelector('.mm-start');
    assert((await page.locator('.mm-detail-head').innerText()).includes('Балтийский союз'));
    assert((await page.locator('.mm-detail-head').innerText()).includes('⚓'));
    assert((await page.locator('.mm-detail-head').innerText()).includes('Гданьск'));
    assert((await page.locator('.mm-start').innerText()).includes('Балтийский союз'));
    await page.locator('.mm-start').click();
    await page.waitForFunction(() => MERIDIAN.ui.state && !MERIDIAN.ui.menuOpen, null, { timeout: 20000 });
    await page.waitForTimeout(600);
    const cs = await page.evaluate(() => ({
      player: MERIDIAN.ui.state.player,
      scenario: MERIDIAN.ui.state.scenario,
      name: MERIDIAN.ui.state.player_country.name,
      flag: MERIDIAN.ui.state.player_country.flag,
      day: MERIDIAN.ui.state.day,
      date: document.getElementById('date').textContent,
      sidebar: document.querySelector('aside h2')?.textContent || '',
    }));
    assert.strictEqual(cs.player, 'NEW');
    assert.strictEqual(cs.scenario, 'cold-peace-2030');
    assert.strictEqual(cs.name, 'Балтийский союз');
    assert.strictEqual(cs.flag, '⚓');
    assert.strictEqual(cs.day, 0);
    assert(cs.date.includes('2030'), cs.date);
    assert(cs.sidebar.includes('Балтийский союз'));

    // The research panel no longer sells licenses.
    await page.evaluate(() => window.panel(12));
    await page.waitForSelector('section button[data-tech-id]');
    assert.strictEqual(await page.locator('section button:has-text("Купить лицензию")').count(),0);
    assert.strictEqual(await page.locator('.rdTabs button').count(),11);
  });

  await step('новая игра: выбор страны щелчком по карте', async () => {
    await page.evaluate(() => {
      MERIDIAN.ui.menuScenario = 'world2026';
      MERIDIAN.ui.menuCountry = null;
      window.openMenu('new');
    });
    await page.waitForSelector('.mm-pick-map');
    await page.locator('.mm-nav button').filter({ hasText: /^Новая игра$/ }).click();
    await page.waitForSelector('.mm-pick-map');
    await page.locator('.mm-pick-map').click();
    await page.waitForTimeout(200);
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.pickCountry), true);
    await page.evaluate(() => M.view.setView([51.0, 10.4], 6.5));
    await page.waitForTimeout(250);
    await page.mouse.click(720, 430);
    await page.waitForSelector('.mm-start', { timeout: 10000 });
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.menuCountry), 'DE');
    assert((await page.locator('.mm-detail-head').innerText()).includes('Германия'));
    await page.locator('.mm-start').click();
    await page.waitForFunction(() => MERIDIAN.ui.state && !MERIDIAN.ui.menuOpen, null, { timeout: 20000 });
    await page.waitForTimeout(700);
    const s = await page.evaluate(() => ({ player: MERIDIAN.ui.state.player, day: MERIDIAN.ui.state.day, date: document.getElementById('date').textContent }));
    assert.strictEqual(s.player, 'DE');
    assert.strictEqual(s.day, 0);
    assert(s.date.includes('2026'));
  });

  await step('панели интерфейса', async () => {
    for (const i of [0, 1, 2, 3, 4, 5, 6, 7, 9, 11]) {
      await page.evaluate((n) => window.panel(n), i);
      await page.waitForTimeout(220);
      const len = await page.locator('section').evaluate((el) => el.innerText.length);
      assert(len > 20, `panel ${i} is empty`);
    }
    const navTitles = await page.locator('nav button').evaluateAll(buttons => buttons.map(button => button.title));
    assert(!navTitles.includes('Поиск города'));
    await page.evaluate(() => window.panel(5));
    await page.locator('section button').filter({ hasText: 'Выборы и партии' }).first().click();
    await page.waitForTimeout(250);
    const politicsText = await page.locator('section').innerText();
    assert(politicsText.includes('Политика и выборы'));
    assert(politicsText.includes('Законы'));
    assert(politicsText.toLowerCase().includes('кабинет'), `politics panel is missing cabinet: ${politicsText}`);
    await page.evaluate(() => window.panel(-1));
  });

  await step('решения · совместный проект и размеры окна', async () => {
    for(const [width,height] of [[1366,768],[1920,1080]]){
      await page.setViewportSize({width,height});
      await page.evaluate(()=>window.panel(7));
      await page.waitForSelector('#actionText');
      const rid=await page.evaluate(()=>Object.keys(MERIDIAN.ui.state.regions)[0]);
      const moneyBefore=await page.evaluate(()=>MERIDIAN.ui.state.player_country.cash);
      await page.getByLabel('Страна для переговоров').selectOption('FR');
      if(!await page.locator('.planTools button').count())await page.getByLabel('Добавить регион').selectOption(rid);
      await page.locator('#actionText').fill('Предложи им вместе построить университет здесь. Начинай, только если они оплатят половину. Наша доля не должна превышать 2 % текущего остатка казны');
      await page.locator('#actionTools button',{hasText:'Разобрать и проверить'}).click();
      await page.waitForSelector('.action-card');
      const preview=await page.locator('.action-card').first().innerText();
      assert(preview.includes('Франция') && preview.includes('предел'),preview);
      await page.locator('#actResult button',{hasText:/^В очередь/}).click();
      await page.waitForSelector('#planQueue');
      assert.strictEqual(await page.evaluate(()=>MERIDIAN.ui.state.player_country.cash),moneyBefore);
      assert(await page.locator('#planQueue').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
      await page.locator('#planQueue button',{hasText:'Снять'}).click();
      await page.waitForSelector('#planQueue',{state:'detached'});
      await page.keyboard.press('Escape');
    }
    await page.setViewportSize({width:1440,height:900});
  });
  await step('наука и технологии: ветви, исследование с партнёром и отмена', async () => {
    await page.evaluate(() => window.panel(12));
    await page.waitForSelector('#techBranch');
    assert((await page.locator('section h2').innerText()).includes('Наука и технологии'));
    // Гражданский раздел: 11 ветвей (без «Оборонных технологий»).
    assert.strictEqual(await page.locator('.rdTabs button').count(), 11);
    assert((await page.locator('section button[data-tech-id]').count()) >= 55);
    assert((await page.locator('section button[data-tech-id][data-status="available"]').count()) >= 1);
    assert((await page.locator('section').innerText()).includes('Действующие бонусы'));

    await page.locator('.rdTabs button[title=Энергетика]').click();
    await page.waitForFunction(() => document.querySelectorAll('section button[data-tech-id]').length === 55, null, { timeout: 10000 });
    assert.strictEqual(await page.locator('.rdTabs button[title=Обзор]').count(),0);
    await page.waitForFunction(() => document.querySelectorAll('section button[data-tech-id]').length >= 55, null, { timeout: 10000 });

    const firstAvail = page.locator('section button[data-tech-id][data-status="available"]').first();
    const techId = await firstAvail.getAttribute('data-tech-id');
    await firstAvail.click();
    await page.waitForSelector('#techFunding');
    await page.waitForSelector('section button:has-text("Начать исследование")');
    const detail = await page.locator('section').innerText();
    assert(detail.includes('Предыдущие открытия:'), 'requirements are not shown');
    assert(detail.includes('Эффект:'), 'effects are not shown');
    assert(detail.includes('Требования'), 'specialists/infrastructure requirements are not shown');
    assert((await page.locator('section button[data-partner-cc]').count()) >= 1);
    const partner = page.locator('section button[data-partner-cc]').first();
    const partnerCc = await partner.getAttribute('data-partner-cc');
    await partner.click();
    await page.waitForFunction(() => document.querySelectorAll('section button[data-partner-cc].blue').length === 1, null, { timeout: 10000 });
    assert((await page.locator('section').innerText()).includes('Выбраны:'));
    await page.locator('#techFunding').selectOption('1.5');
    await page.waitForTimeout(150);
    await page.locator('section button:has-text("Начать исследование")').click();
    await processButton(12);
    await page.waitForFunction(() => /активные исследования/i.test(document.querySelector('section').innerText), null, { timeout: 10000 });
    const research = await page.evaluate(async () => await (await fetch('/api/technology')).json());
    const active = research.active;
    assert(active && active.tech === techId);
    assert.strictEqual(research.active_projects.length, 1);
    assert.strictEqual(research.max_active_projects, 3);
    assert.strictEqual(active.funding, 1.5);
    assert.deepStrictEqual(active.partners, [partnerCc]);
    assert(active.partner_share > 0 && active.speed > 1.5);
    await page.locator('section button:has-text("Отменить проект")').first().click();
    await processButton(12);
    await page.waitForFunction(() => ![...document.querySelectorAll('section button')].some(b => b.innerText.includes('Отменить проект')), null, { timeout: 10000 });
    const afterCancel = await page.evaluate(async () => (await (await fetch('/api/technology')).json()).active);
    assert.strictEqual(afterCancel, null);
  });

  await step('военные исследования: отдельное дерево оборонных технологий', async () => {
    await page.evaluate(() => window.panel(4));
    await page.locator('section button:has-text("Исследование")').first().click();
    await page.waitForSelector('#techBranch');
    assert((await page.locator('section h2').innerText()).includes('Военные исследования'));
    const titles = await page.locator('.rdTabs button').evaluateAll(buttons => buttons.map(b => b.title));
    assert(titles.includes('Пехота') && titles.includes('Танки'), `unit categories missing: ${titles}`);
    assert(!titles.includes('Обзор'), 'civilian overview must not appear in military research');
    assert((await page.locator('section .rdNode, section button[data-fleet-id], section button[data-tech-id]').count()) >= 1,
      'military research tree is empty');
    await page.evaluate(() => window.panel(12));
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Наука и технологии'),
      null, { timeout: 10000 });
  });

  await step('армия → дерево → конкретная модель и торговые операции',async()=>{
    await page.evaluate(()=>window.panel(4));
    await page.locator('section button:has-text("Исследование")').first().click();
    await page.waitForSelector('.rdTabs button[title="Пехота"]');
    await page.locator('.rdTabs button[title="Пехота"]').click();
    await page.waitForSelector('[data-fleet-id][data-status=researched]');
    const model=page.locator('[data-fleet-id][data-status=researched]').first();
    if(process.env.MERIDIAN_CAPTURE) await page.screenshot({path:process.env.MERIDIAN_CAPTURE});
    const name=await model.locator('strong').innerText();
    await model.click();
    await page.waitForSelector('section button:has-text("Заказать")');
    assert.strictEqual(await page.locator('section select').first().inputValue(),name);
    await page.evaluate(()=>window.panel(9));
    const trade=page.locator('.tradeOrder').first();
    await trade.locator('select').selectOption('import');
    await trade.locator('input').fill('0.05');
    await trade.locator('button').first().click();
    await page.waitForFunction(()=>document.querySelector('.tradeOrder input')?.defaultValue==='0.05');
    await trade.locator('select').selectOption('stop');
    await trade.locator('button').first().click();
    await page.waitForFunction(()=>document.querySelector('.tradeOrder select')?.value==='stop');
    await trade.locator('select').selectOption('auto');
    await trade.locator('button').first().click();
    await page.waitForTimeout(350);
  });

  await step('плотность и карты ресурсов: переключение и клики по карте', async () => {
    await page.evaluate(() => window.panel(-1));
    const sel = page.locator('#mapLayerSelect');
    await sel.waitFor({ state: 'visible' });
    assert.strictEqual(await sel.locator('option').count(), 3);
    assert.strictEqual(await page.evaluate(() => typeof window.M.layerOverlay), 'function');
    const layerIds = ['density', 'resources'];
    const optionValues = await sel.locator('option').evaluateAll(opts => opts.map(o => o.value));
    assert.deepStrictEqual(optionValues, ['off', ...layerIds]);

    for (const id of layerIds) {
      await sel.selectOption(id);
      await page.waitForFunction((lid) => {
        const legend = document.getElementById('mapLayerLegend');
        const s = document.getElementById('mapLayerSelect');
        return s.value === lid && legend.classList.contains('ml-on') && legend.innerText.trim().length > 3
          && window.MERIDIAN.mapLayers().hasData;
      }, id, { timeout: 15000 });
      assert.strictEqual(await page.evaluate(() => MERIDIAN.mapLayers().active), id);
      const legend = page.locator('#mapLayerLegend');
      const text = await legend.innerText();
      if (id === 'density') {
        assert(await legend.locator('.ml-ramp').count() === 1, `numeric legend missing for ${id}`);
        assert((await legend.locator('.ml-ramp').innerText()).trim().length > 2, `numeric legend empty for ${id}`);
      }
      if (id === 'density') assert(text.includes('чел./км²'), text);
      if (id === 'resources') {
        const resourceSelect = legend.locator('select[aria-label="Вид полезного ископаемого"]');
        assert.strictEqual(await resourceSelect.locator('option').count(), 15);
        assert(!(await legend.innerText()).includes('USGS MRDS'));
        await resourceSelect.selectOption('oil');
        await legend.locator('input[type="checkbox"]').check();
        assert((await legend.innerText()).includes('Игровой выпуск за день'));
        assert(await legend.locator('.stat').count() === 5);
        await legend.locator('input[type="checkbox"]').uncheck();
        await resourceSelect.selectOption('silver');
        await legend.locator('summary').first().click();
        assert((await legend.innerText()).includes('USGS MRDS'));
        assert.strictEqual(await legend.locator('.ml-resource-grade').count(), 3);
      }
    }

    // Overlay must not block selecting a region on the basemap.
    await sel.selectOption('density');
    await page.waitForFunction(() => window.MERIDIAN.mapLayers().active === 'density');
    await page.evaluate(() => M.view.setView([51.0, 10.4], 6.5));
    await page.waitForTimeout(350);
    await page.mouse.click(720, 430);
    await page.waitForFunction(() => !!M.regionChoice, null, { timeout: 8000 });
    assert.strictEqual(await page.evaluate(() => M.regionChoice.cc), 'DE');
    assert((await page.locator('section').innerText()).includes('Германия'));
    await sel.selectOption('off');
    await page.waitForFunction(() => !document.getElementById('mapLayerLegend').classList.contains('ml-on'));
    assert.strictEqual(await page.evaluate(() => MERIDIAN.mapLayers().active), 'off');
  });

  let buildingsAfter = 0;
  await step('строительство: предпросмотр и старт', async () => {
    const before = await page.evaluate(() => MERIDIAN.ui.state.buildings.length);
    await page.evaluate(() => window.panel(3));
    await page.waitForSelector('section button[data-build-type="hospital"]');
    await page.locator('[data-build-type=factory]').click();
    await page.waitForSelector('[data-build-type=medical_factory]');
    assert(await page.locator('section [data-build-type]').count() >= 10);
    await page.locator('section button[aria-label="Назад"]').click();
    await page.locator('section button[data-build-type="hospital"]').click();
    await page.waitForTimeout(250);
    await page.locator('section button', { hasText: 'Разместить в центре региона' }).click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Подтверждение'), null, { timeout: 10000 });
    await page.locator('section button', { hasText: 'Начать строительство' }).click();
    await processButton(3);
    await page.waitForTimeout(700);
    const after = await page.evaluate(() => ({ n: MERIDIAN.ui.state.buildings.length, types: MERIDIAN.ui.state.buildings.map(b => b.type) }));
    assert.strictEqual(after.n, before + 1);
    assert(after.types.includes('hospital'));
    buildingsAfter = after.n;
  });

  await step('производство: заказ', async () => {
    await page.evaluate(() => window.factory());
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Производство') || (document.querySelector('section h2')?.innerText || '').includes('Заказ'), null, { timeout: 5000 });
    const before = await page.evaluate(() => MERIDIAN.ui.state.production.orders.length);
    await page.locator('section button', { hasText: 'Пехотная группа' }).first().click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Заказ'), null, { timeout: 5000 });
    const orderSetupText = await page.locator('section').innerText();
    assert(orderSetupText.includes('Сталь на складе'), orderSetupText.slice(0, 300));
    assert.strictEqual(await page.locator('section input[type=number]').first().getAttribute('max'), '9007199254740991');
    await page.locator('section button', { hasText: /^Заказать$/ }).click();
    await processButton('factory');
    await page.waitForTimeout(650);
    const after = await page.evaluate(() => MERIDIAN.ui.state.production.orders.length);
    assert.strictEqual(after, before + 1);
  });

  await step('свободные действия (правила)', async () => {
    beforeFree=await page.evaluate(()=>MERIDIAN.ui.state.day);
    await page.evaluate(() => window.panel(7));
    await page.waitForSelector('#actionText');
    const cb = page.locator('section input[type=checkbox]').first();
    if (await cb.isChecked()) await cb.uncheck();
    await page.locator('#actionText').fill('Постройте школу в Баварии и увеличьте расходы на науку на 0.5');
    await page.locator('section button', { hasText: 'Разобрать и проверить' }).click();
    await page.waitForSelector('#actResult button', { timeout: 10000 });
    const prev = await page.locator('#actResult').innerText();
    assert(prev.includes('Разбор: правила'), prev.slice(0, 200));
    assert((prev.match(/✓/g) || []).length >= 2, prev.slice(0, 300));
    await page.locator('#actResult button', { hasText: /^В очередь/ }).click();
    await page.waitForSelector('#planQueue');
    assert.strictEqual(await page.evaluate(()=>MERIDIAN.ui.state.buildings.length), buildingsAfter);
    await page.locator('#planQueue button',{hasText:'Следующий ход'}).click();
    await page.locator('#advanceBtn').click();
    await page.waitForFunction(()=>!MERIDIAN.ui.advanceBusy && !MERIDIAN.ui.state.plans.length);
    const st = await page.evaluate(() => ({ types: MERIDIAN.ui.state.buildings.map(b => b.type), sci: MERIDIAN.ui.state.player_country.spending.science }));
    assert(st.types.includes('school'));
    assert(st.types.length === buildingsAfter + 1);
    assert(st.sci > 0);
    await page.locator('section button', { hasText: 'Откатить ход' }).click();
    await page.waitForFunction(day=>MERIDIAN.ui.state.day===day && MERIDIAN.ui.state.plans.length===2,beforeFree);
    assert.strictEqual(await page.evaluate(()=>MERIDIAN.ui.state.buildings.length), buildingsAfter);
  });

  await step('свободные действия: инициативы, приглашения, редактор, пояснение, разделение и черновики', async () => {
    await page.evaluate(() => window.panel(7));
    await page.waitForSelector('#actionText');
    const aiCb = page.locator('#actionUseAi');
    if (await aiCb.isChecked()) await aiCb.uncheck();
    assert.strictEqual(await page.locator('#actionQueue').count(), 1);

    assert.strictEqual(await page.locator('#actionIdeas').count(), 0);
    await page.locator('#actionText').fill('Устроить фестиваль света');
    await page.locator('#actionTools button', {hasText:'Разобрать и проверить'}).click();
    await page.waitForSelector('#actResult .action-card[data-status=ok]');
    assert((await page.locator('#actResult').innerText()).includes('Инициатива'));
    await page.locator('#actionText').fill('Пригласить президента другой страны на чай');
    await page.locator('#actionTools button', {hasText:'Разобрать и проверить'}).click();
    await page.locator('#actResult select[data-action-field=country]').selectOption('FR');
    await page.waitForSelector('#actResult .action-card[data-status=ok]');

    // Editor: priority change, numeric edit, explain, remove.
    await page.locator('#actionTools button', { hasText: /^Очистить$/ }).click();
    await page.waitForSelector('#actionText');
    await page.locator('#actionText').fill('Увеличьте расходы на образование на 0.5');
    await page.locator('#actionTools button', { hasText: 'Разобрать и проверить' }).click();
    await page.waitForSelector('.action-card', { timeout: 10000 });
    await page.locator('.action-card select[data-action-field="priority"]').first().selectOption('high');
    await page.waitForFunction(() => {
      const pill = document.querySelector('.action-card .action-priority');
      return (pill?.innerText || '').includes('высокий');
    }, null, { timeout: 10000 });
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.pendingActions?.[0]?.priority), 'high');
    const valInput = page.locator('.action-card input[data-action-field="value"]').first();
    await valInput.fill('0.75');
    await valInput.dispatchEvent('change');
    await page.waitForFunction(() => Math.abs(Number(MERIDIAN.ui.pendingActions?.[0]?.value) - 0.75) < 1e-6, null, { timeout: 10000 });

    await page.locator('#actionTools button', { hasText: 'Объяснить последствия' }).click();
    await page.waitForSelector('#actionExplain .action-explain-item', { timeout: 10000 });
    const explainText = await page.locator('#actionExplain').innerText();
    assert(explainText.includes('Последствия и оценка'), explainText.slice(0, 200));
    assert(explainText.includes('образован'), explainText.slice(0, 300));

    // Split a multi-unit order and delete one piece.
    await page.locator('#actionTools button', { hasText: /^Очистить$/ }).click();
    await page.waitForSelector('#actionText');
    await page.locator('#actionText').fill('Закажите 3 танка');
    await page.locator('#actionTools button', { hasText: 'Разобрать и проверить' }).click();
    await page.waitForSelector('.action-card', { timeout: 10000 });
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.pendingActions.length), 1);
    await page.locator('#actionTools button', { hasText: /^Разделить$/ }).click();
    await page.waitForFunction(() => document.querySelectorAll('#actResult .action-card').length === 3, null, { timeout: 10000 });
    const pieces = await page.evaluate(() => MERIDIAN.ui.pendingActions.map(a => a.quantity));
    assert.deepStrictEqual(pieces, [1, 1, 1]);
    assert((await page.locator('#actionNotice').innerText()).includes('разделён'));
    await page.locator('#actResult .action-card .action-delete').first().click();
    await page.waitForFunction(() => document.querySelectorAll('#actResult .action-card').length === 2, null, { timeout: 10000 });
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.pendingActions.length), 2);

    // Drafts: save (with parsed action), update in place, clear, load and delete.
    await page.locator('#actionTools button', { hasText: /^Очистить$/ }).click();
    await page.waitForSelector('#actionText');
    const draftText = 'Постройте больницу в Баварии';
    await page.locator('#actionText').fill(draftText);
    await page.locator('#actionTools button', { hasText: 'Разобрать и проверить' }).click();
    await page.waitForSelector('.action-card', { timeout: 10000 });
    await page.locator('#actionTools button', { hasText: /^Сохранить черновик$/ }).click();
    await page.waitForSelector('.action-draft', { timeout: 10000 });
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.state.action_drafts.length), 1);
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.state.action_drafts[0].actions.length), 1);
    assert(await page.evaluate(() => !!MERIDIAN.ui.editingDraftId));
    assert((await page.locator('.action-draft').first().innerText()).includes('день '+beforeFree));
    await page.locator('#actionText').fill('Постройте две больницы в Баварии');
    await page.locator('#actionTools button', { hasText: /^Сохранить черновик$/ }).click();
    await page.waitForFunction(() => MERIDIAN.ui.state.action_drafts?.[0]?.text === 'Постройте две больницы в Баварии', null, { timeout: 10000 });
    assert.deepStrictEqual(await page.evaluate(() => MERIDIAN.ui.state.action_drafts[0].actions), []);
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.state.action_drafts.length), 1);
    await page.locator('#actionTools button', { hasText: /^Очистить$/ }).click();
    await page.waitForSelector('#actionText');
    assert.strictEqual(await page.locator('#actionText').inputValue(), '');
    assert.strictEqual(await page.locator('.action-draft').count(), 1);
    await page.locator('.action-draft button', { hasText: 'Загрузить' }).first().click();
    await page.waitForFunction(() => document.getElementById('actionText')?.value === 'Постройте две больницы в Баварии', null, { timeout: 10000 });
    await page.locator('.action-draft button', { hasText: 'Удалить' }).first().click();
    await page.waitForFunction(() => (MERIDIAN.ui.state.action_drafts || []).length === 0, null, { timeout: 10000 });
    await page.waitForFunction(() => !document.querySelector('.action-draft'), null, { timeout: 5000 });
  });

  await step('перемотка времени, итоги и откат', async () => {
    await page.evaluate(() => window.panel(8));
    await page.waitForSelector('#advanceBtn');
    assert.strictEqual(await page.locator('.windowResize').count(),0);
    assert(!(await page.locator('section').innerText()).includes('Точки сохранения'));
    const boxBefore=await page.locator('section').boundingBox();
    await page.mouse.move(boxBefore.x+boxBefore.width-3,boxBefore.y+60);
    await page.mouse.down();
    await page.mouse.move(boxBefore.x+boxBefore.width+55,boxBefore.y+60);
    await page.mouse.up();
    assert((await page.locator('section').boundingBox()).width > boxBefore.width+40);
    await page.locator('#timePresets button[data-days="7"]').click();
    await page.waitForTimeout(300);
    await page.locator('#advanceBtn').click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Итоги перемотки'), null, { timeout: 60000 });
    const dayAfter = await page.evaluate(() => MERIDIAN.ui.state.day);
    assert(dayAfter >= 1);
    await page.locator('section button', { hasText: 'Откатить ход' }).click();
    await page.waitForFunction(day => MERIDIAN.ui.state.day === day, beforeFree, { timeout: 15000 });
    await page.waitForTimeout(600);
  });

  await step('альтернативная ветвь истории', async () => {
    assert.strictEqual(await page.locator('section button:has-text("Откатить ход")').count(),0);
    await page.evaluate(() => window.openMenu('saves'));
    await page.waitForSelector('.mm-save-row');
    promptAnswers.push('UI-ветвь');
    await page.locator('.mm-actions button', { hasText: 'Новая ветвь истории' }).click();
    await page.waitForFunction(() => MERIDIAN.ui.state.branch_info, null, { timeout: 15000 });
    await page.waitForTimeout(500);
    const bi = await page.evaluate(() => MERIDIAN.ui.state.branch_info);
    assert(bi && bi.from_day === beforeFree);
  });

  await step('сохранения: сохранить как, экспорт, импорт JSON', async () => {
    await page.evaluate(() => window.openMenu('saves'));
    await page.waitForSelector('.mm-save-row');
    const rowsBefore = await page.locator('.mm-save-row').count();
    promptAnswers.push('UI-сохранение');
    await page.locator('.mm-actions button', { hasText: 'Сохранить как' }).click();
    await page.waitForTimeout(1200);
    const rowsAfter = await page.locator('.mm-save-row').count();
    assert(rowsAfter >= rowsBefore + 1);
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 15000 }),
      page.locator('.mm-actions button', { hasText: 'Экспорт JSON' }).click(),
    ]);
    const exportPath = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'meridian-ui-')), 'export.json');
    await download.saveAs(exportPath);
    const exported = JSON.parse(fs.readFileSync(exportPath, 'utf8'));
    assert(exported.player === 'DE' && Array.isArray(exported.buildings));

    await page.setInputFiles('.mm-body input[type=file]', exportPath);
    await page.waitForFunction(() => !MERIDIAN.ui.menuOpen && !!MERIDIAN.ui.state, null, { timeout: 30000 });
    await page.waitForTimeout(600);
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.state.player), 'DE');
  });

  await step('события и новости: остановка перемотки, эффект события и публикация', async () => {
    const exported = await page.evaluate(async () => (await fetch('/api/game/export')).json());
    assert(exported && exported.countries && exported.player, 'export failed');
    const day0 = Number(exported.day || 0);
    exported.scripted_events = [{
      day: day0 + 1,
      date: exported.date,
      title: 'UI-событие перемотки',
      text: 'Сценарное событие для проверки остановки перемотки через интерфейс.',
      category: 'Политика',
      importance: 5,
      country: exported.player,
      effects: { stability: -1.0, cash: 5.0 },
      fired: false,
    }];
    exported.modifiers = Array.isArray(exported.modifiers) ? exported.modifiers : [];
    exported.modifiers.push({
      id: 'mod-ui-event-check',
      cc: exported.player,
      field: 'stability',
      delta: -1.5,
      expires_day: day0 + 30,
      source: 'event:UI-проверка эффектов',
    });
    const eventPath = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'meridian-ui-ev-')), 'event-state.json');
    fs.writeFileSync(eventPath, JSON.stringify(exported));

    await page.evaluate(() => window.openMenu('saves'));
    await page.waitForSelector('.mm-body input[type=file]', { state: 'attached' });
    await page.setInputFiles('.mm-body input[type=file]', eventPath);
    await page.waitForFunction(day => !MERIDIAN.ui.menuOpen && MERIDIAN.ui.state && MERIDIAN.ui.state.day === day, day0, { timeout: 30000 });
    await page.waitForTimeout(400);

    await page.evaluate(() => window.panel(8));
    await page.locator('#timeStops summary').click();
    await page.waitForSelector('#timeStops input[type=checkbox]');
    const eventCb = page.locator('#timeStops label', { hasText: 'Важные события' }).locator('input');
    if (!(await eventCb.isChecked())) await eventCb.check();
    await page.locator('#timePresets button[data-days="3"]').click();
    await page.waitForTimeout(200);
    await page.locator('#advanceBtn').click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Итоги перемотки'), null, { timeout: 60000 });
    const report = await page.locator('section').innerText();
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.state.day), day0+1, 'event did not stop advance');
    assert(report.includes('Остановка · UI-событие перемотки'), report.slice(0, 500));
    assert(report.includes('UI-событие перемотки'), 'event title missing in summary');
    assert(/новости хода/i.test(report), 'new publications block missing in summary');

    await page.evaluate(() => window.panel(2));
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Новости мира'), null, { timeout: 10000 });
    const newsText = await page.locator('section').innerText();
    assert(!/активные эффекты событий/i.test(newsText), newsText.slice(0, 500));
    assert(!newsText.includes('UI-проверка эффектов'), newsText.slice(0, 500));
    assert(newsText.includes('UI-событие перемотки'), newsText.slice(0, 500));
  });

  await step('импорт старого сохранения v0.11 из localStorage', async () => {
    await page.evaluate(() => {
      localStorage.setItem('meridian1', JSON.stringify({ playerCountry: 'FR', cash: 123.45, day: 0, policy: { tax: 31 }, countries: {} }));
      window.openMenu('saves');
    });
    await page.waitForTimeout(800);
    const legBtn = page.locator('.mm-actions button', { hasText: 'Импорт v0.11 из браузера' });
    assert((await legBtn.innerText()).includes('•'));
    await legBtn.click();
    await page.waitForFunction(() => !MERIDIAN.ui.menuOpen && MERIDIAN.ui.state?.player === 'FR', null, { timeout: 20000 });
    await page.waitForTimeout(500);
    const check = await page.evaluate(() => ({
      cash: MERIDIAN.ui.state.player_country.cash,
      tax: MERIDIAN.ui.state.player_country.tax,
      legacyRaw: localStorage.getItem('meridian1'),
    }));
    assert(Math.abs(check.cash - 123.45) < 0.05);
    assert.strictEqual(check.tax, 31);
    assert(check.legacyRaw && check.legacyRaw.includes('playerCountry'));
  });

  await step('дипломатия: чат, ответ в fallback-режиме', async () => {
    await page.evaluate(() => window.panel(0));
    await page.waitForTimeout(350);
    await page.locator('.diplomacyTools input[type=search]').fill('Польша');
    await page.locator('.diplomacyCountries button[data-country=PL]').click();
    await page.waitForSelector('#chatMsg', { timeout: 10000 });
    await page.locator('#chatMsg').fill('Предлагаю сотрудничество и торговое соглашение.');
    await page.locator('#compose button.blue').click();
    await page.waitForFunction(() => {
      const msgs = [...document.querySelectorAll('#chatThread .msg')];
      return msgs.some(m => !m.classList.contains('mine') && m.innerText.trim().length > 15) && !MERIDIAN.ui.chatBusy;
    }, null, { timeout: 30000 });
    const bubbles = await page.locator('#chatThread .msg').count();
    assert(bubbles >= 2);
    await page.waitForSelector('#chatQueue', { state: 'attached', timeout: 5000 });
    await page.waitForTimeout(250);
    assert.strictEqual(await page.locator('#chatQueue .ai-cancel-btn').isVisible(), false);
    assert(!(await page.locator('#chatQueue').innerText()).includes('Генерация:'));
  });

  await step('советник: fallback-ответ и изоляция', async () => {
    const beforeChats = await page.evaluate(() => MERIDIAN.ui.state.chats.length);
    await page.evaluate(() => window.advisorPanel());
    await page.waitForSelector('#advMsg');
    await page.locator('#advMsg').fill('Какие приоритеты бюджета посоветуешь?');
    await page.locator('#compose button.blue').click();
    await page.waitForFunction(() => {
      const msgs = [...document.querySelectorAll('#advThread .msg')];
      return msgs.some(m => !m.classList.contains('mine') && m.innerText.trim().length > 20) && !MERIDIAN.ui.advisorBusy;
    }, null, { timeout: 30000 });
    const after = await page.evaluate(() => ({ chats: MERIDIAN.ui.state.chats.length, adv: MERIDIAN.ui.state.advisor.messages.length }));
    assert.strictEqual(after.chats, beforeChats);
    assert(after.adv >= 2);
    await page.waitForSelector('#advisorQueue', { state: 'attached', timeout: 5000 });
    await page.waitForTimeout(250);
    assert.strictEqual(await page.locator('#advisorQueue .ai-cancel-btn').isVisible(), false);
  });

  await step('панель объекта: пауза, финансирование, отмена', async () => {
    await page.evaluate(() => window.panel(3));
    await page.waitForSelector('section button[data-build-type="school"]');
    await page.locator('section button[data-build-type="school"]').click();
    await page.waitForSelector('section button:has-text("Разместить в центре региона")');
    await page.locator('section button:has-text("Разместить в центре региона")').click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Подтверждение'), null, { timeout: 10000 });
    await page.locator('section button:has-text("Начать строительство")').click();
    await processButton(3);
    await page.waitForTimeout(650);
    const bid = await page.evaluate(() => MERIDIAN.ui.state.buildings.find(b => b.type === 'school' && b.status === 'building')?.id);
    assert(bid, 'school not started');
    await page.locator('section button', { hasText: 'Школа' }).first().click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Школа'), null, { timeout: 5000 });
    await page.locator('section button:has-text("Приостановить")').click();
    await processButton(bid);
    await page.waitForTimeout(350);
    assert(await page.evaluate((id) => MERIDIAN.ui.state.buildings.find(b => b.id === id)?.paused === true, bid));
    await page.locator('section button:has-text("Возобновить")').click();
    await processButton(bid);
    await page.waitForTimeout(350);
    await page.locator('section button:has-text("Финансирование +10%")').click();
    await processButton(bid);
    await page.waitForTimeout(350);
    const f1 = await page.evaluate((id) => MERIDIAN.ui.state.buildings.find(b => b.id === id)?.funding, bid);
    assert(f1 > 1.05, 'funding not applied: ' + f1);
    await page.locator('section button:has-text("Финансирование −10%")').click();
    await processButton(bid);
    await page.waitForTimeout(350);
    await page.locator('section button:has-text("Отменить стройку")').click();
    await processButton(3);
    await page.waitForTimeout(550);
    assert(await page.evaluate((id) => !MERIDIAN.ui.state.buildings.some(b => b.id === id), bid));
  });

  await step('производство: отмена заказа', async () => {
    await page.evaluate(() => window.factory());
    await page.waitForSelector('section button:has-text("Пехотная группа")');
    await page.locator('section button', { hasText: 'Пехотная группа' }).first().click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Заказ'), null, { timeout: 5000 });
    await page.locator('section button:has-text("Заказать")').click();
    await processButton('factory');
    await page.waitForTimeout(600);
    assert(await page.evaluate(() => MERIDIAN.ui.state.production.orders.length >= 1));
    const n0 = await page.evaluate(() => MERIDIAN.ui.state.production.orders.length);
    await page.locator('section button', { hasText: 'Отменить заказ' }).first().click();
    await processButton('factory');
    await page.waitForTimeout(550);
    assert.strictEqual(await page.evaluate(() => MERIDIAN.ui.state.production.orders.length), n0 - 1);
  });

  await step('отмена длинной перемотки из UI', async () => {
    await page.evaluate(() => window.panel(8));
    await page.waitForSelector('#customDays');
    await page.locator('#customDays').fill('15000');
    await page.locator('#customDays').dispatchEvent('change');
    await page.waitForTimeout(250);
    await page.locator('#timeStops summary').click();
    for (const cb of await page.locator('#timeStops input[type=checkbox]').all()) {
      if (await cb.isChecked()) await cb.uncheck();
    }
    await page.locator('#advanceBtn').click();
    await page.waitForSelector('section button:has-text("Отменить перемотку")', { timeout: 5000 });
    await page.waitForTimeout(120);
    await page.locator('section button:has-text("Отменить перемотку")').click();
    await page.waitForFunction(() => (document.querySelector('section h2')?.innerText || '').includes('Итоги перемотки'), null, { timeout: 60000 });
    const day = await page.evaluate(() => MERIDIAN.ui.state.day);
    assert(day < 15000, 'advance not cancelled: day=' + day);
  });

  await step('удаление текущего сохранения и новый старт из меню', async () => {
    await page.evaluate(() => window.openMenu('saves'));
    await page.waitForSelector('.mm-save-row.current');
    await page.locator('.mm-save-row.current button', { hasText: 'Удалить' }).click();
    await page.waitForFunction(() => MERIDIAN.ui.state === null, null, { timeout: 10000 });
    await page.waitForTimeout(400);
    assert(await page.locator('#meridianMenu').isVisible());
    await page.locator('.mm-nav button', { hasText: 'Новая игра' }).click();
    await page.waitForSelector('.mm-country-row');
    await page.locator('.mm-country-row').first().click();
    await page.waitForSelector('.mm-start');
    await page.locator('.mm-start').click();
    await page.waitForFunction(() => MERIDIAN.ui.state && !MERIDIAN.ui.menuOpen, null, { timeout: 20000 });
    assert(await page.evaluate(() => !!MERIDIAN.ui.state.player));
  });

  await step('выход из игры через меню не требуется — проверка ошибок консоли', async () => {
    const critical = errors.filter(e => !/Failed to load resource: the server responded with a status of 404/.test(e));
    assert.deepStrictEqual(critical, []);
  });

  await browser.close();
  console.log('\nUI smoke: все проверки пройдены.');
})().catch((e) => {
  console.error('\nUI smoke FAILED:', e && e.stack || e);
  process.exit(1);
});
