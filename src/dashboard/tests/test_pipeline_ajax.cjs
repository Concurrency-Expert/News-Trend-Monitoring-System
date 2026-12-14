const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const listeners = {};
const requests = [];
const visited = [];
const headerDate = { textContent: 'Airflow DAG' };
const feedback = { hidden: true, setAttribute() {} };
const main = {
  querySelector: () => ({}),
  addEventListener(type, listener) { listeners[type] = listener; },
  setAttribute(name, value) { this[name] = value; },
  removeAttribute(name) { delete this[name]; },
  replaceChildren(...children) { this.children = children; },
};
const location = { href: 'http://localhost:8000/pipeline/', reload() { throw new Error('Unexpected reload'); } };
const window = {
  location,
  addEventListener(type, listener) { listeners[type] = listener; },
};
const document = {
  querySelector(selector) { return selector === 'main' ? main : headerDate; },
  createElement() { return feedback; },
  body: { append() {} },
};
class MockFormData {
  constructor() {
    return [['dag', 'news_analytics_pipeline'], ['status', 'success'], ['trigger', 'scheduler']];
  }
}
class MockDOMParser {
  parseFromString(text) {
    const data = JSON.parse(text);
    return {
      getElementById() {
        return {
          dataset: { dag: data.dag, dateLabel: data.dateLabel },
          childNodes: [{ dag: data.dag }],
        };
      },
    };
  }
}
const history = {
  pushState(_state, _title, url) {
    location.href = String(url);
    visited.push(location.href);
  },
};
const source = fs.readFileSync(
  path.join(__dirname, '..', 'monitor', 'static', 'monitor', 'pipeline.js'),
  'utf8',
);
vm.runInNewContext(source, {
  document, window, history, FormData: MockFormData, DOMParser: MockDOMParser,
  URL, URLSearchParams, AbortController,
  fetch: async (url, options) => {
    requests.push({ url: String(url), options });
    const parsed = new URL(url);
    const dag = parsed.searchParams.get('dag') || '';
    return {
      ok: true,
      text: async () => JSON.stringify({ dag, dateLabel: dag ? '14 Dec 2026 05:10 UTC' : 'Airflow DAG' }),
    };
  },
});

(async () => {
  listeners.submit({
    target: { matches: () => true, action: 'http://localhost:8000/pipeline/' },
    preventDefault() {},
  });
  await new Promise(setImmediate);
  assert.equal(requests[0].options.headers['X-Requested-With'], 'XMLHttpRequest');
  assert.match(requests[0].url, /dag=news_analytics_pipeline&status=success&trigger=scheduler/);
  assert.equal(headerDate.textContent, '14 Dec 2026 05:10 UTC');
  assert.equal(visited.length, 1);
  assert.equal(feedback.hidden, true);

  listeners.click({
    target: { closest: sel => (sel === 'button.refresh-button' ? {} : null) },
    preventDefault() {},
  });
  await new Promise(setImmediate);
  assert.equal(requests.length, 2);
  assert.equal(visited.length, 1);

  listeners.click({
    target: { closest: sel => (sel === 'a.reset-link' ? { href: 'http://localhost:8000/pipeline/' } : null) },
    preventDefault() {},
  });
  await new Promise(setImmediate);
  assert.equal(headerDate.textContent, 'Airflow DAG');
  assert.equal(visited.length, 2);

  location.href = visited[0];
  listeners.popstate();
  await new Promise(setImmediate);
  assert.equal(headerDate.textContent, '14 Dec 2026 05:10 UTC');
  assert.equal(visited.length, 2);

  listeners.click({
    target: { closest: sel => (sel === 'a.stage-chip' ? { href: 'http://localhost:8000/pipeline/?article_stage=clustered' } : null) },
    preventDefault() {},
  });
  await new Promise(setImmediate);
  assert.match(requests[4].url, /article_stage=clustered/);
  assert.equal(visited.length, 3);
  console.log('Pipeline AJAX filter, stage chip, refresh, reset, and browser history: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
