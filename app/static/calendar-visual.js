/* Calendar overview: enrollment distribution, venues and special-day labels. */
'use strict';
function activityCalendarGrid(days,month){
  const [year,mo]=month.split('-').map(Number),offset=(new Date(Date.UTC(year,mo-1,1)).getUTCDay()+6)%7,count=new Date(Date.UTC(year,mo,0)).getUTCDate(),lookup=new Map(days.map(d=>[d.date,d]));
  return `<div class="calendar-legend"><span><i class="matrix-key formal"></i>正式</span><span><i class="matrix-key reserve"></i>替补</span><span><i class="matrix-key vacant"></i>未报</span><span class="matrix-key-caption">色带区分场地</span><span>休 / 节：休息日</span><span>班：调休上班</span><span class="legend-event">◆ 比赛日</span></div><div class="calendar-scroll"><div class="calendar visual-calendar" aria-label="${attr(month)} 活动日历">${['一','二','三','四','五','六','日'].map((d,i)=>`<div class="calendar-weekday ${i>4?'weekend':''}">周${d}</div>`).join('')}${Array.from({length:Math.ceil((offset+count)/7)*7},(_,i)=>{
    const n=i-offset+1;if(n<1||n>count)return '<div class="calendar-day outside" aria-hidden="true"></div>';
    const value=`${month}-${String(n).padStart(2,'0')}`,d=lookup.get(value)||{},sessions=num(d.session_count??d.sessions?.length),people=num(d.registration_count),capacity=num(d.capacity),formal=num(d.formal_count),sub=num(d.substitute_count),weekend=d.is_weekend??(i%7>4),hasEvent=num(d.event_count)>0;
    const flag=d.is_holiday?'节':d.is_workday?'班':weekend?'休':'',eventLabel=(d.events||[]).map(x=>x.title).join('、'),venues=d.venues||[],description=`${value}，${d.day_label|| (weekend?'周末':'')}，${people} 人报名，正式 ${formal}，替补 ${sub}，候补 ${num(d.waiting_count)}，${sessions} 场，${num(d.venue_count)} 个场地${hasEvent?'，比赛：'+eventLabel:''}${d.occupancy_count?'，有场地占用':''}`;
    const detail=venues.map(v=>activityVenueDescription(v)).join('\n');
    return `<button class="calendar-day ${people?'has-enrollments':'is-empty'} ${value===today()?'today':''} ${weekend?'weekend':''} ${d.is_holiday?'holiday':''} ${hasEvent?'event-day':''}" data-action="day-open" data-date="${value}" aria-label="${attr(description+(detail?'，'+detail:''))}" title="${attr(description+(detail?'\n'+detail:''))}"><span class="calendar-date-line"><span class="day-number">${n}</span>${flag?`<span class="calendar-day-flag ${flag==='班'?'workday':''}">${flag}</span>`:''}${hasEvent?'<span class="calendar-event-mark" aria-label="比赛日">◆</span>':''}</span>${d.day_label?`<span class="calendar-holiday-label">${e(d.day_label)}</span>`:''}<span class="calendar-enrollment" style="--count-digits:${String(people).length}"><strong>${people}</strong><span>人</span></span>${activityDots(formal,sub,capacity,venues,num(d.waiting_count))}<span class="calendar-counts"><span>${sessions}<small>场</small></span><span>${num(d.venue_count)}<small>地</small></span></span>${num(d.waiting_count)?`<span class="calendar-waiting">候补 ${d.waiting_count}</span>`:''}<span class="calendar-venue-mini">${venues.slice(0,2).map(v=>`<span><span>${e(v.name)}</span><b>${v.registration_count}</b></span>`).join('')}${venues.length>2?`<small>另 ${venues.length-2} 个场地</small>`:''}</span>${hasEvent?`<span class="calendar-event-title">${e(d.events[0].title)}${d.event_count>1?' +'+(d.event_count-1):''}</span>`:''}${d.occupied_count||d.occupancy_count?`<span class="calendar-occupation">${d.occupied_count?d.occupied_count+'场占用':'有占用'}</span>`:''}</button>`;
  }).join('')}</div></div>`;
}

/** Describe exact values; the miniature is a capacity ratio, never one dot per person. */
function activityVenueDescription(venue){
  const base=`${venue.name}：${num(venue.registration_count)} 人 / ${num(venue.session_count)} 场`;
  if(venue.formal_count==null)return base;
  return `${base}，正式 ${num(venue.formal_count)}，替补 ${num(venue.substitute_count)}，未报名名额 ${Math.max(0,num(venue.capacity)-num(venue.formal_count)-num(venue.substitute_count))}${num(venue.waiting_count)?`，候补 ${num(venue.waiting_count)}`:''}`;
}

/** Stable venue hues survive day/month navigation and venue list reordering. */
function activityVenueTone(id){
  const value=String(id??'');
  if(/^\d+$/.test(value))return Math.max(0,Number(value)-1)%4;
  return [...value].reduce((hash,char)=>(hash*31+char.charCodeAt(0))>>>0,0)%4;
}

/** Return at most four ordered regions; extra venues share an explicitly named region.
 * Older API payloads lack venue status counts and intentionally fall back to one total.
 */
