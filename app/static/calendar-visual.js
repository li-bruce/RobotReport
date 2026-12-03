/* Calendar overview: enrollment distribution, venues and special-day labels. */
'use strict';
function activityCalendarGrid(days,month){
  const [year,mo]=month.split('-').map(Number),offset=(new Date(Date.UTC(year,mo-1,1)).getUTCDay()+6)%7,count=new Date(Date.UTC(year,mo,0)).getUTCDate(),lookup=new Map(days.map(d=>[d.date,d]));
  return `<div class="calendar-legend"><span><i class="matrix-key formal"></i>正式</span><span><i class="matrix-key reserve"></i>替补</span><span class="matrix-key-caption">实点已报 · 淡点未报</span><span>休 / 节：休息日</span><span>班：调休上班</span><span class="legend-event">◆ 比赛日</span></div><div class="calendar-scroll"><div class="calendar visual-calendar" aria-label="${attr(month)} 活动日历">${['一','二','三','四','五','六','日'].map((d,i)=>`<div class="calendar-weekday ${i>4?'weekend':''}">周${d}</div>`).join('')}${Array.from({length:Math.ceil((offset+count)/7)*7},(_,i)=>{
    const n=i-offset+1;if(n<1||n>count)return '<div class="calendar-day outside" aria-hidden="true"></div>';
    const value=`${month}-${String(n).padStart(2,'0')}`,d=lookup.get(value)||{},sessions=num(d.session_count??d.sessions?.length),people=num(d.registration_count),capacity=num(d.capacity),formal=num(d.formal_count),sub=num(d.substitute_count),weekend=d.is_weekend??(i%7>4),hasEvent=num(d.event_count)>0;
    const flag=d.is_holiday?'节':d.is_workday?'班':weekend?'休':'',eventLabel=(d.events||[]).map(x=>x.title).join('、'),venues=d.venues||[],description=`${value}，${d.day_label|| (weekend?'周末':'')}，${people} 人报名，正式 ${formal}，替补 ${sub}，候补 ${num(d.waiting_count)}，${sessions} 场，${num(d.venue_count)} 个场地${hasEvent?'，比赛：'+eventLabel:''}${d.occupancy_count?'，有场地占用':''}`;
    const detail=venues.map(v=>activityVenueDescription(v)).join('\n');
    return `<button class="calendar-day ${people?'has-enrollments':'is-empty'} ${value===today()?'today':''} ${weekend?'weekend':''} ${d.is_holiday?'holiday':''} ${hasEvent?'event-day':''}" data-action="day-open" data-date="${value}" aria-label="${attr(description+(detail?'，'+detail:''))}" title="${attr(description+(detail?'\n'+detail:''))}"><span class="calendar-date-line"><span class="day-number">${n}</span>${flag?`<span class="calendar-day-flag ${flag==='班'?'workday':''}">${flag}</span>`:''}${hasEvent?'<span class="calendar-event-mark" aria-label="比赛日">◆</span>':''}</span>${d.day_label?`<span class="calendar-holiday-label">${e(d.day_label)}</span>`:''}<span class="calendar-enrollment" style="--count-digits:${String(people).length}"><strong>${people}</strong><span>人</span></span><span class="calendar-seat-footer">${activitySeatMatrix(d,value)}<span class="calendar-counts"><span>${sessions}<small>场</small></span><span>${num(d.venue_count)}<small>地</small></span></span></span>${num(d.waiting_count)?`<span class="calendar-waiting">候补 ${d.waiting_count}</span>`:''}<span class="calendar-venue-mini">${venues.slice(0,2).map(v=>`<span><span>${e(v.name)}</span><b>${v.registration_count}</b></span>`).join('')}${venues.length>2?`<small>另 ${venues.length-2} 个场地</small>`:''}</span>${hasEvent?`<span class="calendar-event-title">${e(d.events[0].title)}${d.event_count>1?' +'+(d.event_count-1):''}</span>`:''}${d.occupied_count||d.occupancy_count?`<span class="calendar-occupation">${d.occupied_count?d.occupied_count+'场占用':'有占用'}</span>`:''}</button>`;
  }).join('')}</div></div>`;
}

