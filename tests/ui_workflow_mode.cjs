/* Regression: the documented workflow must be the one the console offers.
 *
 * docs/architecture.md describes the local departmental path (ordered units,
 * manager + quality + board review before handoff). The new-project dialog
 * must offer it, select it by default, and refuse to combine it with the
 * Workspace execution mode, which the backend rejects with HTTP 409.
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
  const {document, window} = page;
  try {
    await page.settle(2500);
    // jsdom has no <dialog> modal implementation; the app only needs the
    // element to exist and to remember whether it is open.
    const dialog = document.querySelector('#dialog');
    if (dialog) {
      dialog.showModal = function () { this.open = true; };
      dialog.close = function () { this.open = false; };
    }
    await page.click('[data-action="new-project"]');
    await page.settle(1200);

    const select = document.querySelector('#project-form [name="workflow_mode"]');
    assert.ok(select, 'the project dialog must offer a workflow choice');
    const values = [...select.options].map((o) => o.value);
    assert.ok(values.includes('departmental'), `departmental missing from ${values}`);
    assert.equal(select.value, 'departmental',
      'the documented workflow must be the default, not an opt-in the founder has to discover');
    console.log('workflow options :', values.join(' , '));
    console.log('default          :', select.options[select.selectedIndex].textContent.trim());

    // departmental is a local-engine feature; the console must enforce that
    // (the API answers 409) rather than letting the founder choose a pair
    // that will fail after submission.
    const execution = document.querySelector('#project-form [name="execution_mode"]');
    if (execution) {
      execution.value = 'workspace_agents_preview';
      execution.dispatchEvent(new window.Event('change', {bubbles: true}));
      await page.settle(500);
      assert.equal(select.value, 'flat', 'Workspace must switch the workflow to flat');
      assert.equal(select.querySelector('option[value="departmental"]').disabled, true,
        'departmental must be disabled, not merely unselected');
      console.log('workspace mode   : departmental disabled and forced to flat');
    } else {
      console.log('workspace mode   : not offered by this server (nothing to check)');
    }

    console.log('\nPASS: the documented workflow is the offered default and is bounded correctly');
    process.exit(0);
  } finally {
    page.window.close();
  }
})().catch((error) => {
  console.error('FAIL:', error && error.stack || error);
  process.exit(1);
});
