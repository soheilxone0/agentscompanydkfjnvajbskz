/* Self-test for tests/jsdom_ui_harness.cjs.
 *
 * The harness is what proves the console panels are wired, so a silent break in
 * the harness would make those tests meaningless. This boots the console
 * against a tiny in-process stub server and asserts the harness's own
 * primitives (relative fetch, form serialisation, clicks, waits).
 *
 * It is NOT a UI test: it uses a deliberately fake page so it proves nothing
 * about the real application. Run: node tests/ui_harness_selftest.cjs
 */
'use strict';
const assert = require('node:assert/strict');
const http = require('node:http');
const {boot} = require('./jsdom_ui_harness.cjs');

const received = [];
const server = http.createServer((request, response) => {
  let body = '';
  request.on('data', chunk => { body += chunk; });
  request.on('end', () => {
    received.push({url: request.url, method: request.method,
                   contentType: request.headers['content-type'] || '', body});
    response.setHeader('content-type', 'application/json');
    if (request.url === '/api/auth/session') {
      response.end(JSON.stringify({token: 'stub-session'}));
    } else if (request.url === '/api/config') {
      response.end(JSON.stringify({simulated: true, requires_founder_token: true,
                                   document_extensions: ['.txt', '.pdf'], ocr: {enabled: false}}));
    } else if (request.url === '/api/echo') {
      response.end(JSON.stringify({ok: true, echoed: body}));
    } else {
      response.end(JSON.stringify({ok: true, jobs: []}));
    }
  });
});

(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  const page = await boot({base, token: 'stub-founder-token'});
  try {
    await page.settle(400);
    // 1. The session token from the stub reached sessionStorage, so the harness
    //    authenticates the way the console does.
    assert.equal(page.evaluate("sessionStorage.getItem('company_session')"), 'stub-session');

    // 2. Relative URLs resolve against the console, not against nothing.
    const echo = await page.evaluate(`(async()=>await api('/api/echo',{method:'POST',body:JSON.stringify({a:1})}))()`);
    assert.equal(echo.ok, true);
    assert.match(received.find(r => r.url === '/api/echo').body, /"a":1/);

    // 3. File bytes and filename survive the bridge. The console builds its
    //    upload body with explicit append() (jsdom's FormData(form) cannot take
    //    a synthetic file list at all, which is a jsdom limit, not an app one).
    const serialised = await page.evaluate(`(async()=>{
      const file = new File([new Uint8Array([80,78,71])], 'tiny.png', {type: 'image/png'});
      const body = new FormData(); body.append('file', file); body.append('kind', 'image');
      const response = await fetch('/api/echo', {method:'POST', body});
      return await response.text();
    })()`);
    assert.match(serialised, /tiny\.png/, 'the uploaded filename was lost in the bridge');

    // 4. Plain fields from the same form still arrive.
    assert.match(serialised, /"kind":"image"|name=\\"kind\\"[\s\S]*?image/,
                 'a normal form field was lost');

    // 5. waitFor fails loudly rather than hanging forever.
    await assert.rejects(page.waitFor(() => false, {timeout: 300, interval: 50, label: 'never'}),
                         /timed out waiting for never/);
    assert.doesNotThrow(() => page.$('#knowledge-upload'));
    assert.throws(() => page.$('#does-not-exist'), /no element/);
    console.log('PASS: jsdom harness primitives (session, relative fetch, form data, waits)');
    page.window.close();
    process.exit(0);
  } finally {
    server.close();
  }
})().catch(error => {
  console.error('FAIL:', error && error.stack || error);
  server.close();
  process.exit(1);
});
