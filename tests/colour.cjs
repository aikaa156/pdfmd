const assert = require('node:assert/strict');
const words = require('../gui/web/words/en.json');
require('../gui/web/js/colour.js');
const c = globalThis.AppColour;
c.configure(words.colour);
assert.equal(c.grid().length,8);
assert.equal(new Set(c.grid().flat()).size,96);
assert.equal(c.read('#abc'),'#AABBCC');
assert.equal(c.read('122 60 200'),'#7A3CC8');
assert.equal(c.read('rgb(122,60,200)'),'#7A3CC8');
assert.equal(c.read('not a colour'),null);
assert.equal(c.read('999 0 0'),null);
for(const hex of c.grid().flat()) {
  assert.equal(c.fromHsv(c.toHsv(hex)),hex);
  const rgb = c.toRgb(hex), split = c.toRgb(c.fromCmyk(c.toCmyk(hex)));
  assert.ok(rgb.every((v,i)=>Math.abs(v-split[i])<=2));
}
assert.ok(c.search('dark green',words.colourLibrary.colours).length);
assert.equal(c.search('green nonsuch',words.colourLibrary.colours).length,0);
