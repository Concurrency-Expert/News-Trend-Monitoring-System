const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const clock = {};
let tick;
let current = '2026-12-10T00:00:00.000Z';
class FixedDate extends Date { constructor() { super(current); } }
const document = {
  hidden: false,
  getElementById: () => clock,
  addEventListener() {},
};
const source = fs.readFileSync(path.join(__dirname, '..', 'monitor', 'static', 'monitor', 'clock.js'), 'utf8');
vm.runInNewContext(source, {
  document, Date: FixedDate, Intl,
  setInterval(callback, delay) { assert.equal(delay, 1000); tick = callback; },
});
assert.equal(clock.dateTime, current);
assert.match(clock.textContent, /^07\D00\D00$/);
current = '2026-12-10T00:00:01.000Z';
tick();
assert.equal(clock.dateTime, current);
assert.match(clock.textContent, /^07\D00\D01$/);
console.log('Live WIB clock and one-second update: OK');
