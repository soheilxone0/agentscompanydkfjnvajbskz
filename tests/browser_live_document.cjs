/* Disposable mock-console UI regression. Activity payloads are synthetic: this
 * verifies display/animation only; Python tests cover actual tracker behavior. */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Use a disposable mock console with COMPANY_FOUNDER_TOKEN');
const headers = {'X-Founder-Token': token};

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||undefined,
    args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
  page.on('pageerror',err=>errors.push(String(err)));
  try{
    const cfg=await (await page.request.get(base+'/api/config')).json();
    assert.equal(cfg.simulated,true,'Use only the disposable mock console');
    const created=await page.request.post(base+'/api/projects',{headers,data:{name:'Live UI fixture',goal:'A synthetic activity display test',run:false}});
    assert.equal(created.status(),200);const id=(await created.json()).project.project_id;
    const statuses=['planning','running','review','awaiting_approval','completed','cancelled','failed','draft'];
    let active=true;
    const hostile='<img src=x onerror="window.liveXss=1">';
    await page.route('**/api/activity*',route=>route.fulfill({json:{sampled_at:Date.now()/1000,
      active:active?[{agent_id:'ceo',project_id:id,kind:'document_study',started_at:Date.now()/1000-10}]:[],
      projects:statuses.map((status,index)=>({project_id:index===0?id:`${id}-${index}`,
        name:index===0?`Project ${hostile}`:`Project ${status}`,status,running:status==='planning'||status==='running',
        phase:index===0?'studying':'',stop_reason:status==='failed'?'Synthetic failure':'',
        study:index===0?{status:'running',cursor:13,total_chunks:147,batches:2}:null,synthesis:{}}))}}));
    await page.goto(base+'/',{waitUntil:'domcontentloaded'});
    await page.fill('#login-form input[name=token]',token);await page.click('#login-form button[type=submit]');
    await page.waitForSelector('#dashboard-live .live-person');
    let card=await page.locator('#dashboard-live').innerText();
    assert(card.includes('مطالعهٔ متن سند')&&card.includes('درخواست مدل فعال'));
    assert(card.includes('تکمیل‌شده')&&card.includes('لغوشده')&&card.includes('نیازمند بررسی'));
    assert.equal(await page.locator('#dashboard-live .live-project').count(),statuses.length);
    assert.equal(await page.locator('#dashboard-live .live-project .live-orbit').count(),statuses.length,
      'every persisted status has its own animated indicator');
    assert.equal(await page.locator('#dashboard-live progress').getAttribute('value'),'13');
    assert.equal(await page.locator('#dashboard-live progress').getAttribute('max'),'147');
    assert.equal(await page.locator('#dashboard-live img').count(),0,'untrusted project names are escaped');
    assert.equal(await page.evaluate(()=>window.liveXss),undefined);
    assert.equal(await page.locator('#dashboard-live .live-project.orbit-error .live-orbit').first()
      .evaluate(el=>getComputedStyle(el).animationName),'live-pulse');
    await page.click(`#dashboard-live [data-room="${id}"]`);
    await page.waitForSelector('#view-workspace.active');
    await page.waitForSelector('#workspace-live .live-person');
    assert.equal(await page.locator('#workspace-live progress').getAttribute('value'),'13');
    await page.setViewportSize({width:390,height:844});
    const size=await page.evaluate(()=>({doc:document.documentElement.scrollWidth,viewport:innerWidth,
      pane:document.querySelector('#workspace-live').clientWidth,scroll:document.querySelector('#workspace-live').scrollWidth}));
    assert(size.doc<=size.viewport+1&&size.scroll<=size.pane+1,JSON.stringify(size));
    assert.deepEqual(errors,[]);
    console.log('Actual-call indicator, all project statuses animated, progress, safe rendering, mobile layout: passed');
  }finally{await browser.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
