/* Optional Playwright regression against an isolated, running mock console.
 * Requires playwright-core and a Chromium executable, neither installed by
 * requirements-dev.txt. COMPANY_UI_URL, COMPANY_FOUNDER_TOKEN and
 * CHROMIUM_PATH are supplied by the operator; never run against real data.
 */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for the isolated mock console');
function within(promise, ms) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('Timed out waiting for the delayed model response')), ms);
  })]).finally(() => clearTimeout(timer));
}

(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ['--no-sandbox', '--disable-dev-shm-usage']});
  const page = await browser.newPage({viewport: {width: 1440, height: 900}}), errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  let original, originalScope, releaseSlow;
  try {
    const config = await page.request.get(base + '/api/config');
    assert.equal(config.status(), 200);
    assert.equal((await config.json()).simulated, true, 'Use only an isolated mock console');
    const response = await page.request.get(base + '/api/model/shared', {headers: {'X-Founder-Token': token}});
    assert.equal(response.status(), 200);
    const initial = await response.json();
    original = initial.configured; originalScope = initial.shared_model_for_all === true;
    await page.goto(base + '/', {waitUntil: 'domcontentloaded'});
    await page.fill('#login-form input[name=token]', token);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');

    let count = 0, startedSlow, completedSlow;
    const release = new Promise(resolve => { releaseSlow = resolve; });
    const started = new Promise(resolve => { startedSlow = resolve; });
    const completed = new Promise(resolve => { completedSlow = resolve; });
    await page.route('**/api/model/shared', async route => {
      if (route.request().method() !== 'GET') return route.continue();
      count++;
      if (count !== 2) return route.continue();
      const upstream = await route.fetch(), stale = await upstream.json();
      stale.configured.temperature = 1.23; // an older, deliberately stale response
      startedSlow();
      await release;
      await route.fulfill({response: upstream, json: stale});
      completedSlow();
    });
    await page.click('[data-view=models]');
    await page.waitForFunction(() => document.querySelector('#model-form').getAttribute('aria-busy') === 'false');
    await page.click('[data-view=dashboard]');
    await page.click('[data-view=models]');
    await within(started, 10000);
    assert.equal(await page.locator('#model-form input[name=temperature]').isDisabled(), true);
    await page.click('[data-view=dashboard]');
    await page.click('[data-view=models]');
    await page.waitForFunction(() => document.querySelector('#model-form').getAttribute('aria-busy') === 'false');
    await page.fill('#model-form input[name=temperature]', '0.41');
    releaseSlow();
    await within(completed, 10000);
    // Give the browser's response handler a chance to run after fulfillment.
    await page.waitForTimeout(100);
    assert.equal(await page.inputValue('#model-form input[name=temperature]'), '0.41');
    await page.fill('#model-form input[name=max_tokens]', '417');
    let saved = page.waitForResponse(r => r.url().endsWith('/api/model/shared') && r.request().method() === 'PUT');
    await page.click('#model-form button[type=submit]');
    assert.equal((await saved).status(), 200);
    await page.waitForFunction(() => document.querySelector('#model-form').getAttribute('aria-busy') === 'false');
    let state = await page.request.get(base + '/api/model/shared', {headers: {'X-Founder-Token': token}});
    assert.equal((await state.json()).configured.temperature, 0.41);
    await page.fill('#model-form input[name=temperature]', '');
    await page.fill('#model-form input[name=max_tokens]', '');
    saved = page.waitForResponse(r => r.url().endsWith('/api/model/shared') && r.request().method() === 'PUT');
    await page.click('#model-form button[type=submit]');
    assert.equal((await saved).status(), 200);
    await page.waitForFunction(() => document.querySelector('#model-form').getAttribute('aria-busy') === 'false');
    state = await page.request.get(base + '/api/model/shared', {headers: {'X-Founder-Token': token}});
    const cleared = (await state.json()).configured;
    assert.equal(cleared.temperature, null);
    assert.equal(cleared.max_tokens, null);
    assert.deepEqual(errors, []);
    console.log('Delayed/out-of-order reload, model settings save/reset, and browser errors: passed');
  } finally {
    if (releaseSlow) releaseSlow();
    if (original) {
      const restore = await page.request.put(base + '/api/model/shared', {headers: {'X-Founder-Token': token},
        data: {provider: original.provider, model: original.model, base_url: original.base_url,
          temperature: original.temperature, max_tokens: original.max_tokens, network_route: original.network_route,
          apply_to_all: originalScope}});
      if (restore.status() !== 200) console.error('Could not restore the isolated preview model settings');
    }
    await browser.close();
  }
})().catch(error => {console.error(error.stack); process.exitCode = 1;});
