import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = resolve(fileURLToPath(new URL('../', import.meta.url)));
const mimeTypes = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.svg': 'image/svg+xml',
};
let server;
let browser;
let url;

if (process.env.GAME_URL) {
  const testUrl = new URL(process.env.GAME_URL);
  testUrl.searchParams.set('debug', '1');
  url = testUrl.toString();
} else {
  server = createServer(async (request, response) => {
    try {
      const pathname = decodeURIComponent(new URL(request.url || '/', 'http://127.0.0.1').pathname);
      const relative = pathname.replace(/^\/+/, '') || 'index.html';
      const filename = resolve(root, relative);
      if (filename !== root && !filename.startsWith(`${root}${sep}`)) {
        response.writeHead(403).end('Forbidden');
        return;
      }
      const body = await readFile(filename);
      response.writeHead(200, { 'content-type': mimeTypes[extname(filename)] || 'application/octet-stream' });
      response.end(body);
    } catch {
      response.writeHead(404).end('Not found');
    }
  });
  await new Promise((resolveListen, rejectListen) => {
    server.once('error', rejectListen);
    server.listen(0, '127.0.0.1', resolveListen);
  });
  url = `http://127.0.0.1:${server.address().port}/?debug=1`;
}

try {
  browser = await chromium.launch({
    headless: true,
    ...(process.env.CHROMIUM_EXECUTABLE_PATH ? { executablePath: process.env.CHROMIUM_EXECUTABLE_PATH } : {}),
    ...(process.env.CHROMIUM_ARGS ? { args: JSON.parse(process.env.CHROMIUM_ARGS) } : {}),
  });
  const page = await browser.newPage({ viewport: { width: 1024, height: 900 } });
  const pageErrors = [];
  const consoleErrors = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text());
  });

  await page.goto(url, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => Boolean(window.__WORLD_11_TEST__));
  assert.equal(await page.title(), 'World 1-1 — Mushroom Trail');
  assert.equal(await page.locator('#overlay').isVisible(), true, 'title overlay should be visible');
  assert.equal(await page.locator('#time').innerText(), '400', 'timer begins at 400');

  await page.locator('#start-button').click();
  await page.waitForTimeout(100);
  let state = await page.evaluate(() => window.__WORLD_11_TEST__.snapshot());
  assert.equal(state.status, 'playing', 'start button begins the game');
  const startX = state.x;

  await page.keyboard.down('ArrowRight');
  await page.waitForTimeout(300);
  await page.keyboard.up('ArrowRight');
  state = await page.evaluate(() => window.__WORLD_11_TEST__.snapshot());
  assert.ok(state.x > startX + 20, `right key moves the player (${startX} -> ${state.x})`);

  await page.evaluate(() => {
    window.__WORLD_11_TEST__.placePlayer(30 * 16, 8 * 16);
  });
  await page.waitForTimeout(80);
  state = await page.evaluate(() => window.__WORLD_11_TEST__.snapshot());
  assert.ok(state.coins >= 1, 'touching a field coin increments the coin counter');
  assert.ok(state.score >= 200, 'collecting a field coin adds score');

  await page.evaluate(() => {
    const debug = window.__WORLD_11_TEST__;
    debug.placePlayer(16 * 16, 10 * 16, true);
    debug.jump();
  });
  await page.waitForTimeout(120);
  state = await page.evaluate(() => window.__WORLD_11_TEST__.snapshot());
  assert.ok(state.usedQuestionBlocks >= 1, 'jumping into a question block spends it');
  assert.ok(state.score >= 400, 'question-block reward updates score');

  await page.waitForTimeout(950);
  state = await page.evaluate(() => window.__WORLD_11_TEST__.snapshot());
  assert.ok(state.time <= 399, 'countdown advances while playing');
  assert.equal(await page.locator('#overlay').isVisible(), false, 'overlay stays hidden during play');
  assert.deepEqual(pageErrors, [], `page errors: ${pageErrors.join('; ')}`);
  assert.deepEqual(consoleErrors, [], `console errors: ${consoleErrors.join('; ')}`);

  console.log('PASS: browser load, controls, coin pickup, question-block hit, timer, and clean console');
} finally {
  if (browser) await browser.close();
  if (server) await new Promise((resolveClose) => server.close(resolveClose));
}
