/* Destructive browser regression against a disposable MOCK server only.
 * PDFs are generated locally, and injected conversations/HTTP 402 data are
 * synthetic: this does not test any real provider, account, network, or PDF.
 */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for a disposable mock console');
const headers = {'X-Founder-Token': token};

// Minimal, real two-page PDF. The second page has no text layer. Optionally
// remove the first page's text too; offsets and stream length are byte-accurate.
function makePdf(withText) {
  const content = 'BT /F1 12 Tf 40 700 Td (Extracted PDF preview evidence from page one.) Tj ET';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>',
    `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >>${withText?' /Contents 5 0 R':''} >>`,
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    `<< /Length ${Buffer.byteLength(content)} >>\nstream\n${content}\nendstream`,
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>',
  ];
  let output='%PDF-1.4\n';
  const offsets=[0];
  objects.forEach((object,index)=>{offsets.push(Buffer.byteLength(output));output+=`${index+1} 0 obj\n${object}\nendobj\n`;});
  const xref=Buffer.byteLength(output);
  output+=`xref\n0 ${offsets.length}\n0000000000 65535 f \n`;
  for(const offset of offsets.slice(1))output+=`${String(offset).padStart(10,'0')} 00000 n \n`;
  output+=`trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(output,'ascii');
}

async function createDraft(page, name='Disposable draft') {
  const response=await page.request.post(base+'/api/projects',{headers,data:{name,goal:'Disposable mock project for UI regression',run:false}});
  assert.equal(response.status(),200);return (await response.json()).project.project_id;
}

async function assertRoomFits(page, label) {
  const result=await page.evaluate(()=>{
    const pane=document.querySelector('#room-messages');
    const selectors=['#room-messages','.chat-header','#room-title','#room-meta','.message',
      '.message-content','.message-head','.message-head > *','.message-reply','.message-body',
      '.message-meta','.message-meta summary','.message-meta p','#composer'];
    const elements=[...document.querySelectorAll(selectors.join(','))].filter(el=>el.getClientRects().length);
    const overflow=elements.filter(el=>el.scrollWidth>el.clientWidth+1).map(el=>({
      tag:el.tagName,cls:el.className,id:el.id,client:el.clientWidth,scroll:el.scrollWidth,
      sample:(el.textContent||'').slice(0,45)}));
    const children=[...pane.querySelectorAll('.message-body,.message-head,.message-reply,.message-meta')];
    const outside=children.filter(el=>{const parent=el.closest('.message-content').getBoundingClientRect(),r=el.getBoundingClientRect();
      return r.left<parent.left-1 || r.right>parent.right+1;}).map(el=>el.className);
    return {overflow,outside,documentWidth:document.documentElement.scrollWidth,viewport:innerWidth};
  });
  assert.deepEqual(result.overflow,[],`${label} scroll overflow: ${JSON.stringify(result)}`);
  assert.deepEqual(result.outside,[],`${label} content outside box: ${JSON.stringify(result)}`);
  assert(result.documentWidth<=result.viewport+1,`${label} page overflow: ${JSON.stringify(result)}`);
}

(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH||undefined,
    args:['--no-sandbox','--disable-dev-shm-usage']});
  const page=await browser.newPage({viewport:{width:1440,height:900}}),errors=[];
  page.on('pageerror',err=>errors.push(String(err)));
  try{
    const config=await (await page.request.get(base+'/api/config')).json();
    assert.equal(config.simulated,true,'Never run destructive UI test on a real model');
    const roster=await (await page.request.get(base+'/api/agents?include_retired=true',{headers})).json();
    assert(roster.agents.every(a=>['inherit','mock','offline','deterministic'].includes(a.model.provider)));
    const longName='عنوانپروژه'.repeat(30)+'N'.repeat(320);
    const id=await createDraft(page,longName);
    const longUrl='https://example.test/'+('unbreakablePath0123456789'.repeat(95));
    const text=`متن فارسی طولانی بدون فاصله ${'آزمایش'.repeat(240)}\n${longUrl}\n${' '.repeat(800)}\nآخر <img src=x onerror="window.roomXss=1">`;
    const messages=[
      {message_id:'parent',sender_id:'founder',sender_kind:'human',text,intent:'request',created_at:1700000000,metadata:{}},
      {message_id:'reply',sender_id:'member'+('L'.repeat(300)),sender_kind:'external',reply_to:'parent',
       text:`پاسخ\n${longUrl}`,intent:'intent'+('I'.repeat(300)),created_at:1700000001,
       metadata:{citations:[{title:'title'+('T'.repeat(300)),chunk_id:'chunk'+('C'.repeat(250)),snippet:longUrl}]}}
    ];
    await page.route(`**/api/projects/${id}/messages?*`,route=>route.fulfill({json:{messages}}));
    await page.goto(base+'/');
    await page.fill('#login-form input[name=token]',token);await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');await page.click('[data-view=workspace]');
    await page.waitForSelector(`#room-list [data-room="${id}"]`);await page.click(`#room-list [data-room="${id}"]`);
    await page.waitForSelector('#room-messages .message-meta summary');
    await page.locator('#room-messages .message-meta summary').click();
    assert.equal(await page.locator('#room-messages .message-body').first().textContent(),text);
    assert.equal(await page.locator('#room-messages img').count(),0);
    assert.equal(await page.evaluate(()=>window.roomXss),undefined);
    for(const [width,height,label] of [[1440,900,'desktop'],[390,844,'mobile'],[320,720,'narrow mobile']]){
      await page.setViewportSize({width,height});await assertRoomFits(page,label);
    }
    await page.setViewportSize({width:1440,height:900});
    // Dismissing confirmation must have no effect; accepting it is terminal.
    page.once('dialog',async dialog=>{assert(dialog.message().includes('برای همیشه')&&dialog.message().includes('هزینه'));await dialog.dismiss();});
    await page.click('#room-cancel');
    assert.equal((await (await page.request.get(base+`/api/projects/${id}`,{headers})).json()).project.status,'draft');
    let confirmation='';page.once('dialog',async dialog=>{confirmation=dialog.message();await dialog.accept();});
    let stopped=page.waitForResponse(r=>r.url().includes(`/api/projects/${id}/cancel?active_only=true`)&&r.request().method()==='POST');
    await page.click('#room-cancel');assert.equal((await stopped).status(),200);
    assert(confirmation.includes('قابل ادامه')&&confirmation.includes('هزینه')&&confirmation.includes('جداگانه'));
    await page.waitForFunction(()=>document.querySelector('#room-cancel').hidden&&document.querySelector('#composer-input').disabled);
    assert((await page.locator('#composer-hint').innerText()).includes('برای همیشه لغو'));
    assert.equal((await (await page.request.get(base+`/api/projects/${id}`,{headers})).json()).project.status,'cancelled');
    await page.unroute(`**/api/projects/${id}/messages?*`);

    // The same action is accessible from the project report and project card.
    const reportId=await createDraft(page,'Report stop regression');
    await page.click('[data-view=projects]');await page.waitForSelector(`[data-report="${reportId}"]`);
    const reportRoute=`**/api/projects/${reportId}/report`;
    await page.route(reportRoute,async route=>{
      const upstream=await route.fetch(),data=await upstream.json();
      data.readiness_attempts=[{agent_id:'ceo',status:'error',reason:'Readiness assessment timed out; provider usage may be unknown',
        stage:'answer_model',failure_kind:'timeout',stage_timeout_seconds:90,deadline_kind:'model'}];
      return route.fulfill({response:upstream,json:data});
    });
    await page.click(`[data-report="${reportId}"]`);await page.waitForSelector('#dialog[open]');
    assert((await page.locator('#dialog').innerText()).includes('پاسخ مدل به سناریوها'));
    assert.equal(await page.locator('#dialog [data-agent="ceo"]').count(),1);
    await page.unroute(reportRoute);
    page.once('dialog',dialog=>dialog.accept());
    stopped=page.waitForResponse(r=>r.url().includes(`/api/projects/${reportId}/cancel?active_only=true`));
    await page.click(`#dialog [data-cancel="${reportId}"]`);assert.equal((await stopped).status(),200);
    await page.waitForFunction(id=>!document.querySelector(`#dialog [data-cancel="${id}"]`),reportId);
    assert((await page.locator('#dialog').innerText()).includes('لغوشده'));
    await page.click('#dialog [data-close-dialog]');
    const cardId=await createDraft(page,'Card stop regression');
    await page.click('#refresh-btn');await page.waitForSelector(`#project-grid [data-cancel="${cardId}"]`);
    page.once('dialog',dialog=>dialog.accept());
    stopped=page.waitForResponse(r=>r.url().includes(`/api/projects/${cardId}/cancel?active_only=true`));
    await page.click(`#project-grid [data-cancel="${cardId}"]`);assert.equal((await stopped).status(),200);
    await page.waitForFunction(id=>!document.querySelector(`#project-grid [data-cancel="${id}"]`),cardId);

    // A stale open report must be refreshed after the server refuses to cancel
    // a project that has completed; the 409/finished report are UI doubles.
    const staleId=await createDraft(page,'Stale report regression');
    await page.click('#refresh-btn');await page.waitForSelector(`#project-grid [data-report="${staleId}"]`);
    const staleRoute=`**/api/projects/${staleId}/report`,cancelRoute=`**/api/projects/${staleId}/cancel?*`;
    let reportReads=0;
    await page.route(staleRoute,async route=>{const upstream=await route.fetch(),data=await upstream.json();
      data.project.status=++reportReads===1?'running':'completed';return route.fulfill({response:upstream,json:data});});
    await page.route(cancelRoute,route=>route.fulfill({status:409,json:{detail:'Project already finished'}}));
    await page.click(`#project-grid [data-report="${staleId}"]`);await page.waitForSelector(`#dialog [data-cancel="${staleId}"]`);
    page.once('dialog',dialog=>dialog.accept());
    await page.click(`#dialog [data-cancel="${staleId}"]`);
    await page.waitForFunction(id=>document.querySelector('#dialog')?.textContent.includes('تکمیل‌شده')&&!document.querySelector(`#dialog [data-cancel="${id}"]`),staleId);
    assert.equal(reportReads,2);
    assert.equal((await (await page.request.get(base+`/api/projects/${staleId}`,{headers})).json()).project.status,'draft');
    await page.unroute(staleRoute);await page.unroute(cancelRoute);await page.click('#dialog [data-close-dialog]');

    // A post-commit refresh failure must not report that a successful, terminal
    // cancellation failed. Only the second report response is dropped.
    const reloadId=await createDraft(page,'Refresh after stop regression');
    await page.click('#refresh-btn');await page.waitForSelector(`#project-grid [data-report="${reloadId}"]`);
    let reloadReads=0;const reloadRoute=`**/api/projects/${reloadId}/report`;
    await page.route(reloadRoute,route=>++reloadReads===1?route.continue():route.abort('failed'));
    await page.click(`#project-grid [data-report="${reloadId}"]`);await page.waitForSelector(`#dialog [data-cancel="${reloadId}"]`);
    page.once('dialog',dialog=>dialog.accept());
    await page.click(`#dialog [data-cancel="${reloadId}"]`);
    await page.waitForFunction(()=>document.querySelector('#toast').textContent.includes('پروژه لغو شد؛ تازه‌سازی'));
    assert.equal((await (await page.request.get(base+`/api/projects/${reloadId}`,{headers})).json()).project.status,'cancelled');
    await page.unroute(reloadRoute);await page.click('#dialog [data-close-dialog]');

    // Model-list success is not model inference success; 402 advice is based on
    // a synthetic API response and never echoes an arbitrary error body.
    await page.route('**/api/model/test',route=>route.fulfill({json:{ok:false,provider:'arena',model:'stub',
      error:'HTTP 402',error_code:'paid_credits_required',response:''}}));
    await page.click('[data-view=models]');await page.waitForFunction(()=>document.querySelector('#model-form').getAttribute('aria-busy')==='false');
    await page.click('#test-model');await page.waitForFunction(()=>document.querySelector('#model-test-result').textContent.includes('all-models'));
    const funding=await page.locator('#model-test-result').innerText();
    assert(funding.includes('فهرست مدل')&&funding.includes('paid_credits_required')&&funding.includes('تکرار نکنید'));
    await page.unroute('**/api/model/test');

    // Show a stored failure stage and explicitly choose a longer, bounded retry.
    await page.click('[data-view=agents]');await page.waitForSelector('[data-agent="researcher"]');
    const agentRoute='**/api/agents/researcher';
    await page.route(agentRoute,async route=>{
      if(route.request().method()!=='GET')return route.continue();
      const upstream=await route.fetch(),data=await upstream.json();
      data.readiness={status:'error',ready:false};
      data.readiness_history=[{status:'error',score:null,threshold:7,minimum_question_score:6,role:'Researcher',
        provider:'gemini-compatible',model:'synthetic',reason:'Readiness assessment timed out; provider usage may be unknown',
        stage:'review_model',failure_kind:'timeout',stage_timeout_seconds:90,deadline_kind:'model',questions:[],sources:[]},
        {status:'error',score:null,threshold:7,minimum_question_score:6,role:'Researcher',provider:'tokenrouter-com',model:'synthetic',
          reason:'Readiness model output was truncated',stage:'answer_model',failure_kind:'output_truncated',
          stage_output_tokens:8192,stage_output_limit_kind:'budget',configured_output_tokens:12000,questions:[],sources:[]}];
      return route.fulfill({response:upstream,json:data});
    });
    await page.click('[data-agent="researcher"]');await page.waitForSelector('#dialog[open] .readiness-section');
    let detail=await page.locator('#dialog .readiness-section').innerText();
    assert(detail.includes('داوری پاسخ‌های آزمون')&&detail.includes('ممکن است درخواست')&&detail.includes('تکرار خودکار انجام نمی‌شود'));
    await page.locator('#dialog .readiness-section details').nth(1).locator('summary').click();
    detail=await page.locator('#dialog .readiness-section').innerText();
    assert(detail.includes('سقف خروجی ارسالی')&&detail.includes('بودجهٔ باقی‌مانده')&&detail.includes('پاسخ ناقص پذیرفته نشد'));
    assert(detail.includes(await page.evaluate(()=>new Intl.NumberFormat('fa-IR').format(8192))));
    await page.unroute(agentRoute);
    await page.selectOption('#dialog [data-readiness-timeout]','180');
    await page.check('#dialog [data-readiness-split]');
    let retryRequests=0;
    const countRetries=req=>{if(req.url().endsWith('/api/agents/researcher/readiness/retry')&&req.method()==='POST')retryRequests++;};
    page.on('request',countRetries);
    page.once('dialog',async dialog=>{assert(dialog.message().includes('۶')&&dialog.message().includes('هزینه'));await dialog.dismiss();});
    await page.click('#dialog [data-readiness-retry="researcher"]');
    assert.equal(retryRequests,0,'dismissing a billable retry must not send it');
    page.once('dialog',dialog=>dialog.accept());
    const retried=page.waitForResponse(r=>r.url().endsWith('/api/agents/researcher/readiness/retry')&&r.request().method()==='POST');
    await page.click('#dialog [data-readiness-retry="researcher"]');
    const retryResponse=await retried,retryData=await retryResponse.json();
    assert.equal(retryResponse.status(),200);assert.deepEqual(retryResponse.request().postDataJSON(),{model_timeout_seconds:180,split_questions:true});
    assert.equal(retryData.assessment.model_timeout_seconds,180);
    assert.equal(retryData.assessment.protocol,'split_questions');
    assert.equal(retryData.usage.turns,6);
    assert.equal(retryData.usage.max_seconds,Math.min(config.budgets.max_seconds,1110));
    assert.equal(retryRequests,1);page.off('request',countRetries);
    await page.waitForFunction(()=>document.querySelector('#dialog .readiness-section')?.textContent.includes('حد آستانه را گذرانده'));
    await page.click('#dialog [data-close-dialog]');

    // Actual PDFs through the knowledge upload: each success, blank file and
    // malformed file has a persistent, individual outcome rather than a count.
    await page.click('[data-view=knowledge]');await page.waitForSelector('#knowledge-upload');
    await page.locator('#knowledge-upload input[type=file]').setInputFiles([
      {name:'partial.pdf',mimeType:'application/pdf',buffer:makePdf(true)},
      {name:'blank.pdf',mimeType:'application/pdf',buffer:makePdf(false)},
      {name:'malformed.pdf',mimeType:'application/pdf',buffer:Buffer.from('not a pdf')},
    ]);
    await page.click('#knowledge-upload button[type=submit]');
    await page.waitForFunction(()=>document.querySelector('#upload-progress').textContent.includes('۳ از ۳'));
    const uploadText=await page.locator('#upload-progress').innerText();
    assert(uploadText.includes('partial.pdf')&&uploadText.includes('blank.pdf')&&uploadText.includes('malformed.pdf'));
    assert(uploadText.includes('۱ از ۲ صفحه')&&uploadText.includes('OCR')&&uploadText.includes('ذخیره نشد')&&uploadText.includes('ساختار PDF'));
    await page.waitForFunction(()=>document.querySelector('#knowledge-docs').textContent.includes('Extracted PDF preview'));
    // The server commits but the browser loses its response. The UI must warn
    // that the result is unknown instead of encouraging a duplicate upload.
    const knowledgeRoute='**/api/knowledge/upload';
    await page.route(knowledgeRoute,async route=>{const saved=await route.fetch();assert.equal(saved.status(),200);await route.abort('failed');});
    await page.locator('#knowledge-upload input[type=file]').setInputFiles({name:'uncertain-result.txt',mimeType:'text/plain',buffer:Buffer.from('This synthetic document was committed before its response was lost.')});
    await page.click('#knowledge-upload button[type=submit]');
    await page.waitForFunction(()=>document.querySelector('#upload-progress').textContent.includes('نتیجهٔ ارسال نامشخص'));
    assert((await page.locator('#upload-progress').innerText()).includes('پیش از ارسال دوباره'));
    assert((await (await page.request.get(base+'/api/knowledge',{headers})).json()).documents.some(d=>d.title==='uncertain-result'));
    await page.unroute(knowledgeRoute);

    // A blank CEO upload fails visibly; a partial one gives page coverage and
    // an inspectable extraction preview, independently from model processing.
    await page.click('[data-view=company]');await page.waitForSelector('#ceo-document-form');
    const ceoRoute='**/api/ceo/document';
    await page.route(ceoRoute,async route=>{const saved=await route.fetch();assert.equal(saved.status(),200);await route.abort('failed');});
    await page.locator('#ceo-document-form input[type=file]').setInputFiles({name:'uncertain-intake.txt',mimeType:'text/plain',buffer:Buffer.from('Synthetic founder intake committed before the response was lost.')});
    await page.click('#ceo-document-submit');
    await page.waitForFunction(()=>document.querySelector('#ceo-intake-status').textContent.includes('نتیجهٔ ارسال نامشخص'));
    assert((await page.locator('#ceo-intake-status').innerText()).includes('پیش از ارسال دوباره'));
    const uncertainProject=(await (await page.request.get(base+'/api/projects',{headers})).json()).projects.find(p=>p.name==='uncertain-intake');
    assert(uncertainProject);
    await page.unroute(ceoRoute);
    await page.locator('#ceo-document-form input[type=file]').setInputFiles({name:'scan.pdf',mimeType:'application/pdf',buffer:makePdf(false)});
    let submitted=page.waitForResponse(r=>r.url().endsWith('/api/ceo/document')&&r.request().method()==='POST');
    await page.click('#ceo-document-submit');assert.equal((await submitted).status(),400);
    await page.waitForFunction(()=>document.querySelector('#ceo-intake-status').textContent.includes('OCR'));
    assert((await page.locator('#ceo-intake-status').innerText()).includes('ذخیره نشد'));
    await page.locator('#ceo-document-form input[type=file]').setInputFiles({name:'founder-research.pdf',mimeType:'application/pdf',buffer:makePdf(true)});
    submitted=page.waitForResponse(r=>r.url().endsWith('/api/ceo/document')&&r.request().method()==='POST');
    await page.click('#ceo-document-submit');const intakeResponse=await submitted;assert.equal(intakeResponse.status(),200);
    const intake=await intakeResponse.json();assert.deepEqual(intake.document.pages_without_text,[2]);
    await page.waitForSelector('#view-workspace.active');await page.waitForFunction(()=>document.querySelector('#room-intake').textContent.includes('۱ از ۲ صفحه'));
    await page.click('#room-report');await page.waitForSelector('#dialog[open] .intake-report');
    const reportText=await page.locator('#dialog .intake-report').innerText();
    assert(reportText.includes('OCR')&&reportText.includes('نمایه‌سازی به معنی')&&reportText.includes('صفحه‌های ۲'));
    await page.locator('#dialog #full-extracted-details summary').click();
    await page.waitForFunction(()=>document.querySelector('#full-extracted-text')?.textContent.includes('Extracted PDF preview evidence'));
    assert((await page.locator('#dialog #full-extracted-text').innerText()).includes('Extracted PDF preview evidence'));
    await page.click('#dialog [data-close-dialog]');

    // Real mocked backend recovery: a one-turn project stops after its first
    // saved study batch, then the founder explicitly grants a fresh budget.
    // Never run this destructive settings/project test against real accounts.
    // A project can report completed or review while its background task is
    // still reflecting and changing a profile. Wait for every prior mock task
    // to finish before warming readiness; never suppress a readiness failure.
    let running;
    for(let i=0;i<240;i++){
      const dashboard=await (await page.request.get(base+'/api/dashboard',{headers})).json();
      assert(Array.isArray(dashboard.running),'dashboard must report background runs');
      running=dashboard.running;
      if(!running.length)break;
      await new Promise(resolve=>setTimeout(resolve,250));
    }
    assert.deepEqual(running,[],`previous mock projects are still running: ${running}`);
    const savedLimits=(await (await page.request.get(base+'/api/resources',{headers})).json()).limits;
    let recoveryId;
    try{
      const warmed=await page.request.post(base+'/api/agents/ceo/readiness/retry',{headers,data:{}});
      assert.equal(warmed.status(),200,await warmed.text());
      const limited=await page.request.put(base+'/api/resources/limits',{headers,data:{...savedLimits,project_max_turns:1}});
      assert.equal(limited.status(),200,await limited.text());
      await page.click('[data-view=company]');
      const longDoc='Evidence-led product requirements. Preserve the numbered constraint.\n'.repeat(400);
      await page.locator('#ceo-document-form input[type=file]').setInputFiles({name:'recovery.txt',mimeType:'text/plain',buffer:Buffer.from(longDoc)});
      const submittedRecovery=page.waitForResponse(r=>r.url().endsWith('/api/ceo/document')&&r.request().method()==='POST');
      await page.click('#ceo-document-submit');
      const upload=await submittedRecovery;assert.equal(upload.status(),200);
      recoveryId=(await upload.json()).project.project_id;
      let before;
      for(let i=0;i<240;i++){
        before=await (await page.request.get(base+`/api/projects/${recoveryId}/report`,{headers})).json();
        if(before.project.status==='failed'&&(before.document_resume?.available||
          !/still running/i.test(before.document_resume?.reason||'')))break;
        await new Promise(resolve=>setTimeout(resolve,250));
      }
      const recoveryDiagnostic=JSON.stringify({stop:before.project.stop_reason,resume:before.document_resume,
        phase:before.project.metadata?.ceo_document_processing,readiness:before.ceo_current_readiness?.status,
        study:before.founder_document_study});
      assert.equal(before.project.status,'failed',recoveryDiagnostic);assert.equal(before.document_resume.available,true,recoveryDiagnostic);
      assert(before.founder_document_study.cursor>0&&before.founder_document_study.cursor<before.founder_document_study.total_chunks);
      const sid=before.founder_document_study.study_id;
      const savedBatch=(await (await page.request.get(base+`/api/document-studies/${sid}`,{headers})).json()).study.results[0];
      assert.equal((await page.request.put(base+'/api/resources/limits',{headers,data:savedLimits})).status(),200);
      await page.waitForSelector('#view-workspace.active');
      await page.click('#room-report');await page.waitForSelector('#resume-document-form');
      await page.check('#resume-document-form [name=use_current_budget]');
      let continuations=0;
      const countContinuations=req=>{if(req.url().endsWith(`/api/projects/${recoveryId}/resume-document`)&&req.method()==='POST')continuations++;};
      page.on('request',countContinuations);
      page.once('dialog',async dialog=>{assert(dialog.message().includes('هزینه')&&dialog.message().includes('نامطمئن'));await dialog.dismiss();});
      await page.click('#resume-document-form button[type=submit]');assert.equal(continuations,0);
      page.once('dialog',dialog=>dialog.accept());
      const continuing=page.waitForResponse(r=>r.url().endsWith(`/api/projects/${recoveryId}/resume-document`)&&r.request().method()==='POST');
      await page.click('#resume-document-form button[type=submit]');
      const response=await continuing;assert.equal(response.status(),200,await response.text());
      assert.deepEqual(response.request().postDataJSON(),{use_current_budget:true});assert.equal(continuations,1);
      page.off('request',countContinuations);
      let after;
      for(let i=0;i<240;i++){
        after=await (await page.request.get(base+`/api/projects/${recoveryId}/report`,{headers})).json();
        if(after.project.metadata?.ceo_document_processing?.phase==='planned')break;
        await new Promise(resolve=>setTimeout(resolve,250));
      }
      assert.equal(after.project.metadata.ceo_document_processing.phase,'planned');
      assert.equal(after.founder_document_study.cursor,after.founder_document_study.total_chunks);
      const resumed=(await (await page.request.get(base+`/api/document-studies/${sid}`,{headers})).json()).study;
      assert.deepEqual(resumed.results[0].chunk_ids,savedBatch.chunk_ids);
    }finally{
      assert.equal((await page.request.put(base+'/api/resources/limits',{headers,data:savedLimits})).status(),200);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: mock/stub readiness, explicit document recovery, Arena 402, PDF coverage, terminal stop and desktop/mobile text layout.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
