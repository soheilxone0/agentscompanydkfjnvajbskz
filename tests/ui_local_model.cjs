/* Regression: a founder can run a model locally, with no API key, or use a
 * cloud key — both in the same form.
 *
 * The console must say which of the two it needs instead of leaving the key
 * box empty and unexplained, and the detection button must report an honest
 * answer whether or not a local server happens to be running on the machine.
 *
 * Environment: COMPANY_UI_URL (default http://127.0.0.1:8088),
 * COMPANY_FOUNDER_TOKEN (required).
 */
'use strict';
const assert = require('node:assert/strict');
const {boot} = require('./jsdom_ui_harness.cjs');

const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN to a disposable console token');

const clean = (el) => (el?.textContent || '').replace(/\s+/g, ' ').trim();

(async () => {
  const page = await boot({base, token});
  const {document, window} = page;
  try {
    await page.settle(2500);
    await page.click('[data-view="models"]');
    await page.settle(1800);

    const select = document.querySelector('#model-provider');
    const local = [...select.options].find((o) => o.value === 'local');
    assert.ok(local, 'the provider menu must offer a plainly-labelled local option');
    assert.match(local.textContent, /بدون کلید/,
      'the menu label itself must say no key is needed');
    console.log('local option        :', local.textContent);

    // Local: URL filled in, key box disabled, requirement stated in Persian.
    select.value = 'local';
    select.dispatchEvent(new window.Event('change', {bubbles: true}));
    await page.settle(700);
    assert.equal(document.querySelector('#model-url').value, 'http://127.0.0.1:11434/v1');
    assert.equal(document.querySelector('#model-form [name="api_key"]').disabled, true,
      'a local model must not ask for a key');
    assert.match(clean(document.querySelector('#model-key-hint')), /کلید API لازم نیست/);

    // Cloud: the same field comes back for a provider that needs it.
    select.value = 'openai';
    select.dispatchEvent(new window.Event('change', {bubbles: true}));
    await page.settle(700);
    assert.equal(document.querySelector('#model-form [name="api_key"]').disabled, false);
    assert.match(clean(document.querySelector('#model-key-hint')), /کلید API لازم است/);
    assert.equal(document.querySelector('#model-url').value, 'https://api.openai.com/v1');
    console.log('cloud option        : key required, url', document.querySelector('#model-url').value);

    // Detection must answer truthfully either way; it must never pretend.
    // The probe walks five ports with a short timeout each, so wait for the
    // panel to reach a conclusion instead of guessing a fixed delay.
    await page.click('#detect-local-models');
    await page.waitFor(() => /پیدا شد|پیدا نشد/.test(clean(document.querySelector('#model-local-status'))),
      {timeout: 45000, label: 'local detection to finish'});
    const status = clean(document.querySelector('#model-local-status'));
    assert.ok(status, 'the detection button must always report something');
    const found = /سرور مدل لوکال پیدا شد/.test(status);
    if (found) {
      const button = document.querySelector('[data-use-local]');
      assert.ok(button, 'a detected server needs a one-click button');
      button.click();
      await page.settle(900);
      assert.equal(document.querySelector('#model-url').value, button.dataset.useLocal);
      assert.equal(document.querySelector('#model-form [name="api_key"]').disabled, true);
      console.log('detection           : found a server and applied it with one click');
    } else {
      assert.match(status, /پیدا نشد/, 'an empty result must be stated plainly');
      assert.match(status, /ollama\.com/, 'a beginner needs the install step, not just "failed"');
      console.log('detection           : nothing running, reported honestly with install steps');
    }

    console.log('\nPASS: local models work without a key and cloud models still accept one');
    process.exit(0);
  } finally {
    // The console keeps an event-stream open; closing the window alone leaves
    // the process alive, so the exit above is deliberate and the same as the
    // other jsdom scripts here.
    page.window.close();
  }
})().catch((error) => {
  console.error('FAIL:', error && error.stack || error);
  process.exit(1);
});