function activityMatrixGroups(formal,reserve,capacity,venues=[],waiting=0){
  const count=value=>Math.max(0,num(value));
  if(!venues.length||venues.some(v=>['capacity','formal_count','substitute_count'].some(key=>v[key]==null))){
    return [{name:'全部场地',tone:0,formal:count(formal),reserve:count(reserve),capacity:count(capacity),waiting:count(waiting)}];
  }
  const ordered=[...venues].sort((a,b)=>String(a.venue_id).localeCompare(String(b.venue_id),'en',{numeric:true}));
  const groups=ordered.map(v=>({name:v.name,tone:activityVenueTone(v.venue_id),formal:count(v.formal_count),reserve:count(v.substitute_count),capacity:count(v.capacity),waiting:count(v.waiting_count)}));
  if(groups.length<=4)return groups;
  const rest=groups.slice(3),combined={name:`其他 ${rest.length} 个场地`,tone:'other',formal:0,reserve:0,capacity:0,waiting:0};
  for(const group of rest)for(const key of ['formal','reserve','capacity','waiting'])combined[key]+=group[key];
  combined.names=rest.map(group=>group.name).join('、');
  return [...groups.slice(0,3),combined];
}

/** Largest-remainder bins retain the formal/reserve/empty ratio and exact grid size.
 * A nonzero series keeps one cell when rounding would otherwise hide it.
 */
function activityMatrixBins(group,size){
  const total=Math.max(group.capacity,group.formal+group.reserve,1);
  const values=[group.formal,group.reserve,Math.max(0,total-group.formal-group.reserve)];
  const exact=values.map(value=>value/total*size),bins=exact.map(Math.floor);
  const order=[0,1,2].sort((a,b)=>(exact[b]-bins[b])-(exact[a]-bins[a])||a-b);
  for(let left=size-bins.reduce((a,b)=>a+b,0),i=0;left>0;left--,i++)bins[order[i%3]]++;
  for(let i=0;i<3;i++)if(values[i]>0&&bins[i]===0){
    const donor=[0,1,2].filter(j=>bins[j]>1).sort((a,b)=>bins[b]-bins[a])[0];
    if(donor!=null){bins[donor]--;bins[i]++;}
  }
  return bins;
}

/** Six rows of small squares: venue regions, deep formal, outlined reserve, pale empty.
 * The fixed 24-column budget bounds DOM cost even for days with dozens of sessions.
 * CSS reverses the square grid vertically so fill starts at the bottom on both layouts. Background tints identify venue regions, not extra data.
 */
function activityDots(formal,reserve,capacity,venues=[],waiting=0){
  const groups=activityMatrixGroups(formal,reserve,capacity,venues,waiting),columns=24/groups.length;
  const regions=groups.map(group=>{
    const [formalBins,reserveBins]=activityMatrixBins(group,columns*6);
    const available=Math.max(0,group.capacity-group.formal-group.reserve);
    const label=`${group.name}：正式 ${group.formal}，替补 ${group.reserve}，未报名名额 ${available}${group.waiting?`，候补 ${group.waiting}`:''}${group.names?'（'+group.names+'）':''}`;
    const dots=Array.from({length:columns*6},(_,index)=>{
      const state=index<formalBins?'formal':index<formalBins+reserveBins?'reserve':'vacant';
      return `<i class="gs-matrix-dot" data-state="${state}"></i>`;
    }).join('');
    return `<span class="gs-matrix-zone" data-tone="${group.tone}" style="--matrix-columns:${columns}" title="${attr(label)}">${dots}</span>`;
  }).join('');
  return `<span class="gs-capacity-matrix" aria-hidden="true">${regions}</span>`;
}

/** Dense dot columns encode daily counts; labels always preserve the exact values. */
function activityIntensityChart(rows){
  if(!rows.length)return empty('还没有统计数据','报名后可在这里查看每日变化。');
  const maximum=Math.max(1,...rows.map(row=>num(row.count??row.registrations)));
  const values=rows.map(row=>({...row,value:num(row.count??row.registrations)}));
  const total=values.reduce((sum,row)=>sum+row.value,0);
  return `<div class="gs-heatmap"><div class="gs-heat-summary"><strong>${total}</strong><span>报名人次</span></div><div class="gs-heat-body"><div class="gs-heat-matrix" role="group" aria-label="每日报名点阵">${values.map(row=>{const filled=Math.ceil(row.value/maximum*7),label=`${row.date} · ${row.value}人`;return `<button type="button" class="gs-heat-column" aria-label="${attr(label)}" title="${attr(label)}">${Array.from({length:7},(_,i)=>`<i data-level="${i>=7-filled?Math.max(1,Math.min(4,Math.ceil(row.value/maximum*4))):0}" aria-hidden="true"></i>`).join('')}</button>`;}).join('')}</div><div class="gs-heat-range"><span>${e(values[0].date)}</span><span>${e(values[values.length-1].date)}</span></div><p class="gs-heat-detail" aria-live="polite">${e(values[values.length-1].date)} · ${values[values.length-1].value}人</p></div></div>`;
}
