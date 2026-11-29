/* Destructive regression against a disposable MOCK console, never real data. */
'use strict';
const assert = require('node:assert/strict');
const http = require('node:http');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for an isolated mock console');
const headers = {'X-Founder-Token': token};

(async () => {
  const stub = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => {
      const body = JSON.stringify({choices:[{message:{content:'Local test model'},finish_reason:'stop'}],
        usage:{prompt_tokens:19,completion_tokens:7}});
      res.writeHead(200, {'Content-Type':'application/json','Content-Length':Buffer.byteLength(body)});
      res.end(body);
    });
  });
  await new Promise(resolve => stub.listen(0, '127.0.0.1', resolve));
  let browser;
  try {
    browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_PATH || undefined,
      args:['--no-sandbox','--disable-dev-shm-usage']});
    const page = await browser.newPage({viewport:{width:1440,height:900}}), errors = [];
    page.on('pageerror', error => errors.push(String(error)));
    page.on('dialog', dialog => dialog.accept());
    assert.equal((await (await page.request.get(base+'/api/config')).json()).simulated, true, 'Use only mock data');
    await page.goto(base+'/');
    await page.fill('#login-form input[name=token]', token);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');

    // One real local HTTP exchange exercises the body-byte meter, not a model
    // provider or internet bill. The URL itself must not appear in the UI.
    const localUrl = `http://127.0.0.1:${stub.address().port}/v1`;
    let result = await page.request.put(base+'/api/model/shared', {headers, data:{provider:'openai-compatible',model:'stub',base_url:localUrl}});
    assert.equal(result.status(), 200);
    result = await page.request.post(base+'/api/model/test', {headers, data:{}});
    assert.equal(result.status(), 200);
    assert.equal((await result.json()).ok, true);
    result = await page.request.put(base+'/api/model/shared', {headers, data:{provider:'mock',model:'company-mock-1',clear_api_key:true}});
    assert.equal(result.status(), 200);
    const overview = await (await page.request.get(base+'/api/usage/overview', {headers})).json();
    assert(overview.tokens.calls >= 1 && overview.network.transfers >= 1);
    assert(overview.network.sent_bytes > 0 && overview.network.received_bytes > 0);
    const expectedTotal = await page.evaluate(n => new Intl.NumberFormat('fa-IR').format(n),
      overview.tokens.tokens_in + overview.tokens.tokens_out);
    await page.click('[data-view=usage]');
    await page.waitForSelector('#view-usage.active #usage-summary .metric');
    assert.equal(await page.locator('#usage-summary .metric').count(), 4);
    assert((await page.locator('#usage-summary').innerText()).includes(expectedTotal));
    assert((await page.locator('#usage-network').innerText()).includes('درخواست‌های مدل'));
    assert((await page.locator('#usage-agents').innerText()).includes('بدون انتساب به عضو'));
    assert((await page.locator('#view-usage').innerText()).includes('قبض اپراتور نیست'));
    assert(!(await page.locator('#view-usage').innerText()).includes(localUrl));
    await page.waitForSelector('#resource-metrics .resource-stat');
    assert.equal(await page.locator('#resource-metrics .resource-stat').count(), 4);
    assert((await page.locator('#view-usage').innerText()).includes('سقف سخت سیستم‌عامل'));
    // Exercise persisted limits without subjecting the test server to an OS cap.
    await page.fill('#resource-form [name=cpu_percent]', '97');
    await page.fill('#resource-form [name=memory_value]', '4096');
    await page.uncheck('#resource-form [name=hard_enabled]');
    await page.fill('#resource-form [name=network_24h_mib]', '1024');
    await page.locator('#resource-form details summary').click();
    await page.fill('#resource-form [name=project_max_turns]', '30');
    const savedLimits=page.waitForResponse(r=>r.url().endsWith('/api/resources/limits')&&r.request().method()==='PUT');
    await page.click('#resource-form button[type=submit]');
    const limits=await (await savedLimits).json();
    assert.equal(limits.limits.cpu_percent,97);assert.equal(limits.limits.memory_mib,4096);
    assert.equal(limits.limits.hard_enabled,false);assert.equal(limits.project_budget_defaults.max_turns,30);
    await page.waitForFunction(()=>document.querySelector('#resource-save-status')?.textContent.includes('ذخیره شد'));
    await page.fill('#resource-form [name=cpu_percent]', '85');
    await page.waitForTimeout(3400);
    assert.equal(await page.inputValue('#resource-form [name=cpu_percent]'), '85', 'live polling must not overwrite edits');
    assert.equal((await page.request.put(base+'/api/resources/limits',{headers,data:{}})).status(),200);
    await page.click('#refresh-usage');

    await page.click('[data-view=agents]');
    await page.waitForSelector('#organization-chart .org-group', {state:'attached'});
    await page.locator('.org-panel summary').click();
    assert((await page.locator('#organization-chart').innerText()).includes('گزارش به'));
    await page.click('[data-agent="researcher"]');
    await page.waitForSelector('#dialog[open] .readiness-section');
    const retryResponse = page.waitForResponse(r => r.url().endsWith('/api/agents/researcher/readiness/retry') && r.request().method()==='POST');
    await page.click('#dialog [data-readiness-retry="researcher"]');
    assert.equal((await retryResponse).status(), 200);
    await page.waitForFunction(() => document.querySelector('#dialog .readiness-section')?.textContent.includes('حد آستانه را گذرانده'));
    const detail = await (await page.request.get(base+'/api/agents/researcher/readiness', {headers})).json();
    assert(detail.ready && detail.latest.simulated && detail.latest.questions.length === 3);
    const text = await page.locator('#dialog .readiness-section').innerText();
    assert(text.includes('آستانهٔ کل') && text.includes('منابعی که به آزمون داده شد'));
    assert(text.includes('Q1') && text.includes('آزمایشی') && text.includes('داور مستقل نیست'));
    await page.click('#dialog [data-close-dialog]');

    // New model-provided answers/sources must be displayed as text, not HTML.
    const agentRoute = '**/api/agents/researcher';
    await page.route(agentRoute, async route => {
      if (route.request().method() !== 'GET') return route.continue();
      const upstream = await route.fetch(), data = await upstream.json();
      data.readiness_history[0].questions[0].answer = '<img src=x onerror="window.readinessXss=1">';
      return route.fulfill({response:upstream, json:data});
    });
    await page.click('[data-agent="researcher"]');
    await page.waitForSelector('#dialog[open] .readiness-section');
    assert((await page.locator('#dialog .readiness-section').textContent()).includes('<img src=x'));
    assert.equal(await page.locator('#dialog .readiness-section img').count(), 0);
    assert.equal(await page.evaluate(() => window.readinessXss), undefined);
    await page.unroute(agentRoute);
    await page.click('#dialog [data-close-dialog]');

    result = await page.request.post(base+'/api/projects', {headers, data:{goal:'Prepare an evidence-based research service',run:false}});
    assert.equal(result.status(), 200);
    const pid = (await result.json()).project.project_id;
    result = await page.request.post(`${base}/api/projects/${pid}/run?background=false`, {headers, timeout:90000});
    assert.equal(result.status(), 200);
    const report = await (await page.request.get(`${base}/api/projects/${pid}/report`, {headers})).json();
    assert(report.readiness.ceo && Object.keys(report.outputs_by_agent).length > 1);
    assert(report.management_attempt && ['applied','no_change','invalid'].includes(report.management_attempt.status));
    // Inject an oversized-context omission into this browser response; the
    // backend's real selection logic is separately covered by Python tests.
    const reportRoute = `**/api/projects/${pid}/report`;
    await page.route(reportRoute, async route => {
      const upstream = await route.fetch(), data = await upstream.json();
      data.management_attempt.omitted_targets = ['<img src=x onerror="window.omittedXss=1">'];
      return route.fulfill({response:upstream, json:data});
    });
    await page.click('[data-view=projects]');
    await page.waitForSelector(`[data-report="${pid}"]`);
    await page.click(`[data-report="${pid}"]`);
    await page.waitForSelector('#dialog[open]');
    const reportText = await page.locator('#dialog').innerText();
    for (const label of ['آمادگی اعضا پیش از کار','ترتیب گردش کار','مصرف و خروجی هر عضو','حجم ثبت‌شدهٔ این پروژه','بازبینی مدیرعامل']) {
      assert(reportText.includes(label), label);
    }
    assert(reportText.includes('نه لزوماً وضعیت فعلی') && reportText.includes('به‌دلیل سقف پیام بررسی نشدند'));
    assert(reportText.includes('<img src=x') && await page.locator('#dialog img').count() === 0);
    assert.equal(await page.evaluate(() => window.omittedXss), undefined);
    await page.unroute(reportRoute);
    await page.click('#dialog [data-close-dialog]');
    // A skipped review has no durable attempt; its founder-visible reason is
    // still present in the project reflection summary.
    await page.route(reportRoute, async route => {
      const upstream = await route.fetch(), data = await upstream.json();
      data.management_attempt = null;
      data.project.metadata.reflection.management = {status:'skipped', reason:'bounded-test-reason'};
      return route.fulfill({response:upstream, json:data});
    });
    await page.click(`[data-report="${pid}"]`);
    await page.waitForSelector('#dialog[open]');
    assert((await page.locator('#dialog').innerText()).includes('bounded-test-reason'));
    await page.unroute(reportRoute);
    await page.click('#dialog [data-close-dialog]');
    assert.deepEqual(errors, []);

    const mobile = await browser.newPage({viewport:{width:390,height:844}});
    mobile.on('pageerror', error => errors.push(String(error)));
    await mobile.goto(base+'/');
    await mobile.fill('#login-form input[name=token]', token);
    await mobile.click('#login-form button[type=submit]');
    await mobile.waitForSelector('.metric');
    await mobile.click('#mobile-menu');
    await mobile.click('[data-view=usage]');
    await mobile.waitForSelector('#view-usage.active #usage-agents table');
    await mobile.waitForSelector('#resource-metrics .resource-stat');
    assert.equal(await mobile.locator('#resource-metrics .resource-stat').count(), 4);
    await mobile.selectOption('#resource-form [name=memory_unit]', 'percent');
    await mobile.fill('#resource-form [name=memory_value]', '90');
    await mobile.uncheck('#resource-form [name=hard_enabled]');
    const mobileSave=mobile.waitForResponse(r=>r.url().endsWith('/api/resources/limits')&&r.request().method()==='PUT');
    await mobile.click('#resource-form button[type=submit]');
    const mobileLimits=await (await mobileSave).json();
    assert.equal(mobileLimits.limits.memory_percent,90);assert.equal(mobileLimits.limits.memory_mib,null);
    assert.equal(await mobile.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'mobile usage overflow');
    assert.equal((await mobile.request.put(base+'/api/resources/limits',{headers,data:{}})).status(),200);
    assert.deepEqual(errors, []);
    await mobile.close();
    console.log('PASS: mock readiness, role sources, CEO reporting, resource controls and desktop/mobile UI; measured local HTTP bytes.');
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => stub.close(resolve));
  }
})().catch(error => { console.error(error.stack); process.exitCode=1; });
