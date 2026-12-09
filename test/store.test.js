'use strict';
/** Store 设置 revision 保护：旧回包/旧事件不能覆盖新设置。 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const code = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'store.js'), 'utf8');
const window = {};
vm.runInNewContext(code, { window, console, Object, Number, Map, Set, Error }, { filename: 'store.js' });
const Store = window.Store;

Store.set({ settings: { rev: 5, name: 'new' } });
Store.set({ settings: { rev: 4, name: 'old' } });
assert.strictEqual(Store.get('settings').name, 'new', 'stale rev must be ignored');

Store.set({ settings: { rev: 6, name: 'newer' } });
assert.strictEqual(Store.get('settings').name, 'newer', 'new rev must apply');

Store.set({ settings: { rev: 5, name: 'stale-equal' } });
assert.strictEqual(Store.get('settings').name, 'newer', 'older rev after newer ignored');

let changed = null;
Store.on('settings', (value) => { changed = value; });
Store.set({ settings: { rev: 7, name: 'event' } });
assert.strictEqual(changed.name, 'event');

console.log('  ✓ store: stale settings revisions ignored');
console.log('  ✓ store: newer settings revisions applied');
console.log('store tests passed: 2/2');