/** Exact venue counts stay readable independently of the seat drawing. */
function activityVenueDescription(venue){
  const base=`${venue.name}：${num(venue.registration_count)} 人 / ${num(venue.session_count)} 场`;
  if(venue.formal_count==null)return base;
  if(venue.formal_capacity==null||venue.substitute_capacity==null)return `${base}，正式 ${num(venue.formal_count)}，替补 ${num(venue.substitute_count)}，候补 ${num(venue.waiting_count)}`;
  return `${base}，正式 ${num(venue.formal_count)} / ${num(venue.formal_capacity)}，替补 ${num(venue.substitute_count)} / ${num(venue.substitute_capacity)}${num(venue.waiting_count)?`，候补 ${num(venue.waiting_count)}`:''}`;
}

/** One configured seat is one point; waiting people never manufacture seats.
 * Keep each session separate before joining the formal and reserve color bands:
 * a full session must not borrow empty points from a different session.
 */
function activitySeatModel(day){
  const count=value=>Math.max(0,Math.floor(num(value)));
  const source=Array.isArray(day.seat_blocks)?day.seat_blocks:
    (day.venues||[]).filter(v=>v.formal_capacity!=null&&v.substitute_capacity!=null).map(v=>({...v,venue_name:v.name}));
  const blocks=[...source].sort((a,b)=>String(a.venue_id).localeCompare(String(b.venue_id),'en',{numeric:true})||String(a.start||'').localeCompare(String(b.start||''))||String(a.session_id||'').localeCompare(String(b.session_id||'')));
  const ranges=[];let total=0,booked=0,overflow=0;
  for(const kind of ['formal','substitute'])for(const block of blocks){
    const capacity=count(block[kind+'_capacity']),people=count(block[kind+'_count']);
    const filled=Math.min(capacity,people);
    overflow+=Math.max(0,people-capacity);
    if(!capacity)continue;
    const label=`${block.venue_name||block.name||'场地'}${block.session_id?' · '+block.name:''}${block.start?' '+block.start+'–'+block.end:''}：${kind==='formal'?'正式':'替补'} ${people} / ${capacity}`;
    ranges.push({kind:kind==='formal'?'formal':'reserve',start:total,capacity,filled,label});
    total+=capacity;booked+=filled;
  }
  return {total,booked,overflow,ranges};
}

/** Clip a contiguous seat range to at most three grid rectangles, not N DOM nodes.
 * Index zero begins at the bottom left; incomplete rows have no padding points.
 */
function activitySeatRange(start,count,columns,pitch,rows){
  if(!count)return '';
  const rect=(column,row,width,height=1)=>{
    const n=value=>Number(value.toFixed(4));
    return `M${n(column*pitch)} ${n((rows-row-height)*pitch)}h${n(width*pitch)}v${n(height*pitch)}h${n(-width*pitch)}z`;
  };
  let row=Math.floor(start/columns),column=start%columns,path='';
  if(column){const length=Math.min(count,columns-column);path+=rect(column,row,length);count-=length;row++;}
  const full=Math.floor(count/columns);
  if(full){path+=rect(0,row,columns,full);count-=full*columns;row+=full;}
  if(count)path+=rect(0,row,count);
  return path;
}

/** Actual capacity decides point count/row count. Width only decides wrapping.
 * SVG patterns draw each seat without allocating one element per point; large
 * schedules retain exact counts and use a bounded, scrollable visual area.
 */
