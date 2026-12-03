/* Minimal jsdom harness: boots the real index.html + app.js against a live
 * console and exposes a Playwright-like `page` surface (goto, click, fill,
 * textContent, waitFor, evaluate). Used by UI regression scripts that cannot
 * download a Chromium build, so the same wiring is still exercised for real:
 * real DOM, real event handlers, real fetch against the running server.
 *
 * It is deliberately small. It does not lay out or paint, so visual results
 * must still be checked by a human; it proves behaviour, not appearance.
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
let JSDOM, VirtualConsole;
try {
  ({JSDOM, VirtualConsole} = require('jsdom'));
} catch (error) {
  // CI installs this next to playwright-core and exposes NODE_PATH; a plain
  // "Cannot find module 'jsdom'" would hide which setup step is missing.
  throw new Error("tests/jsdom_ui_harness.cjs needs the 'jsdom' package " +
    "(npm install jsdom@31 or set NODE_PATH to a directory that contains it): " + error.message);
}

const ROOT = path.resolve(__dirname, '..');

class Page {
  constructor({base, token, viewport}) {
    this.base = base.replace(/\/$/, '');
    this.token = token || '';
    this.viewport = viewport || {width: 1440, height: 1000};
    this.errors = [];
    this.consoleErrors = [];
  }

  async open() {
    const html = fs.readFileSync(path.join(ROOT, 'ai_company/ui/index.html'), 'utf8');
    const virtualConsole = new VirtualConsole();
    virtualConsole.on('jsdomError', error => this.errors.push(String(error && error.stack || error)));
    virtualConsole.on('error', (...args) => this.consoleErrors.push(args.map(String).join(' ')));
    this.dom = new JSDOM(html, {
      url: this.base + '/', runScripts: 'dangerously', pretendToBeVisual: true,
      virtualConsole,
    });
    const {window} = this.dom;
    // jsdom does not implement fetch, and any implementation it might gain
    // would not resolve the console's relative URLs. Bridge to Node's fetch.
    // Keep jsdom's FormData (the only one that can serialise a <form>), then
    // convert to Node's FormData for the real fetch call.
    const JsdomFormData = window.FormData;
    window.fetch = async (input, init = {}) => {
      const target = typeof input === 'string' && input.startsWith('/') ? this.base + input : input;
      let body = init.body;
      if (body instanceof JsdomFormData) {
        const converted = new FormData();
        for (const [key, value] of body.entries()) {
          if (value && typeof value === 'object' && 'name' in value && 'arrayBuffer' in value) {
            // Read the bytes now: jsdom's File is not a Node Blob, so it must
            // be awaited and wrapped before undici will accept it.
            const bytes = typeof value.arrayBuffer === 'function'
              ? Buffer.from(await value.arrayBuffer())
              : Buffer.from(value._buffer || []);
            converted.append(key, new Blob([bytes], {type: value.type || ''}), value.name);
          } else {
            converted.append(key, value);
          }
        }
        body = converted;
      }
      return global.fetch(target, {...init, body});
    };
    window.Headers = global.Headers;
    window.Blob = global.Blob;
    window.URL.createObjectURL = () => 'blob:jsdom/' + Math.random().toString(16).slice(2);
    window.URL.revokeObjectURL = () => {};
    window.CSS = window.CSS || {};
    window.CSS.escape = value => String(value).replace(/([^\w-])/g, '\\$1');
    window.requestAnimationFrame = fn => setTimeout(() => fn(Date.now()), 0);
    window.HTMLMediaElement.prototype.play = () => Promise.resolve();
    window.HTMLMediaElement.prototype.pause = () => {};
    window.matchMedia = window.matchMedia || (() => ({matches: false, addEventListener() {}, removeEventListener() {}}));
    // Authenticate the way the UI does: exchange the founder token for a
    // session token, then seed it exactly as the console does after login.
    if (this.token) {
      const response = await fetch(this.base + '/api/auth/session', {
        method: 'POST', headers: {'X-Founder-Token': this.token, 'Content-Type': 'application/json'},
        body: JSON.stringify({hours: 12}),
      });
      if (response.ok) {
        const session = (await response.json()).token;
        window.sessionStorage.setItem('company_session', session);
        window.localStorage.setItem('company_session', session);
      }
    }
    const script = window.document.createElement('script');
    script.textContent = fs.readFileSync(path.join(ROOT, 'ai_company/ui/app.js'), 'utf8');
    window.document.body.appendChild(script);
    this.window = window;
    this.document = window.document;
    return this;
  }

  $(selector) {
    const element = this.document.querySelector(selector);
    if (!element) throw new Error(`no element for ${selector}`);
    return element;
  }

  $$(selector) { return Array.from(this.document.querySelectorAll(selector)); }

  text(selector) { const el = this.$(selector); return (el.textContent || '').trim(); }

  html(selector) { return this.$(selector).innerHTML; }

  async click(selector) {
    const element = this.$(selector);
    element.dispatchEvent(new this.window.MouseEvent('click', {bubbles: true, cancelable: true}));
    await this.settle();
    return element;
  }

  async submit(selector) {
    const form = this.$(selector);
    form.dispatchEvent(new this.window.Event('submit', {bubbles: true, cancelable: true}));
    await this.settle();
    return form;
  }

  setValue(selector, value) {
    const element = this.$(selector);
    element.value = String(value);
    element.dispatchEvent(new this.window.Event('input', {bubbles: true}));
    element.dispatchEvent(new this.window.Event('change', {bubbles: true}));
    return element;
  }

  evaluate(code) { return this.window.eval(code); }

  async settle(ms = 300) {
    // Let pending promises/fetches and the UI's own timers progress.
    await new Promise(resolve => setTimeout(resolve, ms));
  }

  async waitFor(predicate, {timeout = 15000, interval = 150, label = 'condition'} = {}) {
    const deadline = Date.now() + timeout;
    let last;
    while (Date.now() < deadline) {
      try { last = await predicate(); if (last) return last; } catch (error) { last = error; }
      await new Promise(resolve => setTimeout(resolve, interval));
    }
    throw new Error(`timed out waiting for ${label} (last: ${last instanceof Error ? last.message : last})`);
  }

  async waitForText(selector, pattern, options = {}) {
    return this.waitFor(() => {
      const value = this.text(selector);
      return pattern.test(value) ? value : false;
    }, {...options, label: options.label || `${selector} matching ${pattern}`});
  }

  close() { if (this.dom) this.dom.window.close(); }
}

async function boot(options) {
  return new Page(options).open();
}

module.exports = {boot, Page};
