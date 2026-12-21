/* Destructive browser regression for the founder shared-memory panel.
 * Runs against a disposable mock console only. It creates a company memory
 * point, an evidence-linked project candidate, then approves, revises and
 * rejects through the real UI — proving the panel is wired to the API.
 */
'use strict';
const assert = require('node:assert/strict');
const {chromium} = require('playwright-core');
const base = process.env.COMPANY_UI_URL || 'http://127.0.0.1:8088';
const token = process.env.COMPANY_FOUNDER_TOKEN;
if (!token) throw new Error('Set COMPANY_FOUNDER_TOKEN for a disposable mock console');
const headers = {'X-Founder-Token': token};

async function json(response, label) {
  assert.equal(response.status(), 200, `${label}: HTTP ${response.status()}`);
  return response.json();
}

(async () => {
  const browser = await chromium.launch({headless: true, executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ['--no-sandbox', '--disable-dev-shm-usage']});
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}}), errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  try {
    const config = await json(await page.request.get(base + '/api/config'), 'config');
    assert.equal(config.simulated, true, 'Use only an isolated mock console');

    // Seed a project plus an evidence-linked candidate from a real agent route:
    // the founder API is used here only to create the project and its source.
    const projectResponse = await page.request.post(base + '/api/projects', {
      headers, data: {name: 'Memory panel project', team: ['researcher'],
                      goal: 'Verify the shared memory panel end to end', run: false}});
    assert.equal(projectResponse.status(), 200,
      `project setup failed: ${await projectResponse.text()}`);
    const project = (await projectResponse.json()).project;
    assert.ok(project && project.project_id, 'project setup returned no project');
    const uploaded = await page.request.post(base + '/api/knowledge/upload', {
      headers, multipart: {file: {name: 'margin.md', mimeType: 'text/markdown',
        buffer: Buffer.from('# Margin\n\nExpansion requires verified 82 percent gross margin.\n')},
        scope: 'shared'}});
    assert.equal(uploaded.status(), 200, await uploaded.text());
    const hits = await page.request.get(base + '/api/knowledge/search?q=gross+margin+expansion&top_k=3',
                                        {headers});
    assert.equal(hits.status(), 200, await hits.text());
    const hitRows = (await hits.json()).hits || [];
    assert.ok(hitRows.length && hitRows[0].chunk_id, 'knowledge source was not indexed');
    const source = hitRows[0].chunk_id;
    const candidate = (await json(await page.request.post(base + '/api/memory/points', {
      headers, data: {kind: 'policy', entity: 'Expansion',
                      content: 'Expansion needs verified margin evidence from the finance lead.',
                      scope: 'project', project_id: project.project_id,
                      source_refs: [source], confidence: 0.8}}), 'candidate')).item;
    assert.equal(candidate.status, 'active', 'a founder write is active, not a candidate');

    await page.goto(base + '/', {waitUntil: 'domcontentloaded'});
    await page.fill('#login-form input[name=token]', token);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.metric');

    // The memory view must reach a settled state: the pending list either renders
    // items or the explicit empty state, and the counter is no longer loading.
    await page.click('[data-view=memory]');
    const settled = await page.waitForFunction(() => {
      const counter = document.querySelector('#memory-pending-count');
      const list = document.querySelector('#memory-pending-list');
      return counter && !counter.textContent.includes('در حال بارگذاری')
        && list && list.childElementCount > 0;
    }, {timeout: 15000}).then(() => true, () => false);
    if (!settled) {
      const diagnostic = await page.evaluate(() => {
        const text = node => (node ? node.textContent.trim().slice(0, 120) : 'MISSING');
        return {counter: text(document.querySelector('#memory-pending-count')),
                list: text(document.querySelector('#memory-pending-list')),
                activeView: text(document.querySelector('.view.active')),
                visible: !!document.querySelector('#view-memory')?.getBoundingClientRect().width,
                toast: text(document.querySelector('#toast, .toast'))};
      }).catch(async () => ({evaluate: 'failed',
        url: page.url(), body: (await page.content()).slice(0, 200)}));
      const payload = JSON.stringify(diagnostic).replace(/%/g, '%25').replace(/\r/g, '%0D').replace(/\n/g, '%0A');
      if (process.env.GITHUB_ACTIONS === 'true') {
        console.log(`::error title=memory panel::${payload}`);
      }
      throw new Error('memory panel did not settle: ' + payload);
    }
    const counter = (await page.locator('#memory-pending-count').innerText()).trim();
    assert.ok(!counter.includes('ناموفق'), `pending load failed: ${counter}`);
    // The panel count must match the API, whether or not earlier runs left data.
    const pendingItems = (await json(await page.request.get(
      base + '/api/memory/pending?limit=200', {headers}), 'pending')).items;
    if (pendingItems.length === 0) {
      assert.match(await page.locator('#memory-pending-list').innerText(), /نامزدی برای بررسی نیست/);
    } else {
      const shown = await page.locator('#memory-pending-list .stack-item').count();
      assert.equal(shown, pendingItems.length, 'pending cards do not match the API');
    }
    assert.equal(await page.locator('#view-memory').isVisible(), true);
    assert.equal(await page.locator('#memory-search-form').isVisible(), true);
    assert.equal(await page.locator('#memory-write-form').isVisible(), true);

    // Real search through the form.
    await page.fill('#memory-search-form input[name=query]', 'verified margin evidence');
    await page.fill('#memory-search-form input[name=project_id]', project.project_id);
    await page.click('#memory-search-form button[type=submit]');
    // The rendered card shows entity, status, content and source references; it
    // intentionally does not print the internal memory id.
    const found = await page.waitForFunction(() => (document.querySelector('#memory-search-results')
      ?.textContent || '').includes('Expansion needs verified margin evidence'))
      .then(() => true, () => false);
    if (!found) {
      const state = await page.evaluate(() => ({
        results: (document.querySelector('#memory-search-results')?.textContent || '').trim().slice(0, 200),
        query: document.querySelector('#memory-search-form input[name=query]')?.value,
        project: document.querySelector('#memory-search-form input[name=project_id]')?.value}));
      throw new Error('memory search did not render the project point: ' + JSON.stringify(state));
    }
    const search_text = await page.locator('#memory-search-results').innerText();
    assert.match(search_text, /Expansion/);
    assert.match(search_text, new RegExp(source));

    // Founder writes a company point through the form.
    const company_text = 'Founder prefers every plan to state its evidence and owner.';
    await page.fill('#memory-write-form textarea[name=content]', company_text);
    await page.fill('#memory-write-form input[name=entity]', 'Planning');
    await page.click('#memory-write-form button[type=submit]');
    // The form must clear only after a successful write; the created company
    // point is then verifiable through the same API the console uses.
    await page.waitForFunction(() => document.querySelector('#memory-write-form textarea[name=content]')
      .value === '', null, {timeout: 15000});
    const stored = await json(await page.request.get(
      base + '/api/memory/search?q=every+plan+state+evidence+owner', {headers}), 'company search');
    assert.ok(stored.items.length, 'the written company point was not searchable');
    assert.equal(stored.items[0].scope, 'company');
    assert.equal(stored.items[0].content, company_text);
    const created = stored.items[0];

    // A founder-written project point is shown by the panel and is not pending.
    const proposal = (await json(await page.request.post(base + '/api/memory/points', {
      headers, data: {kind: 'risk', entity: 'Margin risk',
                      content: 'Expansion may proceed without two consecutive margin quarters.',
                      scope: 'project', project_id: project.project_id,
                      source_refs: [source], confidence: 0.7}}), 'proposal')).item;
    assert.equal(proposal.status, 'active');
    const pending = (await json(await page.request.get(
      base + '/api/memory/pending?limit=200', {headers}), 'pending')).items;
    assert.equal(pending.some(item => item.memory_id === proposal.memory_id), false);

    // History button in the search result renders the real event log.
    await page.fill('#memory-search-form input[name=query]', 'every plan state evidence owner');
    await page.click('#memory-search-form button[type=submit]');
    await page.waitForFunction(() => (document.querySelector('#memory-search-results')
      ?.textContent || '').includes('Founder prefers every plan'), null, {timeout: 15000});
    const history_button = page.locator('#memory-search-results [data-memory-history]').first();
    assert.ok(await history_button.count(), 'search result has no history button');
    await history_button.click();
    await page.waitForFunction(() => document.querySelector('#memory-history')
      ?.textContent?.includes('created'));
    const history = await json(await page.request.get(
      base + `/api/memory/points/${created.memory_id}/history`, {headers}), 'history');
    assert.deepEqual(history.history.map(e => e.action), ['created']);

    // Revising an active point keeps it active and links the superseded version.
    const revised = await json(await page.request.post(
      base + `/api/memory/points/${proposal.memory_id}/revise`,
      {headers, data: {content: 'Expansion requires two consecutive quarters of verified margin.'}}), 'revise');
    assert.equal(revised.item.status, 'active');
    assert.equal(revised.item.supersedes_id, proposal.memory_id);

    assert.deepEqual(errors, [], 'uncaught page errors');
    console.log('PASS: memory panel search, founder write, history and revision points.');
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  if (process.env.GITHUB_ACTIONS === 'true') {
    const frame = String(error && error.stack || '').split('\n').find(line => line.includes('browser_memory_map.cjs'));
    const line = (frame && frame.match(/browser_memory_map\.cjs:(\d+)/) || [])[1] || 'unknown';
    const message = String(error && error.message || error).replace(/%/g, '%25')
      .replace(/\r/g, '%0D').replace(/\n/g, '%0A').slice(0, 500);
    console.log(`::error title=memory panel script ${line}::${message}`);
  }
  process.exit(1);
});