function activitySeatSVG(model,width,id){
  if(!model.total)return '';
  const columns=Math.max(1,Math.floor(width/4.5));
  const pitch=width/columns,rows=Math.ceil(model.total/columns),height=rows*pitch;
  const dot=Math.min(width<65?2.4:3,pitch-1),offset=(pitch-dot)/2;
  const defs=['formal','reserve'].map(kind=>{
    const stops=kind==='formal'?['var(--seat-formal)','var(--seat-transition)']:['var(--seat-transition)','var(--seat-reserve)'];
    return `<linearGradient id="${id}-${kind}-color" gradientUnits="userSpaceOnUse" x1="0" x2="${width}"><stop stop-color="${stops[0]}"/><stop offset="1" stop-color="${stops[1]}"/></linearGradient>`;
  }).join('')+`<pattern id="${id}-points" width="${pitch}" height="${pitch}" patternUnits="userSpaceOnUse"><rect x="${offset}" y="${offset}" width="${dot}" height="${dot}" rx=".55" fill="white"/></pattern><mask id="${id}-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="url(#${id}-points)"/></mask>`;
  const paths=model.ranges.map(range=>{
    const filled=activitySeatRange(range.start,range.filled,columns,pitch,rows);
    const vacant=activitySeatRange(range.start+range.filled,range.capacity-range.filled,columns,pitch,rows);
    const paint=(d,state,seats)=>d?`<path class="gs-seat-range ${state}" data-kind="${range.kind}" data-seats="${seats}" d="${d}" fill="url(#${id}-${range.kind}-color)"><title>${e(range.label)}</title></path>`:'';
    return paint(filled,'booked',range.filled)+paint(vacant,'vacant',range.capacity-range.filled);
  }).join('');
  return `<svg class="gs-seat-svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" data-columns="${columns}" data-rows="${rows}" data-dot-size="${dot}" aria-hidden="true"><defs>${defs}</defs><g mask="url(#${id}-mask)">${paths}</g></svg>`;
}

function activitySeatMatrix(day,date){
  const model=activitySeatModel(day);
  if(!model.total)return '<span class="gs-seat-matrix is-empty" aria-hidden="true"></span>';
  const id='seat-'+date.replaceAll('-','');
  return `<span class="gs-seat-matrix" data-seat-id="${id}" data-seat-model="${attr(JSON.stringify(model))}" data-capacity="${model.total}" data-booked="${model.booked}" data-overflow="${model.overflow}" aria-hidden="true">${activitySeatSVG(model,120,id)}</span>`;
}

const activitySeatObservers=new Map();
/** Hydrate once after month render; resize only the drawing, not business state. */
function layoutActivitySeatMatrices(root){
  for(const [element,observer] of activitySeatObservers)if(!element.isConnected){observer?.disconnect();activitySeatObservers.delete(element);}
  for(const element of root.querySelectorAll('.gs-seat-matrix[data-seat-model]')){
    if(activitySeatObservers.has(element))continue;
    const model=JSON.parse(element.dataset.seatModel);let lastWidth=0;
    const draw=()=>{
      const width=Math.max(8,Number(element.clientWidth.toFixed(2)));
      if(width===lastWidth)return;
      const bottom=element.scrollHeight-element.scrollTop-element.clientHeight<3;
      element.innerHTML=activitySeatSVG(model,width,element.dataset.seatId);lastWidth=width;
      if(bottom||!element.dataset.ready)element.scrollTop=element.scrollHeight;
      element.dataset.ready='true';
    };
    const observer=typeof ResizeObserver==='function'?new ResizeObserver(draw):null;
    activitySeatObservers.set(element,observer);draw();observer?.observe(element);
  }
}


/** Dense dot columns encode daily counts; labels always preserve the exact values. */
function activityIntensityChart(rows){
  if(!rows.length)return empty('还没有统计数据','报名后可在这里查看每日变化。');
  const maximum=Math.max(1,...rows.map(row=>num(row.count??row.registrations)));
  const values=rows.map(row=>({...row,value:num(row.count??row.registrations)}));
  const total=values.reduce((sum,row)=>sum+row.value,0);
  return `<div class="gs-heatmap"><div class="gs-heat-summary"><strong>${total}</strong><span>报名人次</span></div><div class="gs-heat-body"><div class="gs-heat-matrix" role="group" aria-label="每日报名点阵">${values.map(row=>{const filled=Math.ceil(row.value/maximum*7),label=`${row.date} · ${row.value}人`;return `<button type="button" class="gs-heat-column" aria-label="${attr(label)}" title="${attr(label)}">${Array.from({length:7},(_,i)=>`<i data-level="${i>=7-filled?Math.max(1,Math.min(4,Math.ceil(row.value/maximum*4))):0}" aria-hidden="true"></i>`).join('')}</button>`;}).join('')}</div><div class="gs-heat-range"><span>${e(values[0].date)}</span><span>${e(values[values.length-1].date)}</span></div><p class="gs-heat-detail" aria-live="polite">${e(values[values.length-1].date)} · ${values[values.length-1].value}人</p></div></div>`;
}
