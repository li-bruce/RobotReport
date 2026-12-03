/* Presentation contracts: exact data and business hooks survive the visual branch. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const root = path.resolve(__dirname, '..');
const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const context = {e:esc,attr:esc,num:value=>Number(value)||0,today:()=> '2026-12-02',empty:()=>'<p>empty</p>'};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(root,'app/static/calendar-visual.js'),'utf8'),context);
const plot=context.activityIntensityChart([{date:'2026-12-01',count:1},{date:'2026-12-02',count:4}]);
assert.equal((plot.match(/class="gs-heat-column"/g)||[]).length,2);
assert.equal((plot.match(/<i data-level=/g)||[]).length,14);
assert.ok(plot.includes('2026-12-01 · 1人'));
assert.ok(plot.includes('2026-12-02 · 4人'));
assert.ok(plot.includes('<strong>5</strong>'));
assert.ok(plot.includes('data-level="1"'));
assert.ok(plot.includes('data-level="4"'));
assert.ok(context.activityIntensityChart([{date:'<img onerror=1>',count:2}]).includes('&lt;img onerror=1&gt;'));
const calendar=context.activityCalendarGrid([{date:'2026-12-02',registration_count:4,formal_count:3,substitute_count:1,capacity:8,session_count:2,venue_count:1}],'2026-12');
assert.equal((calendar.match(/data-action="day-open"/g)||[]).length,31);
assert.ok(calendar.includes('正式 3，替补 1'));
assert.ok(calendar.includes('data-date="2026-12-02"'));
// Capacity matrix semantics: exact data remains readable; a bounded miniature
// may compress large capacities but must never invent venue-level allocations.
const venue=(id,formal=2,reserve=1,capacity=8)=>({venue_id:id,name:`场地${id}`,formal_count:formal,substitute_count:reserve,capacity,registration_count:formal+reserve,session_count:2,waiting_count:0});
const groups=context.activityMatrixGroups(20,10,80,[venue(9),venue(3),venue(1),venue(6),venue(2),venue(4)]);
assert.deepEqual(Array.from(groups,g=>g.name),['场地1','场地2','场地3','其他 3 个场地']);
assert.equal(groups[3].formal,6);assert.equal(groups[3].reserve,3);assert.equal(groups[3].capacity,24);
assert.equal(context.activityVenueTone(3),context.activityMatrixGroups(2,1,8,[venue(3)])[0].tone);
assert.equal(context.activityMatrixGroups(8,2,20,[{venue_id:1,name:'旧接口',registration_count:10}]).length,1);
for(const values of [[0,0,0],[0,0,24],[3,0,12],[10,2,12],[1000,1,1001],[100,8,24]]){
  const [formal,reserve,capacity]=values;
  for(const size of [36,48,72,144]){
    const bins=context.activityMatrixBins({formal,reserve,capacity},size);
    assert.equal(bins.reduce((a,b)=>a+b),size);
    assert.ok(bins.every(n=>Number.isInteger(n)&&n>=0));
    assert.equal(bins[0]>0,formal>0);assert.equal(bins[1]>0,reserve>0);
    if(formal+reserve>=Math.max(capacity,1))assert.equal(bins[2],0);
  }
}
for(const count of [0,1,2,3,4,5,40]){
  const list=Array.from({length:count},(_,i)=>venue(i+1));
  const matrix=context.activityDots(count*2,count,count*8,list,0);
  assert.equal((matrix.match(/class="gs-matrix-dot"/g)||[]).length,144);
  assert.equal((matrix.match(/class="gs-matrix-zone"/g)||[]).length,Math.min(Math.max(count,1),4));
}
const emptyMatrix=context.activityDots(0,0,12,[venue(1,0,0,12)]);
assert.ok(!emptyMatrix.includes('data-state="formal"')&&!emptyMatrix.includes('data-state="reserve"'));
const unsafe=venue(2);unsafe.name='<img src=x onerror=alert(1)>';unsafe.waiting_count=3;
const matrixCalendar=context.activityCalendarGrid([{date:'2026-12-02',registration_count:6,formal_count:2,substitute_count:1,waiting_count:3,capacity:8,session_count:2,venue_count:1,venues:[unsafe]}],'2026-12');
assert.ok(matrixCalendar.includes('候补 3'));
assert.ok(matrixCalendar.includes('未报名名额 5'));
assert.ok(matrixCalendar.includes('&lt;img'));
assert.ok(!matrixCalendar.includes('<img src=x'));
assert.ok(/aria-label="[^"\n]*正式 2，替补 1，未报名名额 5，候补 3/.test(matrixCalendar));

for(const name of ['index','member','register','platform','guide','guide-admin','enroll']) {
  const html=fs.readFileSync(path.join(root,'app/static',name+'.html'),'utf8');
  assert.equal((html.match(/\/static\/frost\.css/g)||[]).length,1,name);
  assert.equal((html.match(/\/static\/frost\.js/g)||[]).length,1,name);
}
const theme=fs.readFileSync(path.join(root,'app/static/frost.js'),'utf8');
assert.ok(!/\bfetch\(|XMLHttpRequest|\/api\//.test(theme));
// Saved appearance colors must reach both legacy and Frost controls, including
// when the system theme changes, without modifying the saved preference.
const styles=new Map(), rootNode={dataset:{},style:{setProperty:(k,v)=>styles.set(k,v),removeProperty:k=>styles.delete(k)}};
let preferenceChange;
const themeContext={document:{documentElement:rootNode,readyState:'loading',querySelectorAll:()=>[],addEventListener:()=>{}},localStorage:{getItem:()=>null},matchMedia:()=>({matches:false,addEventListener:(_,fn)=>{preferenceChange=fn;}})};
themeContext.window=themeContext;
vm.createContext(themeContext);vm.runInContext(theme,themeContext);
const rgb=hex=>[1,3,5].map(index=>parseInt(hex.slice(index,index+2),16));
const luminance=channels=>channels.map(value=>{const c=value/255;return c<=.04045?c/12.92:((c+.055)/1.055)**2.4;}).reduce((sum,c,i)=>sum+c*[.2126,.7152,.0722][i],0);
const contrast=(a,b)=>{const x=luminance(a),y=luminance(b);return(Math.max(x,y)+.05)/(Math.min(x,y)+.05);};
assert.equal(styles.size,0,'default theme tokens must remain unchanged');
for(const color of ['#d04a35','#ffffff','#000000','#157d8d','#41aa32']) {
  themeContext.GatherFrost.setAccent(color);
  for(const dark of [false,true]) {
    preferenceChange({matches:dark});
    const accent=styles.get('--gs-accent'),ink=styles.get('--gs-on-accent');
    assert.equal(styles.get('--accent'),accent,'legacy and Frost accents must agree');
    assert.ok(contrast(rgb(accent),dark?[40,50,44]:[249,250,249])>=4.5,`${color} text contrast`);
    assert.ok(contrast(rgb(accent),rgb(ink))>=4.5,`${color} button contrast`);
  }
}
themeContext.GatherFrost.setAccent('#broken');assert.equal(styles.size,0);
console.log('Frost views: exact counts, escaped data, calendar actions, shared themes and saved accent contrast passed.');
