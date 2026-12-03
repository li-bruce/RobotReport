/* Anonymous monthly charts preserve quantities, empty states and booking semantics. */
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'app/static/activity-insights.js'), 'utf8');
const shared = fs.readFileSync(path.join(root, 'app/static/app.js'), 'utf8');
// Use the actual escaping/number helpers; only the unused browser surface is stubbed.
const context = {
  innerWidth: 1280,
  $: () => ({clientWidth: 732}),
  window: {addEventListener() {}},
};
vm.createContext(context);
vm.runInContext(shared.split(/\r?\n/).filter(line => /^const (e|num|nf|attr) = /.test(line)).join('\n'), context);
vm.runInContext(source, context);

function monthly(counts = {}) {
  const daily = Array.from({length: 31}, (_, index) => ({
    date: `2026-12-${String(index + 1).padStart(2, '0')}`,
    count: counts[index + 1] || 0,
    guest_count: 0,
    session_count: counts[index + 1] ? 1 : 0,
  }));
  const total = daily.reduce((sum, row) => sum + row.count, 0);
  const peak = daily.reduce((highest, row) => row.count > highest.count ? row : highest);
  return {
    month: '2026-12', today: '2026-12-15', venue_id: null,
    summary: {registrations: total, primary_people: total, guest_registrations: 0,
      sessions: daily.filter(row => row.count).length,
      active_days: daily.filter(row => row.count).length,
      peak_count: peak.count, peak_date: peak.count ? peak.date : null},
    daily,
    frequency: [
      {key: '1', label: '1 场', people: total},
      {key: '2-3', label: '2–3 场', people: 0},
      {key: '4-7', label: '4–7 场', people: 0},
      {key: '8+', label: '8 场及以上', people: 0},
    ],
    weekday_time: [],
    venues: [{venue_id: 1, name: '一号场', deleted: false, count: total}],
  };
}

function buttons(html, className) {
  return [...html.matchAll(/<button\b[^>]*>[\s\S]*?<\/button>/g)]
    .map(match => match[0]).filter(button => new RegExp(`class="${className}(?: |")`).test(button));
}

test('month keeps quiet dates between activity days and empty data has no invented curve', () => {
  const model = monthly({1: 4, 3: 2, 31: 1});
  const html = context.renderActivityInsights(model, '');
  const days = buttons(html, 'insight-day');
  assert.equal(days.length, 31);
  assert.deepEqual(days.map(button => button.match(/data-insight-date="([^"]+)"/)[1]),
    model.daily.map(row => row.date));
  assert.match(days[1], /2026-12-02 · 0 人次 · 0 场/);
  assert.doesNotMatch(days[1], /class="insight-dot is-filled"/);
  assert.match(html, /<th scope="row">2026-12-02<\/th><td>0<\/td>/,
    'the accessible data table includes quiet days too');

  const blank = context.renderActivityInsights(monthly(), '');
  assert.match(blank, /本月暂无有效报名/);
  assert.match(blank, /id="insight-month"/);
  assert.match(blank, /id="insight-venue"/);
  assert.doesNotMatch(blank, /<svg|<polyline|insight-frequency-track|class="insight-matrix"/,
    'zero data must not be drawn as observed activity');
  assert.doesNotMatch(blank, /NaN|Infinity/);
});

test('large daily counts disclose the dot unit and preserve partial final cells', () => {
  const html = context.insightDotMatrix(monthly({1: 12005, 2: 2503}));
  assert.match(html, /1 格 = 1,001 人次/);
  assert.match(html, /尾格按比例填充/);
  const days = buttons(html, 'insight-day');
  const first = days[0], second = days[1];
  assert.match(first, /12,005 人次/);
  assert.equal((first.match(/class="insight-dot(?: is-filled)?"/g) || []).length, 12,
    'very large counts remain a bounded graphic');
  const secondFilled = [...second.matchAll(/class="insight-dot is-filled" style="--insight-fill:([\d.]+)%"/g)]
    .map(match => Number(match[1]));
  assert.deepEqual(secondFilled, [100, 100, 50.05]);
  const represented = secondFilled.reduce((sum, fill) => sum + fill / 100 * 1001, 0);
  assert.ok(Math.abs(represented - 2503) < 0.1,
    'three identical whole dots would overstate this day by 500 people');
  assert.doesNotMatch(days[2], /is-filled/);
});

test('activity buckets show people, with a people denominator, not booking volume', () => {
  const model = monthly({1: 40});
  model.summary.primary_people = 4;
  model.summary.guest_registrations = 12;
  model.frequency.forEach((row, index) => {
    row.people = [2, 1, 0, 1][index];
    row.registrations = [2, 3, 0, 23][index];
  });
  const html = context.insightFrequency(model);
  const displayed = [...html.matchAll(/<strong>([\d,]+)<small> 人<\/small><\/strong>/g)]
    .map(match => Number(match[1].replaceAll(',', '')));
  assert.deepEqual(displayed, [2, 1, 0, 1]);
  assert.deepEqual([...html.matchAll(/<small>(\d+)%<\/small>/g)].map(match => Number(match[1])),
    [50, 25, 0, 25]);
  assert.deepEqual([...html.matchAll(/<i style="height:([\d.]+)%"/g)].map(match => Number(match[1])),
    [100, 50, 0, 50]);
  assert.match(html, /主报名人，不含同行；每场计一次/);
  assert.doesNotMatch(html, /12 人|23 人|40 人|会员人数/);
});

