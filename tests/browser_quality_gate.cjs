/* Optional read-only Playwright regression for gate/model verdict transparency.
 * Requires playwright-core and Chromium. Set COMPANY_UI_URL, CHROMIUM_PATH and
 * COMPANY_FOUNDER_TOKEN for an isolated mock console; never use real data.
 */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for the isolated mock console');

(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ['--no-sandbox', '--disable-dev-shm-usage']});
  const page = await browser.newPage({viewport: {width: 1440, height: 900}}), errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  try {
    const config = await page.request.get(base + '/api/config');
    assert.equal(config.status(), 200);
    assert.equal((await config.json()).simulated, true, 'Use only an isolated mock console');
    // Fake the API response at the browser boundary: this does not create or
    // modify an evaluation and is not a test of model or review quality.
    const reason = 'criterion_1: <img src=x onerror="window.gateInjected=1"> lacks a matching artifact quote.';
    await page.route('**/api/evaluations', route => route.fulfill({json: {evaluations: [{
      agent_id: 'business_strategist', reviewer: 'qa_reviewer', verdict: 'request_changes',
      model_verdict: 'approve', gate_reasons: [reason], overall: null, simulated: true,
      scores: [{name: 'Example criterion', weight: 1, threshold: 7, score: null, evidence: 'Paraphrase'}],
      feedback: 'QA model finding', created_at: 0,
    }]}}));
    await page.goto(base + '/', {waitUntil: 'domcontentloaded'});
    await page.fill('#login-form input[name=token]', token);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');
    await page.click('[data-view=quality]');
    await page.waitForFunction(() => document.querySelector('#evaluation-list').innerText.includes('criterion_1'));
    const results = page.locator('#evaluation-list');
    const text = await results.innerText();
    assert(text.includes('نیازمند اصلاح'), 'effective gate verdict must be visible');
    assert(text.includes('نظر مدل QA') && text.includes('تأیید'), 'the different model verdict must be visible');
    assert(text.includes('دلایل کنترل سیستم') && text.includes(reason), 'gate validation reason must be visible as text');
    assert.equal(await results.locator('img').count(), 0, 'reason must be escaped, not interpreted as HTML');
    assert.equal(await page.evaluate(() => window.gateInjected), undefined);
    assert.deepEqual(errors, []);
    console.log('Gate and model verdicts, escaped validation reasons, browser errors: passed');
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error.stack); process.exitCode = 1;});
