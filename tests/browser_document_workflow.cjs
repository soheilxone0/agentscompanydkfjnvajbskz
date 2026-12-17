/* Optional destructive Playwright regression: creates a project/virtual role
 * and rolls back one participant's practice. Use only an isolated, disposable mock
 * console. Requires playwright-core and Chromium, not Python dependencies.
 * Set COMPANY_UI_URL, COMPANY_FOUNDER_TOKEN and CHROMIUM_PATH before running.
 */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for an isolated mock console');
const headers = {'X-Founder-Token': token};

(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ['--no-sandbox', '--disable-dev-shm-usage']});
  const page = await browser.newPage({viewport: {width: 1440, height: 900}}), errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  page.on('dialog', dialog => dialog.accept());
  try {
    const config = await page.request.get(base + '/api/config');
    assert.equal(config.status(), 200);
    const configData = await config.json();
    assert.equal(configData.simulated, true, 'Use only an isolated mock console');
    assert.equal(configData.openagents.workspace_agents_enabled, false, 'This test is for the local mock runtime');
    const roster = await page.request.get(base + '/api/agents?include_retired=true', {headers});
    assert.equal(roster.status(), 200);
    assert((await roster.json()).agents.every(a => ['inherit', 'mock'].includes(a.model.provider)),
      'Agent-specific real model settings must not be used in this destructive test');
    assert.equal((await page.request.post(base + '/api/ceo/document', {multipart: {
      file: {name: 'brief.txt', mimeType: 'text/plain', buffer: Buffer.from('An authenticated document is required.')},
    }})).status(), 403);

    await page.goto(base + '/', {waitUntil: 'domcontentloaded'});
    await page.fill('#login-form input[name=token]', token);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');
    await page.click('[data-view=company]');
    await page.waitForFunction(() => document.querySelector('#ceo-intake-status').textContent.includes('محلی'));
    assert((await page.locator('#ceo-document-form').innerText()).includes('پروژه‌های بعدی'));
    // Exercise the legacy flat path here; browser_departmental.cjs covers the
    // UI's new default departmental path separately.
    await page.locator('#ceo-document-form input[name=workflow_mode]').evaluate(el => { el.value = 'flat'; });
    const text = 'Build an accessible research service.\nKeep financial claims verifiable.\nFinal requirement: do not publish externally.';
    await page.locator('#ceo-document-form input[type=file]').setInputFiles({name: 'founder-brief.txt',
      mimeType: 'text/plain', buffer: Buffer.from(text)});
    const submitted = page.waitForResponse(r => r.url().endsWith('/api/ceo/document') && r.request().method() === 'POST');
    await page.click('#ceo-document-submit');
    const response = await submitted;
    assert.equal(response.status(), 200);
    const intake = await response.json(), id = intake.project.project_id;
    assert.equal(intake.execution_mode, 'local');
    assert.equal(intake.run.status, 'running');
    assert.equal(intake.project.goal, text);
    assert.equal(intake.document.scope, `project:${id}`);
    await page.waitForSelector('#view-workspace.active');
    let report;
    for (let i = 0; i < 240; i++) {
      const reportResponse = await page.request.get(`${base}/api/projects/${id}/report`, {headers});
      assert.equal(reportResponse.status(), 200);
      report = await reportResponse.json();
      if (report.project?.metadata?.reflection && report.project?.metadata?.ceo_staffing) break;
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    const staffing = report.project.metadata.ceo_staffing, reflection = report.project.metadata.reflection;
    assert(reflection, 'project reflection did not finish');
    assert.equal(staffing.simulated, true);
    assert.equal(staffing.created.length + staffing.reused.length, 1);
    const staffedId = staffing.created[0] || staffing.reused[0];
    assert(report.project.team.includes(staffedId));
    // Fair scheduling may skip the CEO when the configured turn budget is
    // exhausted. Test a recorded update rather than assuming a fixed order.
    assert(reflection.attempted.length && reflection.updated.length);
    const reflectedId = reflection.updated.includes('ceo') ? 'ceo' : reflection.updated[0];
    assert(report.evolution.some(r => r.agent_id === reflectedId && r.simulated));
    assert(report.artifacts.some(a => a.key === 'founder_document' && a.content === text));
    assert.equal(report.founder_document_study.status, 'completed');
    assert.equal(report.founder_document_study.cursor, report.founder_document_study.total_chunks);
    assert.equal(report.project.metadata.ceo_document_processing.phase, 'planned');

    // Check that untrusted model-produced roles and rationales are rendered as
    // text, not executable markup. The server's stored report is unchanged.
    const untrusted = '<img src=x onerror="window.documentInjected=1">';
    await page.route('**/api/projects/*/report', async route => {
      const upstream = await route.fetch(), data = await upstream.json();
      data.project.metadata.ceo_staffing.selected_proposals[0].mission = untrusted;
      data.evolution[0].strategy_changes[0].rationale = untrusted;
      data.project.metadata.ceo_document_processing.digest = untrusted;
      data.artifacts.find(a => a.key === 'founder_document').content = text + '\n' + untrusted;
      await route.fulfill({response: upstream, json: data});
    });
    await page.click('#room-report');
    await page.waitForSelector('#dialog[open]');
    const reportText = await page.locator('#dialog').innerText();
    assert(reportText.includes('نقش‌های تصمیم‌گرفته‌شده توسط مدیرعامل'));
    assert(reportText.includes('Brief-specific specialist (mock)') && reportText.includes(staffedId));
    assert(reportText.includes('تیم پیشنهادی مدیرعامل') && reportText.includes('افزوده‌شده با سیاست'));
    assert(reportText.includes('بازنگری اعضا') && reportText.includes('اثبات بهبود نیستند'));
    assert(reportText.includes(untrusted));
    assert.equal(await page.locator('#dialog img').count(), 0);
    assert.equal(await page.evaluate(() => window.documentInjected), undefined);
    const founderDoc = page.locator('#dialog .intake-report');
    assert((await founderDoc.innerText()).includes('نه درستی استخراج یا فهم'));
    assert.equal(Number(await founderDoc.locator('progress').getAttribute('value')), report.founder_document_study.cursor);
    const textView = founderDoc.locator('#full-extracted-details');
    assert.equal(await textView.evaluate(el => el.open), false);
    await textView.locator('summary').click();
    await page.waitForFunction(() => document.querySelector('#full-extracted-text').textContent.length > 0);
    assert.equal(await textView.locator('#full-extracted-text').textContent(), text + '\n' + untrusted);
    const digest = founderDoc.locator('details').filter({hasText: 'یادداشت ترکیبی ارسالی برای برنامه‌ریزی'});
    await digest.locator('summary').click();
    assert.equal(await digest.locator('.report-text').textContent(), untrusted);
    const downloadPromise = page.waitForEvent('download');
    await founderDoc.locator('#download-extracted').click();
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename(), 'founder-brief.txt-extracted.txt');
    assert.equal(await require('node:fs/promises').readFile(await download.path(), 'utf8'), text + '\n' + untrusted);
    assert.equal(await page.locator('#dialog img').count(), 0);
    assert.equal(await page.evaluate(() => window.documentInjected), undefined);
    await page.unroute('**/api/projects/*/report');
    await page.click('#dialog [data-close-dialog]');
    await page.click('[data-view=agents]');
    await page.waitForSelector(`[data-agent="${reflectedId}"]`);
    await page.click(`[data-agent="${reflectedId}"]`);
    await page.waitForSelector(`#dialog [data-rollback-agent="${reflectedId}"]`);
    assert((await page.locator('#dialog').innerText()).includes('آزمایشی'));
    const rollbackButton = page.locator(`#dialog [data-rollback-agent="${reflectedId}"]`);
    const evolutionId = await rollbackButton.getAttribute('data-rollback-id');
    const before = report.evolution.find(r => r.evolution_id === evolutionId).before_state.learning_strategies;
    const rolledBack = page.waitForResponse(r => r.url().includes(`/rollback/${evolutionId}`) && r.request().method() === 'POST');
    await rollbackButton.click();
    assert.equal((await rolledBack).status(), 200);
    await page.waitForFunction(() => document.querySelector('#dialog').innerText.includes('بازگردانده شد'));
    const historyResponse = await page.request.get(base + `/api/agents/${encodeURIComponent(reflectedId)}/evolution`, {headers});
    const history = await historyResponse.json();
    assert.equal(history.history.find(r => r.evolution_id === evolutionId).status, 'rolled_back');
    assert.deepEqual(history.learning_strategies, before);
    assert.deepEqual(errors, []);
    console.log('Authenticated document upload, CEO staffing, project report, mock reflection, UI rollback: passed');

    const mobile = await browser.newPage({viewport: {width: 390, height: 844}});
    mobile.on('pageerror', error => errors.push(String(error)));
    await mobile.goto(base + '/', {waitUntil: 'domcontentloaded'});
    await mobile.fill('#login-form input[name=token]', token);
    await mobile.click('#login-form button[type=submit]');
    await mobile.waitForSelector('.metric');
    await mobile.click('#mobile-menu');
    await mobile.click('[data-view=company]');
    await mobile.waitForSelector('#view-company.active');
    assert.equal(await mobile.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false,
      'one-document view should not overflow on a narrow screen');
    assert.deepEqual(errors, []);
    console.log('Mobile document view and uncaught browser errors: passed');
    await mobile.close();
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error.stack); process.exitCode = 1;});
