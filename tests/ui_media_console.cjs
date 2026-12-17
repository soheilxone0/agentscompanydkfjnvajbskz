/* Regression for the founder media studio panel.
 *
 * It boots the real index.html + app.js in jsdom against a running console and
 * drives the panel exactly as a founder would: pick a project, let an agent
 * propose a spec, approve it, and read the finished artefact back through the
 * authenticated download route. Nothing is stubbed inside the app: the HTTP
 * calls, the job store and the ComfyUI client are the real ones.
 *
 * A Chromium download is not always available in this environment, so the
 * harness is jsdom. That proves behaviour and wiring; it does not prove that
 * anything looks right on screen, which still needs a human.
 *
 * Environment: COMPANY_UI_URL (default http://127.0.0.1:8088),
 * COMPANY_FOUNDER_TOKEN (required). Exit code 0 means every assertion held.
 */
'use strict';
const assert = require('node:assert/strict');
const {boot} = require('./jsdom_ui_harness.cjs');

const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
// The script needs a console that can actually generate. A CI job without a
// fake ComfyUI sets this to say so explicitly; silently passing would hide a
// regression in the panel itself.
const expectMedia = process.env.COMPANY_EXPECT_MEDIA === '1';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN to a disposable console token');

async function api(page, path) {
  const response = await fetch(base + path, {headers: {'X-Founder-Token': token}});
  const text = await response.text();
  assert.equal(response.status, 200, `${path}: HTTP ${response.status} ${text.slice(0, 200)}`);
  return JSON.parse(text);
}

(async () => {
  const status = await (await fetch(base + '/api/media', {headers: {'X-Founder-Token': token}})).json();
  if (!status.enabled) {
    // A console without media enabled is a valid deployment. Say so instead of
    // pretending the panel passed.
    const note = 'media studio is disabled on this console (COMPANY_MEDIA_ENABLED is not true)';
    if (expectMedia) throw new Error('expected a media-capable console, but ' + note);
    console.log('SKIP: ' + note);
    return;
  }

  const page = await boot({base, token});
  try {
    await page.settle(2500);
    assert.equal(page.evaluate('!!state.token'), true, 'the console never accepted the founder session');

    await page.click('[data-view="media"]');
    await page.waitForText('#media-status', /در دسترس|پاسخ نداد|فعال/, {timeout: 20000, label: 'media status line'});
    const statusLine = page.text('#media-status');
    assert.match(statusLine, /در دسترس/, `ComfyUI is not reachable from the console: ${statusLine}`);
    assert.equal(page.evaluate('state.view'), 'media');

    const projects = page.$$('#media-project option').map(o => o.value).filter(Boolean);
    assert.ok(projects.length, 'the project picker offered nothing to choose');
    page.$('#media-project').value = projects[0];
    page.$('#media-project').dispatchEvent(new page.window.Event('change', {bubbles: true}));
    await page.settle(400);

    const agents = page.$$('#media-agent option').map(o => o.value).filter(Boolean);
    assert.ok(agents.length, 'the agent picker offered nobody on this project');
    // Every offered agent must already be a project member, otherwise the
    // founder only discovers the mismatch after approving.
    const project = (await api(page, '/api/projects')).projects.find(p => p.project_id === projects[0]);
    for (const agentId of agents) {
      assert.ok((project.team || []).includes(agentId),
        `the picker offered ${agentId}, who is not on project ${project.project_id}`);
    }

    // A member who has not passed readiness cannot start work; make that
    // explicit here so the assertion below is about the panel, not the gate.
    const readiness = await api(page, `/api/agents/${agents[0]}/readiness`);
    if (!readiness.ready) {
      const retry = await fetch(`${base}/api/agents/${agents[0]}/readiness/retry`, {
        method: 'POST', headers: {'X-Founder-Token': token, 'Content-Type': 'application/json'},
        body: '{}'});
      assert.equal(retry.status, 200, `readiness retry failed: ${(await retry.text()).slice(0, 300)}`);
    }

    const before = page.$$('[data-media-job]').length;
    page.$('[name=kind]').value = 'image';
    page.$('[name=agent_id]').value = agents[0];
    page.$('[name=width]').value = '512';
    page.$('[name=height]').value = '512';
    page.$('[name=brief]').value = 'jsdom regression: a plain gray test square';
    await page.submit('#media-form');
    await page.waitFor(() => page.$$('[data-media-job]').length > before,
      {timeout: 30000, label: 'a new prepared job card'});
    assert.match(page.text('#media-proposal'), /آمادهٔ تأیید/,
      'the panel did not say the proposal is waiting for approval');
    assert.match(page.text('#media-proposal'), /هیچ اجرایی انجام نشده/,
      'the panel must be explicit that nothing has run yet');

    const prepared = page.$$('[data-media-job]').find(row => /آمادهٔ تأیید/.test(row.textContent));
    assert.ok(prepared, 'no job card is in the prepared state');
    const startButton = prepared.querySelector('[data-media-start]');
    assert.ok(startButton, 'the prepared job has no approval button');

    startButton.dispatchEvent(new page.window.MouseEvent('click', {bubbles: true, cancelable: true}));
    const done = await page.waitFor(() => {
      const row = page.$$('[data-media-job]').find(r => r.dataset.mediaJob === prepared.dataset.mediaJob);
      if (!row) return false;
      if (/ناموفق|متوقف/.test(row.textContent)) {
        throw new Error('the job failed: ' + row.textContent.replace(/\s+/g, ' ').slice(0, 300));
      }
      return /تکمیل‌شده/.test(row.textContent) ? row : false;
    }, {timeout: 120000, label: 'a completed media job'});

    const jobId = done.dataset.mediaJob;
    const job = (await api(page, `/api/media/jobs/${jobId}`)).job;
    assert.equal(job.status, 'completed');
    assert.ok(job.files.length, 'a completed job reported no files');

    // The preview must load the bytes through an authenticated fetch, not by
    // pointing an <img src> at a route that requires a header.
    const preview = await page.waitFor(() => {
      const box = page.$$(`[data-media-preview="${jobId}"] img`)[0];
      return box && box.getAttribute('src') ? box : false;
    }, {timeout: 30000, label: 'an authenticated image preview'});
    assert.match(preview.getAttribute('src'), /^blob:/,
      'the preview is not a blob URL, so it cannot carry the founder token');
    assert.ok(page.$$(`[data-media-download="${jobId}"]`).length, 'the result has no download button');

    const downloaded = await fetch(`${base}/api/media/jobs/${jobId}/file/${encodeURIComponent(job.files[0])}`,
      {headers: {'X-Founder-Token': token}});
    assert.equal(downloaded.status, 200);
    const bytes = Buffer.from(await downloaded.arrayBuffer());
    assert.ok(bytes.length > 500, `the downloaded file is suspiciously small (${bytes.length} bytes)`);
    assert.equal(bytes.subarray(1, 4).toString('ascii'), 'PNG', 'the served file is not a PNG');

    assert.deepEqual(page.errors, [], 'the page raised uncaught errors');
    console.log(`PASS: media panel approved and completed ${jobId} ` +
      `(${job.files[0]}, ${bytes.length} bytes, ${job.elapsed_seconds ?? '?'}s)`);
    // The console schedules its own refresh/stream timers; closing the window
    // stops them, and exiting explicitly keeps the harness from idling.
    page.window.close();
    process.exit(0);
  } finally {
    page.close();
  }
})().catch(error => {
  console.error('FAIL:', error && error.stack || error);
  process.exit(1);
});
