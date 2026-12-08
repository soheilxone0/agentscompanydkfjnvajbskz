/* Each employee can carry its own workflow, and the console must show and save it.
 *
 * The company proposal already returned a workflow and the console displayed
 * it, but applying the proposal dropped it and there was no way to edit it per
 * agent. This drives the real app.js: it stores a workflow through the API,
 * opens that agent's settings dialog, checks the steps are rendered, edits
 * them, submits the real form, and reads the value back from the server.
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

const AGENT = 'researcher';
const FIRST = ['Read the paper', 'Quote the sentence', 'Name the gap'];
const SECOND = 'Step A\nStep B\nStep C';

(async () => {
  const page = await boot({base, token});
  const {document, window} = page;
  try {
    await page.settle(2500);
    const dialog = document.querySelector('#dialog');
    if (dialog) {
      dialog.showModal = function () { this.open = true; };
      dialog.close = function () { this.open = false; };
    }

    const seeded = await fetch(`${base}/api/agents/${AGENT}`, {
      method: 'PATCH',
      headers: {'X-Founder-Token': token, 'Content-Type': 'application/json'},
      body: JSON.stringify({workflow: FIRST}),
    });
    assert.equal(seeded.status, 200, 'the API must accept a workflow');

    // Open the agents screen, then the settings dialog of one agent, through
    // the same delegated click handler a founder uses.
    const nav = document.querySelector('[data-view="agents"]');
    assert.ok(nav, 'the console must offer an agents screen');
    nav.click();
    await page.settle(2500);

    const button = document.querySelector(`[data-agent="${AGENT}"]`);
    assert.ok(button, 'each agent needs a settings button');
    button.click();
    await page.settle(3000);

    const form = document.querySelector('#agent-form');
    assert.ok(form, 'the agent settings form must open');
    const field = form.elements.namedItem('workflow');
    assert.ok(field, 'the agent dialog must offer a workflow field');
    assert.equal(field.value, FIRST.join('\n'), 'the saved steps must be shown in order');
    console.log('shown            :', JSON.stringify(FIRST));

    field.value = SECOND;
    form.dispatchEvent(new window.Event('submit', {bubbles: true, cancelable: true}));
    await page.settle(3000);

    const stored = await fetch(`${base}/api/agents/${AGENT}`,
      {headers: {'X-Founder-Token': token}}).then((r) => r.json());
    const saved = (stored.agent || stored).workflow;
    assert.deepEqual(saved, ['Step A', 'Step B', 'Step C'], 'the edited steps must be saved');
    console.log('saved            :', JSON.stringify(saved));

    // Restore the original so the check is repeatable on the same console.
    await fetch(`${base}/api/agents/${AGENT}`, {
      method: 'PATCH',
      headers: {'X-Founder-Token': token, 'Content-Type': 'application/json'},
      body: JSON.stringify({workflow: []}),
    });

    console.log('\nPASS: a per-agent workflow is shown, edited and saved by the console');
    process.exit(0);
  } finally {
    page.window.close();
  }
})().catch((error) => {
  console.error('FAIL:', error && error.stack || error);
  process.exit(1);
});
