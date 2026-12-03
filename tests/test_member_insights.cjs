'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const script=fs.readFileSync(path.join(__dirname,'../app/static/member-insights.js'),'utf8');
const context={};vm.createContext(context);vm.runInContext(script+'\nglobalThis.insights=MemberInsights',context);
const insights=context.insights;
const data={date_to:'2026-12-02',entries:[{date:'2026-12-01',count:1},{date:'2026-12-02',count:4},{date:'2025-01-01',count:500}]};
for(const span of [30,90,365]){
  const model=insights.calendar(data,'2026-12-02',span),html=insights.graph(data,'2026-12-02',span);
  assert.equal(model.rows.length,span);assert.equal(model.total,5);assert.equal(model.active,2);
  assert.equal((html.match(/data-insight-day=/g)||[]).length,span);
  assert.equal((html.match(/data-level="\d" tabindex="0"/g)||[]).length,1,'one keyboard entry into the contribution days');
  assert.match(html,/data-level="1"/);assert.match(html,/data-level="4"/);
  assert.match(html,/2026-12-01 · 1次报名/);assert.match(html,/2026-12-02 · 4次报名/);
  assert.ok(!html.includes('2025-01-01'));
}
const leap=insights.calendar({date_to:'2024-03-01',entries:[{date:'2024-02-29',count:2}]},'2024-03-01',30);
assert.equal(leap.rows.filter(row=>row.date==='2024-02-29').length,1);assert.equal(leap.total,2);
const empty=insights.graph({date_to:'2026-12-02',entries:[]},'2026-12-02');
assert.equal((empty.match(/data-level="0" tabindex/g)||[]).length,365);
const rendered=insights.render({summary:{registrations:10,guests:3,played:0},insights:{...data,active_days:2,venues:[{name:'<img src=x onerror=1>',count:5}],weekdays:[]},match_insights:{by_discipline:[],sources:{}},upcoming:[]},'2026-12-02');
assert.ok(!rendered.includes('<img'));assert.ok(rendered.includes('&lt;img'));
assert.match(rendered,/<dd>7<\/dd>/);assert.match(rendered,/暂无待参加的活动/);assert.match(rendered,/还没有已完成的对局/);
assert.ok(!/fetch\(|XMLHttpRequest|\/api\//.test(script),'presentation must not fetch another identity or unbounded history');
console.log('Member insights: bounded calendar, true counts, leap dates, empty state and escaped labels passed.');
