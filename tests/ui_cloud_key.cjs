/* Regression: the cloud path — a base URL plus an API key — must work end to
 * end through the console, including the two mistakes a beginner makes.
 *
 * This drives the same calls the UI makes (discover, save, test) rather than
 * asserting on rendered text alone, so a broken credential binding, a lost
 * key, or a rejected paste artifact fails here.
 *
 * Environment: COMPANY_UI_URL (default http://127.0.0.1:8088),
 * COMPANY_FOUNDER_TOKEN (required), COMPANY_TEST_PROVIDER_URL (optional; a
 * stand-in OpenAI-compatible provider that requires this key).
 */
'use strict';
const assert = require('node:assert/strict');
const {boot} = require('./jsdom_ui_harness.cjs');

const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN to a disposable console token');
const providerUrl = process.env.COMPANY_TEST_PROVIDER_URL;
const providerKey = process.env.COMPANY_TEST_PROVIDER_KEY;
const clean = (el) => (el?.textContent || '').replace(/\s+/g, ' ').trim();

(async () => {
  const page = await boot({base, token});
  const {document, window} = page;
  try {
    await page.settle(2500);
    await page.click('[data-view="models"]');
    await page.settle(1800);

    const form = document.querySelector('#model-form');
    // The key field must be available for a cloud provider.
    document.querySelector('#model-provider').value = 'openai-compatible';
    document.querySelector('#model-provider').dispatchEvent(new window.Event('change', {bubbles: true}));
    await page.settle(500);
    assert.equal(form.elements.namedItem('api_key').disabled, false);

    if (!providerUrl || !providerKey) {
      // No stand-in provider on this machine (the Windows runner has none).
      // The backend half of this flow is covered by
      // tests/test_model_discovery.py, so skipping here hides nothing.
      console.log('SKIP: set COMPANY_TEST_PROVIDER_URL and COMPANY_TEST_PROVIDER_KEY to exercise a live provider');
      process.exit(0);
    }

    // 1. A wrong key must be refused with an explanation, not a crash.
    document.querySelector('#model-url').value = providerUrl;
    form.elements.namedItem('api_key').value = 'definitely-wrong-key';
    document.querySelector('#discover-models').click();
    await page.waitFor(() => /401|پذیرفته نشد/.test(clean(document.querySelector('#model-discovery-status'))),
      {timeout: 25000, label: 'a rejection for the wrong key'});
    console.log('wrong key          :', clean(document.querySelector('#model-discovery-status')).slice(0, 90));
    assert.match(clean(document.querySelector('#model-discovery-status')), /401/);

    // 2. A correct key pasted with the artifacts providers leave behind
    //    (trailing newline, Persian digits) must be accepted.
    form.elements.namedItem('api_key').value = '  ' + providerKey.replace(/[0-9]/g,
      (d) => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]) + '  \n';
    document.querySelector('#discover-models').click();
    await page.waitFor(() => document.querySelector('#model-discovered').options.length > 1,
      {timeout: 25000, label: 'a model list for the pasted key'});
    const models = [...document.querySelector('#model-discovered').options].map((o) => o.value).filter(Boolean);
    console.log('pasted key         :', models.length, 'models ->', models.join(' , '));
    assert.ok(models.length > 0);

    // 3. Save it and test the saved connection.
    const pick = document.querySelector('#model-discovered');
    pick.value = models[0];
    pick.dispatchEvent(new window.Event('change', {bubbles: true}));
    await page.settle(400);
    document.querySelector('#model-form button[type="submit"]').click();
    await page.settle(3500);
    document.querySelector('#test-model').click();
    // The panel first shows "checking...", so wait for a verdict, not for text.
    await page.waitFor(() => /اتصال مدل موفق بود|اتصال ناموفق/.test(
      clean(document.querySelector('#model-test-result'))),
      {timeout: 25000, label: 'a verdict from the saved connection test'});
    const result = clean(document.querySelector('#model-test-result'));
    console.log('saved connection   :', result.slice(0, 100));
    assert.match(result, /اتصال مدل موفق بود/, 'the saved key must still work after saving');

    // 4. A pasted endpoint (instead of a base URL) is corrected visibly.
    document.querySelector('#model-url').value = providerUrl.replace(/\/+$/, '') + '/models';
    form.elements.namedItem('api_key').value = providerKey;
    document.querySelector('#discover-models').click();
    await page.waitFor(() => /آدرس درست/.test(clean(document.querySelector('#model-discovery-status'))),
      {timeout: 25000, label: 'the URL correction notice'});
    console.log('endpoint pasted    :', clean(document.querySelector('#model-discovery-status')).slice(0, 90));
    console.log('\nPASS: URL + key -> list -> save -> test, and both common mistakes handled');
    process.exit(0);
  } finally {
    page.window.close();
  }
})().catch((error) => {
  console.error('FAIL:', error && error.stack || error);
  process.exit(1);
});
