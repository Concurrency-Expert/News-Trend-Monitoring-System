const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const buttons = ['light', 'dark', 'system'].map(theme => ({
  dataset: { themeOption: theme },
  attributes: {},
  addEventListener(event, callback) { this[event] = callback; },
  setAttribute(name, value) { this.attributes[name] = value; },
}));
const saved = new Map();
const events = [];
const media = { addEventListener(event, callback) { this[event] = callback; } };
const root = { dataset: { theme: 'system' } };
const context = {
  document: { documentElement: root, querySelectorAll: () => buttons },
  window: { matchMedia: () => media, dispatchEvent: event => events.push(event.type) },
  localStorage: { setItem: (key, value) => saved.set(key, value) },
  Event: class { constructor(type) { this.type = type; } },
};
const source = fs.readFileSync(path.join(__dirname, '..', 'monitor', 'static', 'monitor', 'theme.js'), 'utf8');
vm.runInNewContext(source, context);

assert.equal(buttons[2].attributes['aria-pressed'], 'true');
buttons[0].click();
assert.equal(root.dataset.theme, 'light');
assert.equal(saved.get('news-monitor-theme'), 'light');
buttons[1].click();
assert.equal(root.dataset.theme, 'dark');
assert.equal(saved.get('news-monitor-theme'), 'dark');
assert.equal(buttons[1].attributes['aria-pressed'], 'true');
const before = events.length;
media.change();
assert.equal(events.length, before);
buttons[2].click();
media.change();
assert.equal(root.dataset.theme, 'system');
assert.equal(events.length, before + 2);
console.log('Theme light/dark/system selection and persistence: OK');
