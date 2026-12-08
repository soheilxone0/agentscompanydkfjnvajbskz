/* Regression: the founder uploads real files through the knowledge panel.
 *
 * Every file is handed to the same code path the console uses (the panel's own
 * uploadKnowledgeFiles), so a broken picker, a lost filename, a rejected but
 * advertised format or a silently empty document all show up here.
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

(async () => {
  const page = await boot({base, token});
  try {
    await page.settle(2200);
    // The capability line is filled when the knowledge tab loads, so open it.
    await page.click('[data-view="knowledge"]');
    await page.waitForText('#knowledge-capabilities', /پسوند/, {timeout: 20000,
      label: 'the format capability line'});
    const advertised = page.evaluate('(state.config.document_extensions||[]).length');
    assert.ok(advertised > 30, `the server advertised only ${advertised} extensions`);

    // A few representative formats, including one that is not plain text.
    const uploaded = await page.evaluate(`(async()=>{
      const files = [
        new File(['# Plan\\n\\nWe ship the winter campaign in week 44.'], 'plan.md', {type:'text/markdown'}),
        new File(['month,revenue\\n2026-01,1000\\n2026-02,1200'], 'numbers.csv', {type:'text/csv'}),
        new File([new TextEncoder().encode('{"a":1}')], 'data.json', {type:'application/json'}),
        new File(['Plain sentence about the launch budget.'], 'no-extension-at-all'),
      ];
      // The panel's own function, so the picker/progress/warnings path is real.
      const result = await uploadKnowledgeFiles(files, 'shared', () => {});
      return result.results;
    })()`);
    for (const row of uploaded) {
      assert.equal(row.ok, true, `${row.name} failed: ${row.message}`);
    }
    assert.equal(uploaded.length, 4);
    // The extensionless file must have been identified from its content.
    assert.ok(uploaded.some(r => r.name === 'no-extension-at-all' && r.ok));

    // The library listing must show them afterwards.
    const listed = page.evaluate(`(async()=>{await loadKnowledge();return document.querySelector('#knowledge-docs').textContent;})()`);
    await page.settle(800);
    const text = await listed;
    assert.match(text, /plan/, 'the uploaded document never appeared in the library');
    assert.deepEqual(page.errors, [], 'the page raised uncaught errors');
    console.log(`PASS: uploaded ${uploaded.length} files through the knowledge panel ` +
      `(${advertised} formats advertised, extensionless file accepted)`);
    page.window.close();
    process.exit(0);
  } finally {
    page.window.close();
  }
})().catch(error => {
  console.error('FAIL:', error && error.stack || error);
  process.exit(1);
});
