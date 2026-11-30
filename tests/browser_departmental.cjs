/* Destructive UI regression for an isolated MOCK preview only. */
'use strict';
const assert=require('node:assert/strict');
const {chromium}=require('playwright-core');
const base=process.env.COMPANY_UI_URL||'http://127.0.0.1:8088';
const token=process.env.COMPANY_FOUNDER_TOKEN;
if(!token)throw new Error('Set COMPANY_FOUNDER_TOKEN for a disposable mock console');
const headers={'X-Founder-Token':token};
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||undefined,args:['--no-sandbox','--disable-dev-shm-usage']});
 const page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
 page.on('pageerror',e=>errors.push(String(e)));page.on('dialog',d=>d.accept());
 try{
  const config=await(await page.request.get(base+'/api/config')).json();assert.equal(config.simulated,true);
  await page.goto(base+'/');await page.fill('#login-form input[name=token]',token);await page.click('#login-form button[type=submit]');await page.waitForSelector('.metric');
  await page.click('[data-view=company]');
  await page.locator('#ceo-document-form input[type=file]').setInputFiles({name:'school.txt',mimeType:'text/plain',buffer:Buffer.from('برای مدرسه یک پروپوزال مدیریت و تولید محتوا با منابع روشن تهیه کن.')});
  const submitted=page.waitForResponse(r=>r.url().endsWith('/api/ceo/document')&&r.request().method()==='POST');
  await page.click('#ceo-document-submit');const response=await submitted;assert.equal(response.status(),200);const body=await response.json(),pid=body.project.project_id;
  assert.equal(body.project.metadata.workflow_mode,'departmental');assert.equal(body.execution_mode,'local');
  let report;for(let n=0;n<300;n++){report=await(await page.request.get(`${base}/api/projects/${pid}/report`,{headers})).json();if(!['planning','running','draft'].includes(report.project.status))break;await sleep(100);}
  const stages=report.project.metadata.departmental.stages;assert.equal(report.project.status,'completed',report.project.stop_reason);assert.equal(stages[0].kind,'strategy');assert.equal(stages[1].kind,'research');assert.equal(stages.at(-1).kind,'content');
  assert(stages.every(s=>s.status==='approved'&&s.approved_artifact_id));
  await page.waitForSelector('#view-workspace.active');await page.waitForSelector(`[data-unit-room="${stages[1].room_id}"]`);await page.click(`[data-unit-room="${stages[1].room_id}"]`);
  await page.waitForFunction(()=>document.querySelector('#room-title').textContent.includes('Research'));
  assert((await page.locator('#room-meta').innerText()).includes(stages[1].manager));
  await page.waitForSelector('[data-stage-output]');await page.click('[data-stage-output]');await page.waitForSelector('#dialog[open] .report-text');assert((await page.locator('#dialog .report-text').innerText()).length>50);await page.click('#dialog [data-close-dialog]');
  await page.fill('#composer-input','@researcher لطفاً دربارهٔ پژوهش توضیح بده');await page.click('#composer button');
  await page.waitForFunction(()=>document.querySelector('#room-messages').textContent.includes('دربارهٔ پژوهش'));
  // Inject only the report field to exercise the labelled peer-fallback rendering.
  const reportRoute=`**/api/projects/${pid}/report`;
  await page.route(reportRoute,async route=>{const upstream=await route.fetch(),data=await upstream.json();data.project.metadata.departmental.stages[1].board_review_assignment='peer_fallback';await route.fulfill({response:upstream,json:data});});
  await page.click('#room-report');await page.waitForSelector('#project-study-form');assert((await page.locator('#dialog').innerText()).includes('واحدها، خروجی‌ها و بازبینی مدیران'));
  const departmentReport=page.locator('#dialog .report-block').filter({has:page.locator('h3',{hasText:'واحدها، خروجی‌ها و بازبینی مدیران'})});
  await departmentReport.locator('.department-report').nth(1).locator('summary').click();assert((await departmentReport.innerText()).includes('همکار جایگزین'));await page.unroute(reportRoute);
  // CEO intake has already studied its extractable chunks before planning.
  // Opening its history must not offer a second automatic/independent run.
  await page.click('#project-study-form button');await page.waitForSelector('#study-view');
  assert((await page.locator('#study-view').innerText()).includes('همهٔ بخش‌های متنی ارسال شدند'));
  assert((await page.locator('#study-view').innerText()).includes('آزمایشی'));
  assert.equal(await page.locator('#study-advance-form').count(),0);await page.click('#dialog [data-close-dialog]');
  await page.click('[data-view=agents]');await page.waitForSelector('[data-agent-desk="researcher"]');await page.click('[data-agent-desk="researcher"]');await page.waitForSelector('#agent-text-form');
  const title='یادداشت خصوصی browser '+Date.now();await page.fill('#agent-text-form input[name=title]',title);await page.fill('#agent-text-form textarea[name=text]','اطلاعات اختصاصی دربارهٔ پوشش آموزشی و نشانه yttest574');await page.click('#agent-text-form button');
  await page.waitForFunction(title=>document.querySelector('.private-docs')?.textContent.includes(title),title);
  await page.locator('#agent-files-form input[type=file]').setInputFiles([{name:'one.txt',mimeType:'text/plain',buffer:Buffer.from('research source alpha private')},{name:'two.txt',mimeType:'text/plain',buffer:Buffer.from('research source beta private')}]);
  await page.click('#agent-files-form button');await page.waitForFunction(()=>document.querySelector('.private-docs')?.textContent.includes('one')&&document.querySelector('.private-docs')?.textContent.includes('two'));
  await page.fill('#agent-consult-form textarea[name=question]','نظر شما دربارهٔ yttest574 چیست؟');await page.click('#agent-consult-form button');await page.waitForFunction(()=>document.querySelector('#private-chat')?.textContent.includes('yttest574'));
  const docs=(await(await page.request.get(`${base}/api/knowledge?scope=${encodeURIComponent('agent:researcher')}`,{headers})).json()).documents;assert(docs.some(d=>d.title===title));
  const target=docs.find(d=>d.title===title);await page.click(`[data-study-doc="${target.doc_id}"]`);await page.waitForSelector('#study-view');await page.fill('#study-advance-form input[name=max_calls]','2');await page.click('#study-advance-form button');await page.waitForFunction(()=>document.querySelector('#study-view')?.textContent.includes('همهٔ بخش‌های متنی ارسال شدند'),null,{timeout:30000});
  await page.click('#dialog [data-close-dialog]');
  const studies=(await(await page.request.get(`${base}/api/agents/researcher/document-studies`,{headers})).json()).studies;
  const saved=studies.find(s=>s.doc_id===target.doc_id);assert(saved&&saved.status==='completed');
  await page.click('[data-agent-desk="researcher"]');await page.waitForSelector(`button[data-study-id="${saved.study_id}"]`);
  await page.click(`button[data-study-id="${saved.study_id}"]`);await page.waitForSelector('#study-view');
  assert((await page.locator('#study-view').innerText()).includes('آزمایشی'));await page.click('#dialog [data-close-dialog]');
  // Mock only study lifecycle responses to render stale history and the cancel
  // control deterministically; backend cancellation is covered separately.
  const detail=(await(await page.request.get(`${base}/api/document-studies/${saved.study_id}`,{headers})).json()).study;
  let lifecycle='stale',cancelled=false;
  const studyRoute=`**/api/document-studies/${saved.study_id}`,cancelRoute=studyRoute+'/cancel';
  await page.route(studyRoute,route=>route.fulfill({json:{study:{...detail,status:lifecycle==='stale'?'paused':lifecycle,index_current:lifecycle!=='stale'}}}));
  await page.route(cancelRoute,route=>{cancelled=true;lifecycle='interrupted';return route.fulfill({json:{study:{...detail,status:'interrupted'}}});});
  await page.click('[data-agent-desk="researcher"]');await page.click(`button[data-study-id="${saved.study_id}"]`);await page.waitForSelector('#study-view');
  assert((await page.locator('#study-view').innerText()).includes('نسخهٔ نمایه تغییر کرده'));assert.equal(await page.locator('#study-advance-form').count(),0);await page.click('#dialog [data-close-dialog]');
  lifecycle='running';await page.click('[data-agent-desk="researcher"]');await page.click(`button[data-study-id="${saved.study_id}"]`);await page.waitForSelector('#study-cancel');await page.click('#study-cancel');
  await page.waitForFunction(()=>document.querySelector('#study-view')?.textContent.includes('قطع‌شده؛ قابل ادامه'));assert(cancelled);await page.click('#dialog [data-close-dialog]');
  await page.unroute(studyRoute);await page.unroute(cancelRoute);
  assert.deepEqual(errors,[]);
  const mobile=await browser.newPage({viewport:{width:390,height:844}});mobile.on('pageerror',e=>errors.push(String(e)));mobile.on('dialog',d=>d.accept());
  await mobile.goto(base+'/');await mobile.fill('#login-form input[name=token]',token);await mobile.click('#login-form button[type=submit]');await mobile.waitForSelector('.metric');
  await mobile.click('#mobile-menu');await mobile.click('[data-view=workspace]');await mobile.waitForSelector('#view-workspace.active');await mobile.click(`#room-list [data-room="${pid}"]`);await mobile.waitForSelector(`[data-unit-room="${stages[1].room_id}"]`);await mobile.click(`[data-unit-room="${stages[1].room_id}"]`);
  assert.equal(await mobile.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'workspace mobile overflow');
  await mobile.click('#mobile-menu');await mobile.click('[data-view=agents]');await mobile.click('[data-agent-desk="researcher"]');await mobile.waitForSelector('#agent-text-form');
  assert.equal(await mobile.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'agent workspace mobile overflow');
  assert.deepEqual(errors,[]);await mobile.close();
  // Mock the configuration flag only; no Workspace server or run is started.
  const modes=await browser.newPage();modes.on('pageerror',e=>errors.push(String(e)));
  await modes.route('**/api/config',async route=>{const upstream=await route.fetch(),data=await upstream.json();data.openagents.workspace_agents_enabled=true;await route.fulfill({response:upstream,json:data});});
  await modes.goto(base+'/');await modes.fill('#login-form input[name=token]',token);await modes.click('#login-form button[type=submit]');await modes.waitForSelector('.metric');
  await modes.click('[data-view=projects]');await modes.click('#view-projects button[data-action=new-project]');await modes.waitForSelector('#project-form');
  assert.equal(await modes.inputValue('#project-form select[name=workflow_mode]'),'departmental');
  await modes.selectOption('#project-form select[name=execution_mode]','workspace_agents_preview');
  assert.equal(await modes.inputValue('#project-form select[name=workflow_mode]'),'flat');
  assert.equal(await modes.locator('#project-form select[name=workflow_mode] option[value=departmental]').isDisabled(),true);
  await modes.selectOption('#project-form select[name=execution_mode]','local');
  assert.equal(await modes.locator('#project-form select[name=workflow_mode] option[value=departmental]').isDisabled(),false);
  assert.deepEqual(errors,[]);await modes.close();console.log('Mock departmental rooms, handoffs, founder chat, private knowledge, study, lifecycle UI, modes and desktop/mobile: passed');
 }finally{await browser.close();}
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
