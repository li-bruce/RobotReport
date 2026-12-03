/* Saved graph coordinates must stay bounded and isolated from other clubs. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
let club = 'club-a';
const storage = new Map();
const context = {
  clubIdentity: () => ({id: club}),
  localStorage: {getItem: key => storage.get(key)},
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../app/static/bot-relations.js'), 'utf8'), context);
const saved = {version: 1, positions: {'bot:a': {x: 210, y: 420}}};
storage.set(context.relationLayoutKey(), JSON.stringify(saved));
assert.equal(context.savedNodePosition('bot:a', 32, 58).x, 210);
club = 'club-b';
assert.equal(context.savedNodePosition('bot:a', 32, 58).x, 32, 'clubs cannot share coordinates');
club = 'club-a';
for (const raw of ['{', 'null', '[]', JSON.stringify({version: 1, positions: []}), 'x'.repeat(100001)]) {
  storage.set(context.relationLayoutKey(), raw);
  assert.equal(context.savedNodePosition('bot:a', 32, 58).x, 32);
}
for (const value of [{x: -20, y: 40}, {x: 6001, y: 40}, {x: '210', y: 40}, {x: 40, y: null}]) {
  storage.set(context.relationLayoutKey(), JSON.stringify({version: 1, positions: {'bot:a': value}}));
  assert.equal(context.savedNodePosition('bot:a', 32, 58).x, 32, 'invalid coordinates use the visible default');
}
storage.set(context.relationLayoutKey(), JSON.stringify(saved));
const layout = context.relationLayout([{id: 'a'}], [{id: 'hidden', archived: true}], [{id: 'g'}]);
assert.equal(layout.bots[0].x, 210);
assert.equal(layout.channels.length, 0, 'archived connections stay out of the graph');
assert.ok(layout.height >= layout.bots[0].y + 130, 'saved nodes remain inside the scrollable world');
const left = context.relationCurve({x: 30, y: 50}, {x: 600, y: 200});
const right = context.relationCurve({x: 600, y: 200}, {x: 30, y: 50});
assert.ok(left.d.startsWith('M 262 99 '));
assert.ok(right.d.startsWith('M 600 249 '));
context.localStorage.getItem = () => {throw new Error('storage disabled');};
assert.equal(context.savedNodePosition('bot:a', 32, 58).x, 32, 'storage failures preserve usable defaults');
console.log('UI graph: club isolation, bounded coordinates, malformed storage, edges and archived data passed.');
