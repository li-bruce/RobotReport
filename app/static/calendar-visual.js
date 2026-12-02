/* Calendar overview: enrollment distribution, venues and special-day labels. */
'use strict';
function activityCalendarGrid(days,month){
  const [year,mo]=month.split('-').map(Number),offset=(new Date(Date.UTC(year,mo-1,1)).getUTCDay()+6)%7,count=new Date(Date.UTC(year,mo,0)).getUTCDate(),lookup=new Map(days.map(d=>[d.date,d]));
  return `<div class="calendar-legend"><span><i class="legend-swatch formal"></i>正式</span><span><i class="legend-swatch substitute"></i>替补</span><span>休 / 节：休息日</span><span>班：调休上班</span><span class="legend-event">◆ 比赛日</span></div><div class="calendar-scroll"><div class="calendar visual-calendar" aria-label="${attr(month)} 活动日历">${['一','二','三','四','五','六','日'].map((d,i)=>`<div class="calendar-weekday ${i>4?'weekend':''}">周${d}</div>`).join('')}${Array.from({length:Math.ceil((offset+count)/7)*7},(_,i)=>{
    const n=i-offset+1;if(n<1||n>count)return '<div class="calendar-day outside" aria-hidden="true"></div>';
    const value=`${month}-${String(n).padStart(2,'0')}`,d=lookup.get(value)||{},sessions=num(d.session_count??d.sessions?.length),people=num(d.registration_count),capacity=num(d.capacity),formal=num(d.formal_count),sub=num(d.substitute_count),weekend=d.is_weekend??(i%7>4),hasEvent=num(d.event_count)>0;
    const flag=d.is_holiday?'节':d.is_workday?'班':weekend?'休':'',eventLabel=(d.events||[]).map(x=>x.title).join('、'),venues=d.venues||[],description=`${value}，${d.day_label|| (weekend?'周末':'')}，${people} 人报名，正式 ${formal}，替补 ${sub}，候补 ${num(d.waiting_count)}，${sessions} 场，${num(d.venue_count)} 个场地${hasEvent?'，比赛：'+eventLabel:''}${d.occupancy_count?'，有场地占用':''}`;
    const detail=venues.map(v=>`${v.name}：${v.registration_count} 人 / ${v.session_count} 场`).join('\n');
    return `<button class="calendar-day ${people?'has-enrollments':'is-empty'} ${value===today()?'today':''} ${weekend?'weekend':''} ${d.is_holiday?'holiday':''} ${hasEvent?'event-day':''}" data-action="day-open" data-date="${value}" aria-label="${attr(description)}" title="${attr(description+(detail?'\n'+detail:''))}"><span class="calendar-date-line"><span class="day-number">${n}</span>${flag?`<span class="calendar-day-flag ${flag==='班'?'workday':''}">${flag}</span>`:''}${hasEvent?'<span class="calendar-event-mark" aria-label="比赛日">◆</span>':''}</span>${d.day_label?`<span class="calendar-holiday-label">${e(d.day_label)}</span>`:''}<span class="calendar-enrollment"><strong>${people}</strong><span>人</span></span>${activityDots(formal,sub,capacity)}<span class="calendar-counts"><span>${sessions}<small>场</small></span><span>${num(d.venue_count)}<small>地</small></span></span>${num(d.waiting_count)?`<span class="calendar-waiting">候补 ${d.waiting_count}</span>`:''}<span class="calendar-venue-mini">${venues.slice(0,2).map(v=>`<span><span>${e(v.name)}</span><b>${v.registration_count}</b></span>`).join('')}${venues.length>2?`<small>另 ${venues.length-2} 个场地</small>`:''}</span>${hasEvent?`<span class="calendar-event-title">${e(d.events[0].title)}${d.event_count>1?' +'+(d.event_count-1):''}</span>`:''}${d.occupied_count||d.occupancy_count?`<span class="calendar-occupation">${d.occupied_count?d.occupied_count+'场占用':'有占用'}</span>`:''}</button>`;
  }).join('')}</div></div>`;
}

/** Paint actual capacity in20 bins; numeric counts and full labels remain authoritative. */
function activityDots(formal,reserve,capacity){
  const total=Math.max(20,capacity,formal+reserve),step=total/20;
  return '<span class="gs-dots" aria-hidden="true">'+Array.from({length:20},(_,i)=>{const level=i*step<formal?3:i*step<formal+reserve?2:0;return `<i class="gs-dot${level===2?' reserve':''}" data-level="${level}"></i>`;}).join('')+'</span>';
}

/** Dense dot columns encode daily counts; labels always preserve the exact values. */
function activityIntensityChart(rows){
  if(!rows.length)return empty('还没有统计数据','报名后可在这里查看每日变化。');
  const maximum=Math.max(1,...rows.map(row=>num(row.count??row.registrations)));
  const values=rows.map(row=>({...row,value:num(row.count??row.registrations)}));
  const total=values.reduce((sum,row)=>sum+row.value,0);
  return `<div class="gs-heatmap"><div class="gs-heat-summary"><strong>${total}</strong><span>报名人次</span></div><div class="gs-heat-body"><div class="gs-heat-matrix" role="group" aria-label="每日报名点阵">${values.map(row=>{const filled=Math.ceil(row.value/maximum*7),label=`${row.date} · ${row.value}人`;return `<button type="button" class="gs-heat-column" aria-label="${attr(label)}" title="${attr(label)}">${Array.from({length:7},(_,i)=>`<i data-level="${i>=7-filled?Math.max(1,Math.min(4,Math.ceil(row.value/maximum*4))):0}" aria-hidden="true"></i>`).join('')}</button>`;}).join('')}</div><div class="gs-heat-range"><span>${e(values[0].date)}</span><span>${e(values[values.length-1].date)}</span></div><p class="gs-heat-detail" aria-live="polite">${e(values[values.length-1].date)} · ${values[values.length-1].value}人</p></div></div>`;
}
