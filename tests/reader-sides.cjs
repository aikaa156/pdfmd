// Bind along the left edge of the sheet as seen in the preview. The Windows
// driver always receives portrait paper, even for a landscape booklet.
const assert = require("node:assert/strict");
global.window = {};
require("../gui/web/js/reader-printer.js");
const plan = window.readerSides;
assert.equal(typeof plan, "function", "Reader must plan physical sides before submitting any job");
const rear = {feed:"rear",rotate:false}, drawer = {feed:"drawer",rotate:true};
const pages = items => items.map(item => item.page || 0);
assert.deepEqual(pages(plan(3,2,false,null,false).fronts), [1,2,3,1,2,3]);
assert.deepEqual(pages(plan(3,2,true,null,false).fronts), [1,2,3,0,1,2,3,0]);
const hand = plan(5,1,true,rear,false);
assert.deepEqual(pages(hand.fronts),[1,3,5]);
assert.deepEqual(pages(hand.backs),[2,4,0]);
assert.deepEqual(pages(plan(5,1,true,drawer,false).backs),[0,4,2]);
assert.equal(plan(4,1,true,rear,true).backs[0].rotate,true);
assert.equal(plan(4,1,true,drawer,true).backs[0].rotate,false);
assert.equal(plan(4,1,true,null,true).fronts[1].rotate,true);
assert.throws(()=>plan(5000,99,true,rear,false),RangeError);
console.log("Print order, blank backs, landscape binding and job limits passed");
