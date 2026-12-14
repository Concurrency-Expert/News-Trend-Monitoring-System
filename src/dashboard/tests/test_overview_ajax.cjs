const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const listeners = {};
const requests = [];
const visited = [];
const headerDate = {};
const feedback = { hidden: true, setAttribute() {} };
const main = {
  querySelector: () => ({}),
  addEventListener(type, listener) { listeners[type] = listener; },
  setAttribute(name, value) { this[name] = value; },
  removeAttribute(name) { delete this[name]; },
  replaceChildren(...children) { this.children = children; },
};
const location = { href: 'http://localhost:8000/', reload() { throw new Error('Unexpected reload'); } };
const window = {
  location,
  renderNewsVolumeChart() { this.chartDraws = (this.chartDraws || 0) + 1; },
  addEventListener(type, listener) { listeners[type] = listener; },
};
const document = {
  querySelector(selector) { return selector === 'main' ? main : headerDate; },
  createElement() { return feedback; },
  body: { append() {} },
};
class MockFormData {
  constructor() { return [['date', '2026-12-09'], ['source', 'Kompas.com']]; }
}
class MockDOMParser {
  parseFromString(text) {
    const day = JSON.parse(text).day;
    return { getElementById() {
      return { dataset: { day, dateLabel: `${day} UTC` }, childNodes: [{ day }] };
    } };
  }
}
const history = {
  pushState(_state, _title, url) {
    location.href = String(url);
    visited.push(location.href);
  },
};
const source = fs.readFileSync(path.join(__dirname, '..', 'monitor', 'static', 'monitor', 'overview.js'), 'utf8');
vm.runInNewContext(source, {
  document, window, history, FormData: MockFormData, DOMParser: MockDOMParser,
  URL, URLSearchParams, AbortController,
  fetch: async (url, options) => {
    requests.push({ url: String(url), options });
    return { ok: true, text: async () => JSON.stringify({ day: new URL(url).searchParams.get('date') || '2026-12-10' }) };
  },
});

(async () => {
  listeners.submit({
    target: { matches: () => true, action: 'http://localhost:8000/' },
    preventDefault() {},
  });
  await new Promise(setImmediate);
  assert.equal(requests[0].options.headers['X-Requested-With'], 'XMLHttpRequest');
  assert.match(requests[0].url, /date=2026-12-09&source=Kompas.com/);
  assert.equal(headerDate.dateTime, '2026-12-09');
  assert.equal(main.children[0].day, '2026-12-09');
  assert.equal(window.chartDraws, 1);
  assert.equal(visited.length, 1);
  assert.equal(feedback.hidden, true);

  listeners.click({ target: { closest: () => ({ href: 'http://localhost:8000/' }) }, preventDefault() {} });
  await new Promise(setImmediate);
  assert.equal(headerDate.dateTime, '2026-12-10');
  assert.equal(visited.length, 2);

  location.href = visited[0];
  listeners.popstate();
  await new Promise(setImmediate);
  assert.equal(headerDate.dateTime, '2026-12-09');
  assert.equal(visited.length, 2);
  assert.equal(window.chartDraws, 3);
  console.log('AJAX filter, reset, chart redraw, and browser history: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