test('untrusted venue and distribution labels remain escaped text and attributes', () => {
  const attack = '\"><img src=x onerror=alert(1)>&\'';
  const model = monthly({1: 2});
  model.venues[0].name = attack;
  model.frequency[0].label = attack;
  model.weekday_time = [{weekday: 0, start: attack, end: '20:00', count: 2}];
  const html = context.renderActivityInsights(model, '');
  assert.doesNotMatch(html, /<img\b|<script\b|<svg\s+onload|title=""><|aria-label="[^"]*" onerror=/);
  assert.match(html, /&quot;&gt;&lt;img src=x onerror=alert\(1\)&gt;&amp;&#39;/);
  assert.match(html, /title="&quot;&gt;&lt;img/);
  assert.match(html, /<option value="1">&quot;&gt;&lt;img/);
});

test('heat cells map both missing and explicit zero counts to quiet cells', () => {
  const model = monthly({1: 11});
  model.weekday_time = [
    {weekday: 0, start: '17:30', end: '20:30', count: 3},
    {weekday: 2, start: '17:30', end: '20:30', count: 8},
    {weekday: 5, start: '17:30', end: '20:30', count: 0},
  ];
  const cells = buttons(context.insightHeatmap(model), 'insight-heat-cell');
  assert.equal(cells.length, 7);
  assert.equal(cells.filter(cell => / has-value"/.test(cell)).length, 2);
  assert.match(cells[0], /aria-label="周一 17:30–20:30 · 3 人次"/);
  assert.match(cells[2], /aria-label="周三 17:30–20:30 · 8 人次"/);
  for (const index of [1, 3, 4, 5, 6]) {
    assert.doesNotMatch(cells[index], / has-value"/);
    assert.match(cells[index], /--insight-heat:0"/);
    assert.match(cells[index], / · 0 人次"/);
    assert.match(cells[index], />·<\/button>/);
  }
  const strength = cell => Number(cell.match(/--insight-heat:([\d.]+)/)[1]);
  assert.ok(strength(cells[2]) > strength(cells[0]) && strength(cells[0]) > 0);
  assert.equal(cells[0].match(/--insight-color:([^;]+)/)[1], cells[2].match(/--insight-color:([^;]+)/)[1],
    'one hue makes count intensity comparable across weekdays');
});

test('future reservations have a separate dashed segment and are never called attendance', () => {
  const model = monthly({1: 2, 15: 3, 16: 4, 31: 2});
  const line = context.insightLineChart(model);
  const past = line.match(/<polyline class="insight-trend-stroke" points="([^"]+)"/);
  const future = line.match(/<polyline class="insight-trend-stroke is-future" points="([^"]+)"/);
  assert.ok(past && future);
  const pastPoints = past[1].split(' '), futurePoints = future[1].split(' ');
  assert.equal(pastPoints.length, 15);
  assert.equal(futurePoints.length, 17);
  assert.equal(pastPoints.at(-1), futurePoints[0], 'segments join at today without omitting a date');
  assert.match(line, /虚线为已预约的未来活动/);
  const html = context.renderActivityInsights(model, '');
  assert.match(html, /报名不等于到场/);
  assert.doesNotMatch(html, /已到场|出勤率|到场率|签到人数|实际到场人数/);
  model.today = '2026-11-30';
  assert.doesNotMatch(context.insightLineChart(model), /<polyline class="insight-trend-stroke"/);
  model.today = '2027-01-01';
  assert.doesNotMatch(context.insightLineChart(model), /<polyline class="insight-trend-stroke is-future"/);
});


test('monthly all-venue and single-venue filters preserve the venue used by other pages', async () => {
  const sandbox={state:{venueId:3,venueSelections:{stats:''},venues:[],page:{}},
    document:{addEventListener(){}},window:{addEventListener(){}},
    $:()=>({innerHTML:'',onchange:null}),head:()=>'',btn:()=>'',icon:()=>'',
    insightFilters:()=>'',loading:()=>'',today:()=> '2026-12-03',
    query:(url,args)=>url+'?'+new URLSearchParams(args),
    api:async()=>({}),isCurrent:()=>false};
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(root,'app/static/activity-workspace.js'),'utf8'),sandbox);
  for(const selection of ['', '7']){
    sandbox.state.venueSelections.stats=selection;
    await sandbox.activityStats(1);
    assert.equal(sandbox.state.venueId,3,'statistics must not clear or replace another page venue');
    assert.equal(sandbox.state.venueSelections.stats,selection);
  }
});
