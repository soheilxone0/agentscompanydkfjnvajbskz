/* Optional destructive browser check for an isolated mock server only.
 * Uses a fake Blender executable; no real application is installed/run.
 * Set COMPANY_UI_URL, COMPANY_FOUNDER_TOKEN, FAKE_BLENDER_PATH and CHROMIUM_PATH.
 * Requires playwright-core; do not run against production data.
 */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8097';
const token = process.env.COMPANY_FOUNDER_TOKEN, fake = process.env.FAKE_BLENDER_PATH;
if (!token || !fake) throw new Error('Use an isolated mock server and provide token + fake executable');
const headers = {'X-Founder-Token': token};

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_PATH || undefined,
    args:['--no-sandbox','--disable-dev-shm-usage']});
  const page = await browser.newPage({viewport:{width:1440,height:900},acceptDownloads:true}), errors=[];
  page.on('pageerror', e=>errors.push(String(e)));
  page.on('dialog', d=>d.accept());
  try {
    const cfg = await page.request.get(base+'/api/config');
    assert.equal((await cfg.json()).simulated, true);
    const native = await page.request.get(base+'/api/native-apps',{headers});
    assert.equal((await native.json()).enabled, true);
    const created = await page.request.post(base+'/api/projects',{headers,data:{goal:'A disposable 3D test project',team:['developer'],run:false}});
    assert.equal(created.status(),200);
    const project = (await created.json()).project.project_id;
    await page.goto(base+'/',{waitUntil:'domcontentloaded'});
    await page.fill('#login-form input[name=token]',token);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');
    assert((await page.locator('body').innerText()).includes('RAVINQA'));
    assert(!(await page.locator('body').innerText()).includes('OpenAgents'));
    assert.equal(await page.title(),'راوینکا | تیمی برای ساختن');
    await page.click('[data-view=models]');
    await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    for (const name of ['arena','gapgpt','kaya','tokenrouter-com','tokenrouter-me','openrouter'])
      assert(await page.locator(`#model-provider option[value="${name}"]`).count());
    await page.selectOption('#model-provider','gapgpt');
    assert.equal(await page.inputValue('#model-url'),'https://api.gapgpt.app/v1');
    await page.route('**/api/model/discover',route=>route.fulfill({status:200,json:{models:[
      {id:'vendor/sample:free',name:'<img src=x onerror=window.bad=1>',free_listed:true}],truncated:false,has_more:false}}));
    await page.check('#model-free-only');
    await page.click('#discover-models');
    await page.waitForSelector('#model-discovered option[value="vendor/sample:free"]',{state:'attached'});
    await page.selectOption('#model-discovered','vendor/sample:free');
    assert.equal(await page.inputValue('#model-name'),'vendor/sample:free');
    assert.equal(await page.evaluate(()=>window.bad),undefined);
    const guidePopup=page.waitForEvent('popup');
    await page.click('a[href="/static/guide.html"]');
    const guide=await guidePopup;
    await guide.waitForLoadState('domcontentloaded');
    assert((await guide.locator('body').innerText()).includes('GB10'));
    assert(!(await guide.locator('body').innerText()).includes('OpenAgents'));
    assert((await guide.locator('body').innerText()).includes('OPENAGENTS_ENABLED=false'));
    assert((await guide.locator('body').innerText()).includes('https://api.arena.ai/v1'));
    await guide.close();
    await page.click('[data-view=agents]');
    await page.waitForSelector('[data-agent=developer]');
    await page.click('[data-agent=developer]');
    await page.waitForSelector('#dialog[open] #agent-discover');
    await page.click('#agent-discover');
    await page.waitForSelector('#agent-discovered option[value="vendor/sample:free"]',{state:'attached'});
    await page.selectOption('#agent-discovered','vendor/sample:free');
    assert.equal(await page.inputValue('#agent-form input[name=model]'),'vendor/sample:free');
    await page.click('[data-agent-tools=developer]');
    await page.waitForSelector('#view-integrations.active .native-card');
    assert.equal(await page.inputValue('#github-agent'),'developer');

    await page.route('**/api/tools/github/search',route=>route.fulfill({status:200,json:{since:'2025-11-27',incomplete:false,results:[]}}));
    await page.fill('#github-query','no results');
    await page.click('#github-form button[type=submit]');
    await page.getByText('نتیجه‌ای نبود؛ عبارت دیگری، ترجیحاً انگلیسی، امتحان کنید.').waitFor();
    await page.unroute('**/api/tools/github/search');
    await page.route('**/api/tools/github/search',route=>route.fulfill({status:200,json:{since:'2025-11-27',incomplete:false,results:[
      {repo:'owner/tool',url:'https://github.com/owner/tool',description:'<img src=x onerror="window.bad=2">',stars:42,pushed_at:'2026-11-20',license:'MIT'}]}}));
    await page.route('**/api/tools/github/inspect',route=>route.fulfill({status:200,json:{simulated:true,assessment:'<script>window.bad=3</script>',risks:['unsafe'],repository:{readme_excerpt:'<img src=x onerror=window.bad=4>',readme_truncated:true}}}));
    await page.fill('#github-query','blender 3d');
    await page.click('#github-form button[type=submit]');
    await page.waitForSelector('[data-github-inspect="owner/tool"]');
    assert.equal(await page.locator('#github-results img').count(),0);
    await page.click('[data-github-inspect="owner/tool"]');
    await page.waitForSelector('.github-analysis');
    assert((await page.locator('.github-analysis').innerText()).includes('آزمایشی'));
    assert.equal(await page.locator('.github-analysis script, .github-analysis img').count(),0);
    assert.equal(await page.evaluate(()=>window.bad),undefined);

    await page.click('[data-native-config=blender]');
    await page.fill('#native-settings-form input[name=path]',fake);
    await page.check('#native-settings-form input[name=allowed][value=developer]');
    await page.click('#native-settings-form button[type=submit]');
    await page.waitForSelector('#dialog[open]',{state:'hidden'});
    await page.waitForFunction(()=>[...document.querySelectorAll('#native-scene-agent option')].some(o=>o.value==='developer'));
    await page.selectOption('#native-scene-agent','developer');
    await page.selectOption('#native-scene-project',project);
    await page.fill('#native-scene-brief','A purple cube');
    await page.click('#native-prepare');
    await page.waitForSelector('#native-scene-preview [data-run-native]');
    assert((await page.locator('#native-scene-preview').innerText()).includes('آزمایشی'));
    const jobId=await page.getAttribute('#native-scene-preview [data-run-native]','data-run-native');
    await page.click(`#native-job-list [data-preview-native="${jobId}"]`);
    assert((await page.locator('#native-scene-preview').innerText()).includes('آزمایشی'));
    assert((await page.locator('#native-scene-preview').innerText()).includes(project));
    await page.click('#native-scene-preview [data-run-native]');
    const jobCard=page.locator('#native-job-list .stack-item').filter({hasText:project});
    await jobCard.getByText('انجام شد').waitFor({timeout:15000});
    const downloadPromise=page.waitForEvent('download');
    await jobCard.locator('[data-native-file="scene.blend"]').click();
    const download=await downloadPromise;
    assert.equal(download.suggestedFilename(),'scene.blend');
    await page.click('[data-view=network]');
    await page.waitForSelector('#view-network.active');
    assert(!(await page.locator('body').innerText()).includes('OpenAgents'));
    assert.deepEqual(errors,[]);
    console.log('Brand, provider presets/discovery, GitHub research/XSS and fake native job/download: passed');

    const mobile=await browser.newPage({viewport:{width:390,height:844}});mobile.on('pageerror',e=>errors.push(String(e)));
    await mobile.goto(base+'/',{waitUntil:'domcontentloaded'});
    await mobile.fill('#login-form input[name=token]',token);await mobile.click('#login-form button[type=submit]');
    await mobile.waitForSelector('.metric');await mobile.click('#mobile-menu');await mobile.click('[data-view=integrations]');
    await mobile.waitForSelector('#view-integrations.active .native-card');
    assert.equal(await mobile.locator('#sidebar').evaluate(el=>el.classList.contains('open')),false);
    assert.equal(await mobile.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth),false,'tool view overflows on mobile');
    await mobile.screenshot({path:'/tmp/ravinqa-mobile-tools.png',fullPage:true});
    await mobile.goto(base+'/static/guide.html',{waitUntil:'domcontentloaded'});
    assert.equal(await mobile.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth),false,'guide overflows on mobile');
    await mobile.screenshot({path:'/tmp/ravinqa-mobile-guide.png',fullPage:true});
    assert.deepEqual(errors,[]);await mobile.close();
    console.log('Mobile tools/guide views and browser errors: passed');
  } finally {await browser.close();}
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
