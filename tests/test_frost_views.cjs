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
// A configured seat is one point. Filled seats never cross session boundaries.
const block=(id,formal,reserve,fc=8,rc=4)=>({venue_id:1,venue_name:'主场地',session_id:id,name:'第'+id+'场',start:'17:30',end:'20:30',formal_capacity:fc,substitute_capacity:rc,formal_count:formal,substitute_count:reserve,waiting_count:0});
const day={seat_blocks:[block(1,8,3),block(2,0,0)]};
const model=context.activitySeatModel(day);
assert.equal(model.total,24);assert.equal(model.booked,11);assert.equal(model.overflow,0);
assert.deepEqual(Array.from(model.ranges,x=>[x.kind,x.start,x.capacity,x.filled]),[['formal',0,8,8],['formal',8,8,0],['reserve',16,4,3],['reserve',20,4,0]]);
for(const width of [32,75,120,180]){
  const svg=context.activitySeatSVG(model,width,'test');
  const count=state=>Array.from(svg.matchAll(new RegExp('class="gs-seat-range '+state+'"[^>]*data-seats="(\\d+)"','g')),m=>Number(m[1])).reduce((a,b)=>a+b,0);
  assert.equal(count('booked'),11);assert.equal(count('vacant'),13);
  assert.ok(svg.includes('<mask')&&svg.includes('<pattern'));
  assert.ok(!svg.includes('stroke='),'no outline to encode reserve occupancy');
}
// Rasterize the clipping rectangles into logical seat cells. Every requested
// index must be painted exactly once; the unfinished row must stay empty.
for(const columns of [1,7,12,26])for(const total of [1,12,24,49,1000]){
  const rows=Math.ceil(total/columns);
  for(const [start,length] of [[0,total],[0,Math.min(3,total)],[Math.min(2,total),Math.max(0,total-2)]]){
    const d=context.activitySeatRange(start,length,columns,1,rows),cells=[];
    for(const m of d.matchAll(/M([0-9.]+) ([0-9.]+)h([0-9.]+)v([0-9.]+)h-([0-9.]+)z/g)){
      const [x,y,w,h]=m.slice(1,5).map(Number);
      for(let cy=y;cy<y+h;cy++)for(let cx=x;cx<x+w;cx++)cells.push((rows-1-cy)*columns+cx);
    }
    assert.deepEqual(cells.sort((a,b)=>a-b),Array.from({length},(_,i)=>start+i));
  }
}
const single=context.activitySeatModel({seat_blocks:[block(1,1,0,1,0)]});
const oneSVG=context.activitySeatSVG(single,120,'single');
const oneHeight=Number(oneSVG.match(/height="([0-9.]+)"/)[1]);
assert.ok(oneHeight<5,'few seats must stay next to the baseline, not stretch vertically');
assert.equal(context.activitySeatModel({seat_blocks:[]}).total,0);
assert.equal(context.activitySeatModel({capacity:144,formal_count:3}).total,0,'unknown quota split must not invent seats');
const over=context.activitySeatModel({seat_blocks:[block(1,10,1,8,4)]});
assert.equal(over.total,12);assert.equal(over.booked,9);assert.equal(over.overflow,2);
const many=context.activitySeatModel({seat_blocks:Array.from({length:40},(_,i)=>block(i,3,1,8,4))});
assert.equal(many.total,480);assert.equal(many.booked,160);
assert.ok(context.activitySeatSVG(many,120,'many').length<80000,'drawing complexity follows sessions, not one DOM node per seat');
const unsafe=block(1,1,0);unsafe.venue_name='<img src=x onerror=alert(1)>';
const escape=context.activitySeatMatrix({seat_blocks:[unsafe]},'2026-12-02');
assert.ok(!escape.includes('<img src=x'));assert.ok(escape.includes('&lt;img'));
const grid=context.activityCalendarGrid([{date:'2026-12-02',registration_count:11,formal_count:8,substitute_count:3,capacity:24,session_count:2,venue_count:1,...day}],'2026-12');
assert.ok(grid.includes('data-capacity="24"'));
assert.ok(grid.includes('data-booked="11"'));
assert.ok(grid.includes('calendar-seat-footer'));
assert.ok(!grid.includes('gs-capacity-matrix'));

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
