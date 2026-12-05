/* Destructive regression against a disposable MOCK console, never real data. */
'use strict';
const assert = require('node:assert/strict');
const http = require('node:http');
const net = require('node:net');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for an isolated mock console');
const headers = {'X-Founder-Token': token};

(async () => {
  const observed = [];
  const stub = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => {
      observed.push({method:req.method, path:req.url, auth:req.headers.authorization||'',
        model:req.method==='POST' ? JSON.parse(Buffer.concat(chunks).toString('utf8')).model : undefined});
      const rejected = req.method==='GET' && req.headers.authorization==='Bearer local-rejected-key';
      const upstreamFailure = req.method==='GET' && req.headers.authorization==='Bearer local-upstream-error';
      const body = JSON.stringify(rejected ? {error:'local-rejected-key must never be displayed'}
        : upstreamFailure ? {error:'local-upstream-error private body'}
        : req.method === 'GET' && req.url === '/v1/models'
        ? {data:[{id:'local/arena-test'}, {id:'local/tokenrouter-test'}, {id:'coding-router-preview'}]}
        : {choices:[{message:{content:'Local test model'},finish_reason:'stop'}],
           usage:{prompt_tokens:19,completion_tokens:7}});
      res.writeHead(rejected ? 401 : upstreamFailure ? 502 : 200, {'Content-Type':'application/json','Content-Length':Buffer.byteLength(body)});
      res.end(body);
    });
  });
  await new Promise(resolve => stub.listen(0, '127.0.0.1', resolve));
  let browser, releaseOld;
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

    // Arena's preset defaults to its documented endpoint, but all requests in
    // this test go to a disposable local stub using a synthetic key. This
    // checks the UI's unsaved form -> discovery -> select -> save -> vault ->
    // test path without contacting Arena or validating a real account.
    const localUrl = `http://127.0.0.1:${stub.address().port}/v1`;
    await page.click('[data-view=models]');
    await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    await page.selectOption('#model-provider','arena');
    assert.equal(await page.inputValue('#model-url'),'https://api.arena.ai/v1');
    assert.equal(await page.inputValue('#model-name'),'coding-router-preview');
    await page.fill('#model-url',localUrl);
    await page.fill('#model-form [name=api_key]','local-arena-test-key');
    // A founder can isolate the network before saving anything. The key that
    // is already typed must not be posted to our keyless diagnostic or stub.
    await page.click('#model-form .model-network summary');
    assert.equal(await page.inputValue('#model-form [name=network_mode]'),'auto');
    await page.selectOption('#model-form [name=network_mode]','direct');
    let check=page.waitForResponse(r=>r.url().endsWith('/api/model/connection-check')&&r.request().method()==='POST');
    await page.click('#model-form [data-network-check]');
    const checked=await check, checkBody=checked.request().postDataJSON();
    assert.equal(checked.status(),200);assert.equal(checkBody.network_route,'direct');
    assert(!('api_key' in checkBody)&&!('model' in checkBody));
    assert.equal(observed.at(-1).auth,'');
    await page.waitForFunction(()=>document.querySelector('#model-form [data-network-status]')?.textContent.includes('HTTP 200'));
    assert((await page.locator('#model-form [data-network-status]').innerText()).includes('اعتبار کلید یا مدل را تأیید نمی‌کند'));
    let networkReportText=await page.inputValue('#model-form [data-network-report]'),networkReport=JSON.parse(networkReportText);
    assert.equal(networkReport.source,'keyless_check');assert.equal(networkReport.route,'direct');
    assert.equal(networkReport.diagnostics.peer,'destination');assert.equal(networkReport.diagnostics.tcp,'ok');
    assert.equal(networkReport.diagnostics.http,'response');assert.equal(networkReport.http_status,200);
    assert(!networkReportText.includes('local-arena-test-key')&&!networkReportText.includes(localUrl)&&!networkReportText.includes('127.0.0.1'));
    await page.click('#model-form [data-network-copy]');
    assert((await page.locator('#model-form [data-network-copy-status]').innerText()).includes('کپی'));
    assert.equal(await page.inputValue('#model-form [name=api_key]'),'local-arena-test-key');
    // The browser comparison opens exactly the API path, not the provider's
    // home page, and does not copy the form key into the navigation.
    const popupPromise=page.waitForEvent('popup');
    await page.click('#model-form [data-browser-check]');
    const popup=await popupPromise;await popup.waitForLoadState('domcontentloaded');
    assert.equal(popup.url(),localUrl+'/models');assert.equal(observed.at(-1).auth,'');
    await popup.close();
    await page.selectOption('#model-form [name=network_mode]','proxy');
    assert.equal(await page.isHidden('#model-form [data-network-report-wrap]'),true);
    await page.fill('#model-form [name=network_proxy]','http://user:proxy-password@127.0.0.1:1234');
    check=page.waitForResponse(r=>r.url().endsWith('/api/model/connection-check')&&r.request().method()==='POST');
    await page.click('#model-form [data-network-check]');assert.equal((await check).status(),400);
    await page.waitForFunction(()=>document.querySelector('#model-form [data-network-status]')?.textContent.includes('بدون نام کاربری یا رمز'));
    assert(!(await page.locator('#model-form [data-network-status]').innerText()).includes('proxy-password'));
    await page.selectOption('#model-form [name=network_mode]','direct');
    // A late result for a previously selected provider must not populate a
    // different destination, and a typed key must not follow that switch.
    let oldStarted, oldFinished;
    const oldRelease = new Promise(resolve=>{releaseOld=resolve;});
    const oldBegan = new Promise(resolve=>{oldStarted=resolve;});
    const oldDone = new Promise(resolve=>{oldFinished=resolve;});
    await page.route('**/api/model/discover',async route=>{
      const response=await route.fetch();oldStarted();await oldRelease;
      await route.fulfill({response});oldFinished();
    });
    const oldResponse=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');
    await oldBegan;
    await page.selectOption('#model-provider','gapgpt');
    assert.equal(await page.inputValue('#model-form [name=api_key]'),'');
    releaseOld();await oldDone;
    const late=await oldResponse;
    assert((await late.json()).models.some(model=>model.id==='local/arena-test'));
    await page.waitForTimeout(200);
    assert.equal(await page.locator('#model-discovered option[value="local/arena-test"]').count(),0);
    await page.unroute('**/api/model/discover');
    await page.check('#model-free-only');
    await page.selectOption('#model-provider','arena');
    assert.equal(await page.isChecked('#model-free-only'),false);
    await page.fill('#model-url',localUrl);
    await page.fill('#model-form [name=api_key]','will-be-cleared');
    await page.fill('#model-url',localUrl+'/changed');
    assert.equal(await page.inputValue('#model-form [name=api_key]'),'');
    await page.locator('#model-url').pressSequentially('x');
    assert((await page.locator('#model-discovery-status').innerText()).includes('کلید واردشده برای جلوگیری از ارسال اشتباه پاک شد'));
    await page.fill('#model-url',localUrl);
    // A malformed pasted token fails locally, without an HTTP request or echo.
    await page.fill('#model-form [name=api_key]','local invalid key');
    const priorRequests=observed.length;
    let discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');assert.equal((await discovered).status(),400);
    await page.waitForFunction(()=>document.querySelector('#model-discovery-status')?.textContent.includes('کلید API نامعتبر است'));
    assert.equal(observed.length,priorRequests);
    assert(!(await page.locator('#model-discovery-status').innerText()).includes('local invalid key'));
    // Authentication errors should be actionable and not reveal a key.
    await page.fill('#model-form [name=api_key]','local-rejected-key');
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');
    const rejection=await discovered;
    assert.equal(rejection.status(),502);
    assert.equal((await rejection.json()).upstream_status,401);
    await page.waitForFunction(()=>document.querySelector('#model-discovery-status')?.textContent.includes('کلید API پذیرفته نشد'));
    const rejectionText=await page.locator('#model-discovery-status').innerText();
    assert(rejectionText.includes('HTTP 401')&&rejectionText.includes('upstream_http/401')&&rejectionText.includes('پاسخ محلی راوینکاست'));
    assert(!(rejectionText.includes('local-rejected-key')));
    assert(await page.locator('#model-discovery-status').evaluate(el=>el.classList.contains('discovery-error')));
    await page.fill('#model-form [name=api_key]','local-upstream-error');
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');
    assert.equal((await discovered).status(),502);
    await page.waitForFunction(()=>document.querySelector('#model-discovery-status')?.textContent.includes('upstream_http/502'));
    assert(!(await page.locator('#model-discovery-status').innerText()).includes('local-upstream-error'));
    await page.fill('#model-form [name=api_key]','local-arena-test-key');
    // Neither the selected provider nor the key has been saved yet.
    let shared=await (await page.request.get(base+'/api/model/shared',{headers})).json();
    assert.equal(shared.effective.provider,'mock');assert.equal(shared.has_shared_key,false);
    assert.equal(await page.locator('#model-form [name=apply_to_all]').isChecked(),true, 'shared scope is the default on a fresh installation');
    await page.check('#model-free-only');
    discovered = page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');
    assert.equal((await discovered).status(),200);
    await page.waitForFunction(()=>document.querySelector('#model-discovered option')?.textContent.includes('یک مدل انتخاب کنید'));
    assert((await page.locator('#model-discovery-status').innerText()).includes('فقط فهرست رسمی OpenRouter'));
    assert.equal(await page.locator('#model-discovered option[value="local/arena-test"]').count(),0);
    await page.uncheck('#model-free-only');
    discovered = page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');
    assert.equal((await discovered).status(),200);
    await page.waitForSelector('#model-discovered option[value="local/arena-test"]',{state:'attached'});
    shared=await (await page.request.get(base+'/api/model/shared',{headers})).json();
    assert.equal(shared.effective.provider,'mock');assert.equal(shared.has_shared_key,false);
    assert.equal(await page.inputValue('#model-form [name=api_key]'),'local-arena-test-key');
    await page.selectOption('#model-discovered','local/arena-test');
    let saved = page.waitForResponse(r=>r.url().endsWith('/api/model/shared')&&r.request().method()==='PUT');
    await page.click('#model-form button[type=submit]');
    assert.equal((await saved).status(),200);
    await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    assert.equal((await (await page.request.get(base+'/api/model/shared',{headers})).json()).configured.network_route,'direct');
    assert.equal(await page.inputValue('#model-form [name=network_mode]'),'direct');
    const tested = page.waitForResponse(r=>r.url().endsWith('/api/model/test')&&r.request().method()==='POST');
    await page.click('#test-model');
    const testResult = await (await tested).json();
    assert(testResult.ok && testResult.provider === 'arena' && testResult.model === 'local/arena-test' && !testResult.simulated);
    await page.waitForFunction(()=>document.querySelector('#model-test-result')?.textContent.includes('اتصال مدل موفق بود'));
    assert(observed.some(r=>r.method==='GET'&&r.path==='/v1/models'&&r.auth==='Bearer local-arena-test-key'));
    assert(observed.some(r=>r.method==='POST'&&r.path==='/v1/chat/completions'&&r.model==='local/arena-test'&&r.auth==='Bearer local-arena-test-key'));

    // TokenRouter's named preset, before saving and without a model name. All
    // actual requests go to this disposable stub, not a real account/service.
    await page.selectOption('#model-provider','tokenrouter-com');
    assert.equal(await page.inputValue('#model-url'),'https://api.tokenrouter.com/v1');
    assert.equal(await page.inputValue('#model-name'),'');
    assert(await page.evaluate(()=>!!(document.querySelector('#discover-models').compareDocumentPosition(document.querySelector('#model-name'))&Node.DOCUMENT_POSITION_FOLLOWING)));
    await page.fill('#model-url',localUrl);
    await page.fill('#model-form [name=api_key]','  Bearer local-tokenrouter-key  ');
    await page.route('**/api/model/discover',route=>route.fulfill({status:502,contentType:'application/json',
      body:JSON.stringify({detail:'Model list request timed out',code:'timeout',phase:'connect',upstream_status:null,
        diagnostics:{peer:'destination',dns_probe:{scope:'destination',result:'ok',families:['ipv4','local-tokenrouter-key']},
          tcp:'timeout',proxy:'not_used',tls:'not_reached',http:'not_reached',failure_reason:'unknown',trace_observed:true,
          elapsed_ms:25000,windows_proxy:{platform:'windows',available:true,pac_configured:true,auto_detect:true,manual_proxy:false},
          malicious_extra:'local-tokenrouter-key'}})}));
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');assert.equal((await discovered).status(),502);
    await page.waitForFunction(()=>document.querySelector('#model-discovery-status')?.textContent.includes('timeout/connect'));
    assert((await page.locator('#model-discovery-status').innerText()).includes('بررسی اتصال بدون کلید'));
    assert(await page.locator('#model-form .model-network').evaluate(el=>el.open));
    await page.waitForFunction(()=>document.querySelector('#model-form [data-network-status]')?.textContent.includes('timeout/connect'));
    const networkText=await page.locator('#model-form [data-network-status]').innerText();
    assert(networkText.includes('DNS و TCP')&&networkText.includes('PAC/WPAD')&&networkText.includes('نمی‌توان'));
    networkReportText=await page.inputValue('#model-form [data-network-report]');networkReport=JSON.parse(networkReportText);
    assert.equal(networkReport.source,'model_discovery');assert.equal(networkReport.diagnostics.tcp,'timeout');
    assert.deepEqual(networkReport.diagnostics.dns_probe.families,['ipv4']);
    assert(!networkReportText.includes('local-tokenrouter-key')&&!networkReportText.includes('malicious_extra'));
    await page.unroute('**/api/model/discover');
    // Real loopback refusal through the application produces a report of the
    // actual credentialed request; neither the URL nor synthetic key appears.
    const unused=net.createServer();await new Promise(resolve=>unused.listen(0,'127.0.0.1',resolve));
    const closedPort=unused.address().port;await new Promise(resolve=>unused.close(resolve));
    await page.fill('#model-url',`http://127.0.0.1:${closedPort}/v1`);
    await page.fill('#model-form [name=api_key]','local-refusal-key');
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');assert.equal((await discovered).status(),502);
    await page.waitForFunction(()=>{try{return JSON.parse(document.querySelector('#model-form [data-network-report]').value).source==='model_discovery';}catch{return false;}});
    networkReportText=await page.inputValue('#model-form [data-network-report]');networkReport=JSON.parse(networkReportText);
    assert.equal(networkReport.source,'model_discovery');assert.equal(networkReport.diagnostics.failure_reason,'connection_refused');
    assert((await page.locator('#model-form [data-network-status]').innerText()).includes('رد شده است'));
    assert(!networkReportText.includes('local-refusal-key')&&!networkReportText.includes('127.0.0.1'));
    await page.fill('#model-url',localUrl);await page.fill('#model-form [name=api_key]','  Bearer local-tokenrouter-key  ');
    // A slow, older discovery error must not replace a newer keyless report.
    let slowStarted;const slowBegan=new Promise(resolve=>{slowStarted=resolve;});
    const slowRelease=new Promise(resolve=>{releaseOld=resolve;});
    await page.route('**/api/model/discover',async route=>{
      slowStarted();await slowRelease;
      await route.fulfill({status:502,contentType:'application/json',body:JSON.stringify({detail:'timed out',code:'timeout',phase:'connect',
        diagnostics:{peer:'destination',tcp:'timeout',trace_observed:true}})});
    });
    const slowResponse=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');await slowBegan;
    check=page.waitForResponse(r=>r.url().endsWith('/api/model/connection-check')&&r.request().method()==='POST');
    await page.click('#model-form [data-network-check]');assert.equal((await check).status(),200);
    await page.waitForFunction(()=>{try{return JSON.parse(document.querySelector('#model-form [data-network-report]').value).source==='keyless_check';}catch{return false;}});
    releaseOld();await slowResponse;await page.waitForTimeout(100);
    assert.equal(JSON.parse(await page.inputValue('#model-form [data-network-report]')).source,'keyless_check');
    await page.unroute('**/api/model/discover');
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');
    const tokenrouterPreview=await discovered;
    assert.equal(tokenrouterPreview.status(),200);
    const previewBody=tokenrouterPreview.request().postDataJSON();
    assert.equal(previewBody.provider,'tokenrouter-com');assert(!('model' in previewBody));
    assert.equal((await (await page.request.get(base+'/api/model/shared',{headers})).json()).effective.provider,'arena');
    await page.waitForSelector('#model-discovered option[value="local/tokenrouter-test"]',{state:'attached'});
    assert.equal(await page.inputValue('#model-name'),'');
    await page.selectOption('#model-discovered','local/tokenrouter-test');
    assert.equal(await page.inputValue('#model-name'),'local/tokenrouter-test');
    // A changed key invalidates a choice made against the previous listing.
    await page.fill('#model-form [name=api_key]','different-key');
    assert.equal(await page.inputValue('#model-name'),'');
    assert.equal(await page.locator('#model-discovered option[value="local/tokenrouter-test"]').count(),0);
    await page.fill('#model-form [name=api_key]','  Bearer local-tokenrouter-key  ');
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#discover-models');assert.equal((await discovered).status(),200);
    await page.waitForSelector('#model-discovered option[value="local/tokenrouter-test"]',{state:'attached'});
    await page.selectOption('#model-discovered','local/tokenrouter-test');
    saved=page.waitForResponse(r=>r.url().endsWith('/api/model/shared')&&r.request().method()==='PUT');
    await page.click('#model-form button[type=submit]');assert.equal((await saved).status(),200);
    await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    const tokenrouterTest=page.waitForResponse(r=>r.url().endsWith('/api/model/test')&&r.request().method()==='POST');
    await page.click('#test-model');
    const tokenrouterResult=await (await tokenrouterTest).json();
    assert(tokenrouterResult.ok&&tokenrouterResult.provider==='tokenrouter-com'&&tokenrouterResult.model==='local/tokenrouter-test');
    assert(observed.some(r=>r.method==='GET'&&r.path==='/v1/models'&&r.auth==='Bearer local-tokenrouter-key'));
    assert(observed.some(r=>r.method==='POST'&&r.path==='/v1/chat/completions'&&r.model==='local/tokenrouter-test'&&r.auth==='Bearer local-tokenrouter-key'));
    // Saving the shared model really applies it to everyone, with old member
    // settings preserved but clearly disabled. No model call occurs on save.
    assert.equal((await (await page.request.get(base+'/api/model/shared',{headers})).json()).shared_model_for_all,true);
    await page.click('[data-view=agents]');
    await page.waitForSelector('[data-agent="researcher"]');await page.click('[data-agent="researcher"]');
    await page.waitForSelector('#dialog[open] #agent-discover');
    assert.equal(await page.locator('#agent-form select[name=provider]').isDisabled(),true);
    const effectiveText=await page.locator('#dialog').innerText();
    assert(effectiveText.includes('مدل مؤثر این عضو')&&effectiveText.includes('local/tokenrouter-test'));
    assert(effectiveText.includes('تنظیمات اختصاصی قبلی حفظ شده‌اند'));
    await page.click('#dialog [data-close-dialog]');
    // Advanced member-specific mode must be an explicit founder choice.
    await page.click('[data-view=models]');
    await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    await page.uncheck('#model-form [name=apply_to_all]');
    saved=page.waitForResponse(r=>r.url().endsWith('/api/model/shared')&&r.request().method()==='PUT');
    await page.click('#model-form button[type=submit]');assert.equal((await saved).status(),200);
    await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    assert.equal((await (await page.request.get(base+'/api/model/shared',{headers})).json()).shared_model_for_all,false);
    // Inheritance uses the saved shared destination and key, also before an
    // agent-specific model is saved.
    await page.click('[data-view=agents]');
    await page.waitForSelector('[data-agent="researcher"]');await page.click('[data-agent="researcher"]');
    await page.waitForSelector('#dialog[open] #agent-discover');
    assert.equal(await page.inputValue('#agent-form select[name=provider]'),'inherit');
    assert.equal(await page.inputValue('#agent-form [name=network_mode]'),'inherit');
    await page.click('#agent-form .model-network summary');
    check=page.waitForResponse(r=>r.url().endsWith('/api/model/connection-check')&&r.request().method()==='POST');
    await page.click('#agent-form [data-network-check]');
    assert.equal((await check).status(),200);assert.equal(observed.at(-1).auth,'');
    await page.waitForFunction(()=>document.querySelector('#agent-form [data-network-status]')?.textContent.includes('HTTP 200'));
    // An inherited blank URL cannot be guessed for the browser comparison.
    await page.click('#agent-form [data-browser-check]');
    assert((await page.locator('#agent-form [data-network-status]').innerText()).includes('نشانی پایهٔ همین حساب را صریح'));
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#agent-discover');assert.equal((await discovered).status(),200);
    await page.waitForSelector('#agent-discovered option[value="local/tokenrouter-test"]',{state:'attached'});
    await page.selectOption('#agent-discovered','local/tokenrouter-test');
    let inheritedSave=page.waitForResponse(r=>r.url().endsWith('/api/agents/researcher/settings')&&r.request().method()==='PATCH');
    await page.click('#agent-form button[type=submit]');assert.equal((await inheritedSave).status(),200);
    await page.waitForSelector('#dialog[open]',{state:'hidden'});
    const inheritedTest=await (await page.request.post(base+'/api/model/test',{headers,data:{agent_id:'researcher'}})).json();
    assert(inheritedTest.ok&&inheritedTest.provider==='tokenrouter-com'&&inheritedTest.model==='local/tokenrouter-test');
    assert(observed.some(r=>r.method==='POST'&&r.auth==='Bearer local-tokenrouter-key'&&r.model==='local/tokenrouter-test'));
    assert.equal((await page.request.patch(base+'/api/agents/researcher/settings',{headers,data:{provider:'inherit',model:'inherit',base_url:null,clear_api_key:true}})).status(),200);

    // The local request also exercises the body-byte meter, not an internet
    // bill. Restore mock before creating any project.
    let result = await page.request.put(base+'/api/model/shared', {headers, data:{provider:'mock',model:'company-mock-1',clear_api_key:true,apply_to_all:false}});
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
    await page.locator('#resource-form details summary').filter({hasText:'بودجهٔ توکن گفتگو و آزمون مستقیم'}).click();
    assert((await page.locator('#resource-direct-defaults').innerText()).includes('آزمون مجدد'));
    await page.fill('#resource-form [name=direct_max_tokens]', '45000');
    await page.locator('#resource-form details summary').filter({hasText:'بودجهٔ پیش‌فرض پروژه‌های جدید'}).click();
    await page.fill('#resource-form [name=project_max_turns]', '30');
    const savedLimits=page.waitForResponse(r=>r.url().endsWith('/api/resources/limits')&&r.request().method()==='PUT');
    await page.click('#resource-form button[type=submit]');
    const limits=await (await savedLimits).json();
    assert.equal(limits.limits.cpu_percent,97);assert.equal(limits.limits.memory_mib,4096);
    assert.equal(limits.limits.hard_enabled,false);assert.equal(limits.project_budget_defaults.max_turns,30);
    assert.equal(limits.limits.direct_max_tokens,45000);assert.equal(limits.direct_budget_tokens.readiness,45000);
    await page.waitForFunction(()=>document.querySelector('#resource-save-status')?.textContent.includes('ذخیره شد'));
    await page.fill('#resource-form [name=cpu_percent]', '85');
    await page.waitForTimeout(3400);
    assert.equal(await page.inputValue('#resource-form [name=cpu_percent]'), '85', 'live polling must not overwrite edits');
    const resavedLimits=page.waitForResponse(r=>r.url().endsWith('/api/resources/limits')&&r.request().method()==='PUT');
    await page.click('#resource-form button[type=submit]');
    assert.equal((await (await resavedLimits).json()).limits.direct_max_tokens,45000, 'saving another resource setting must preserve the direct budget');
    assert.equal((await page.request.put(base+'/api/resources/limits',{headers,data:{}})).status(),200);
    await page.click('#refresh-usage');

    await page.click('[data-view=agents]');
    await page.waitForSelector('#organization-chart .org-group', {state:'attached'});
    await page.locator('.org-panel summary').click();
    assert((await page.locator('#organization-chart').innerText()).includes('گزارش به'));
    await page.click('[data-agent="researcher"]');
    await page.waitForSelector('#dialog[open] .readiness-section');
    await page.selectOption('#agent-form select[name=provider]','arena');
    assert.equal(await page.inputValue('#agent-form input[name=base_url]'),'https://api.arena.ai/v1');
    assert.equal(await page.inputValue('#agent-form input[name=model]'),'coding-router-preview');
    await page.fill('#agent-form input[name=base_url]',localUrl);
    await page.fill('#agent-form input[name=api_key]','local-agent-test-key');
    async function saveAndReopenAgent(){
      const savedAgent=page.waitForResponse(r=>r.url().endsWith('/api/agents/researcher/settings')&&r.request().method()==='PATCH');
      await page.click('#agent-form button[type=submit]');
      assert.equal((await savedAgent).status(),200);
      await page.waitForSelector('#dialog[open]',{state:'hidden'});
      await page.click('[data-agent="researcher"]');
      await page.waitForSelector('#dialog[open] #agent-discover');
    }
    // The agent has not been saved either: its form key is used only for the lookup.
    discovered = page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#agent-discover');
    assert.equal((await discovered).status(),200);
    await page.waitForSelector('#agent-discovered option[value="local/arena-test"]',{state:'attached'});
    const beforeAgent=await (await page.request.get(base+'/api/agents/researcher',{headers})).json();
    assert.equal(beforeAgent.agent.model.provider,'inherit');assert.equal(beforeAgent.agent.model.api_key_ref,null);
    assert.equal(await page.inputValue('#agent-form input[name=api_key]'),'local-agent-test-key');
    await page.selectOption('#agent-discovered','local/arena-test');
    await saveAndReopenAgent();
    const agentTested=page.waitForResponse(r=>r.url().endsWith('/api/model/test')&&r.request().method()==='POST');
    await page.click('#dialog [data-test-agent="researcher"]');
    const agentTestResult=await (await agentTested).json();
    assert(agentTestResult.ok && agentTestResult.provider==='arena' && agentTestResult.model==='local/arena-test');
    await page.waitForFunction(()=>document.querySelector('#agent-test-result')?.textContent.includes('اتصال مدل موفق بود'));
    assert(observed.some(r=>r.method==='GET'&&r.path==='/v1/models'&&r.auth==='Bearer local-agent-test-key'));
    assert(observed.some(r=>r.method==='POST'&&r.path==='/v1/chat/completions'&&r.model==='local/arena-test'&&r.auth==='Bearer local-agent-test-key'));
    // Independent TokenRouter agent: switching domains discards a typed key;
    // a new key discovers, saves and tests without entering any model name.
    await page.fill('#agent-form input[name=api_key]','discard-on-switch');
    await page.selectOption('#agent-form select[name=provider]','tokenrouter-me');
    assert.equal(await page.inputValue('#agent-form input[name=api_key]'),'');
    assert.equal(await page.inputValue('#agent-form input[name=base_url]'),'https://tokenrouter.me/v1');
    assert.equal(await page.inputValue('#agent-form input[name=model]'),'');
    await page.fill('#agent-form input[name=base_url]',localUrl);
    await page.fill('#agent-form input[name=api_key]','  Bearer local-agent-router-key  ');
    discovered=page.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await page.click('#agent-discover');assert.equal((await discovered).status(),200);
    await page.waitForSelector('#agent-discovered option[value="local/tokenrouter-test"]',{state:'attached'});
    await page.selectOption('#agent-discovered','local/tokenrouter-test');
    await saveAndReopenAgent();
    const routerAgentTest=page.waitForResponse(r=>r.url().endsWith('/api/model/test')&&r.request().method()==='POST');
    await page.click('#dialog [data-test-agent="researcher"]');
    const routerAgentResult=await (await routerAgentTest).json();
    assert(routerAgentResult.ok&&routerAgentResult.provider==='tokenrouter-me'&&routerAgentResult.model==='local/tokenrouter-test');
    assert(observed.some(r=>r.method==='GET'&&r.path==='/v1/models'&&r.auth==='Bearer local-agent-router-key'));
    assert(observed.some(r=>r.method==='POST'&&r.path==='/v1/chat/completions'&&r.model==='local/tokenrouter-test'&&r.auth==='Bearer local-agent-router-key'));
    // Restore the simulated provider and delete the temporary agent key before readiness.
    await page.selectOption('#agent-form select[name=provider]','inherit');
    await page.check('#agent-form input[name=clear_api_key]');
    await saveAndReopenAgent();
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
    await mobile.click('#mobile-menu');await mobile.click('[data-view=models]');
    await mobile.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    await mobile.selectOption('#model-provider','tokenrouter-com');assert.equal(await mobile.inputValue('#model-name'),'');
    await mobile.fill('#model-url',localUrl);await mobile.fill('#model-form [name=api_key]','mobile-local-key');
    const mobileDiscovery=mobile.waitForResponse(r=>r.url().endsWith('/api/model/discover')&&r.request().method()==='POST');
    await mobile.click('#discover-models');assert.equal((await mobileDiscovery).status(),200);
    await mobile.waitForSelector('#model-discovered option[value="local/tokenrouter-test"]',{state:'attached'});
    await mobile.selectOption('#model-discovered','local/tokenrouter-test');
    assert.equal(await mobile.inputValue('#model-name'),'local/tokenrouter-test');
    assert(observed.some(r=>r.method==='GET'&&r.auth==='Bearer mobile-local-key'));
    await mobile.click('#model-form .model-network summary');
    const mobileCheck=mobile.waitForResponse(r=>r.url().endsWith('/api/model/connection-check')&&r.request().method()==='POST');
    await mobile.click('#model-form [data-network-check]');assert.equal((await mobileCheck).status(),200);
    await mobile.waitForFunction(()=>document.querySelector('#model-form [data-network-status]')?.textContent.includes('HTTP 200'));
    assert.equal(JSON.parse(await mobile.inputValue('#model-form [data-network-report]')).source,'keyless_check');
    assert.equal(await mobile.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'mobile model view overflow');
    assert.deepEqual(errors, []);
    await mobile.close();
    console.log('PASS: Arena and TokenRouter discovery/connection via local stub; inheritance, mock readiness, resource controls and desktop/mobile UI.');
  } finally {
    if (releaseOld) releaseOld();
    if (browser) await browser.close();
    await new Promise(resolve => stub.close(resolve));
  }
})().catch(error => { console.error(error.stack); process.exitCode=1; });
