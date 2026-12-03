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

/** Group true seat quotas by venue and session. Waiting entries never add seats.
 * Every session owns its row, even when another session has unused capacity.
 */
function activitySeatModel(day){
  const count=value=>Math.max(0,Math.floor(num(value)));
  // Aggregate-only legacy responses cannot identify session rows reliably.
  const blocks=[...(day.seat_blocks||[])].sort((a,b)=>String(a.venue_id).localeCompare(String(b.venue_id),'en',{numeric:true})||String(a.start||'').localeCompare(String(b.start||''))||String(a.session_id||'').localeCompare(String(b.session_id||''),'en',{numeric:true}));
  const venues=new Map();let total=0,booked=0,overflow=0;
  for(const block of blocks){
    const key=String(block.venue_id),venue=venues.get(key)||{id:key,name:block.venue_name,columns:0,sessions:[]};
    const session={id:String(block.session_id),label:`${block.venue_name||'场地'} · ${block.name||'场次'}${block.start?' '+block.start+'–'+block.end:''}`,capacity:0,ranges:[]};
    for(const kind of ['formal','substitute']){
      const capacity=count(block[kind+'_capacity']),people=count(block[kind+'_count']),filled=Math.min(capacity,people);
      overflow+=Math.max(0,people-capacity);
      if(capacity)session.ranges.push({kind:kind==='formal'?'formal':'reserve',start:session.capacity,capacity,filled,label:`${session.label}：${kind==='formal'?'正式':'替补'} ${people} / ${capacity}`});
      session.capacity+=capacity;total+=capacity;booked+=filled;
    }
    // Zero-quota sessions retain a blank row when the venue has other seats.
    venue.columns=Math.max(venue.columns,session.capacity);venue.sessions.push(session);venues.set(key,venue);
  }
  return {total,booked,overflow,venues:[...venues.values()].filter(v=>v.columns)};
}

/** Allocate compact columns without stretching a sparse schedule across a card.
 * Small venues finish receiving columns first; larger quotas continue within
 * their own session rows. Very narrow cards wrap venue groups as whole bands.
 */
function activitySeatLayout(model,width){
  const pitch=width<65?3.6:4.2,gap=pitch/2;
  const perBand=Math.max(1,Math.floor((width+gap)/(pitch*3+gap)));
  const venues=[];let rows=0;
  for(let offset=0;offset<model.venues.length;offset+=perBand){
    const band=model.venues.slice(offset,offset+perBand),available=Math.max(band.length,Math.floor((width-gap*(band.length-1))/pitch));
    const columns=band.map(()=>1);let left=available-band.length;
    while(left>0){let assigned=false;
      for(let i=0;i<band.length&&left;i++)if(columns[i]<band[i].columns){columns[i]++;left--;assigned=true;}
      if(!assigned)break;
    }
    let x=0,bandRows=0;
    band.forEach((venue,i)=>{
      let bottom=rows;
      const sessions=venue.sessions.map(session=>{
        const count=Math.max(1,Math.ceil(session.capacity/columns[i]));
        const placed={...session,bottom,rows:count};bottom+=count;return placed;
      });
      bandRows=Math.max(bandRows,bottom-rows);
      venues.push({...venue,columns:columns[i],x,band:offset/perBand,sessions});
      x+=columns[i]*pitch+gap;
    });
    rows+=bandRows;
  }
  return {pitch,gap,rows,columns:Math.max(1,Math.floor(width/pitch)),venues};
}

/** Clip a seat range to grid rectangles, with no per-seat DOM or fake padding.
 * Each session starts at its own bottom row; wrapped rows cannot borrow seats
 * from another session. At most three rectangles cover any contiguous range.
 */
function activitySeatRange(start,count,columns,pitch,totalRows,bottom=0){
  if(!count)return '';
  const n=value=>Number(value.toFixed(4));
  const rect=(x,row,w,h=1)=>`M${n(x*pitch)} ${n((totalRows-bottom-row-h+1)*pitch)}h${n(w*pitch)}v${n(h*pitch)}h${n(-w*pitch)}z`;
  let row=Math.floor(start/columns),column=start%columns,path='';
  if(column){const size=Math.min(count,columns-column);path+=rect(column,row,size);count-=size;row++;}
  const full=Math.floor(count/columns);
  if(full){path+=rect(0,row,columns,full);count-=full*columns;row+=full;}
  if(count)path+=rect(0,row,count);
  return path;
}

/** Render actual quotas at a bounded dot pitch. A large session gains compact
 * continuation rows instead of a wide scrollbar or unreadably tiny dots.
 * The single neutral top row is decorative and excluded from seat counts.
 */
function activitySeatSVG(model,width,id){
  if(!model.total)return '';
  const layout=activitySeatLayout(model,width),{pitch,rows}=layout,height=(rows+1)*pitch,dot=width<65?2.3:2.8;
  const pattern=(key)=>`<pattern id="${key}-points" width="${pitch}" height="${pitch}" patternUnits="userSpaceOnUse"><rect x="${(pitch-dot)/2}" y="${(pitch-dot)/2}" width="${dot}" height="${dot}" rx=".6" fill="white"/></pattern><mask id="${key}-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="${width}" height="${height}"><rect width="${width}" height="${height}" fill="url(#${key}-points)"/></mask>`;
  const groups=layout.venues.map((venue,index)=>{
    const key=`${id}-v${index}`,venueWidth=venue.columns*pitch;
    const defs=pattern(key)+['formal','reserve'].map(kind=>`<linearGradient id="${key}-${kind}" gradientUnits="userSpaceOnUse" x1="0" x2="${venueWidth}"><stop stop-color="var(--seat-${kind})"/><stop offset="1" stop-color="var(--seat-${kind}-end)"/></linearGradient>`).join('');
    const sessions=venue.sessions.map(session=>{
      const paths=session.ranges.map(range=>{
        const paint=(start,count,state)=>count?`<path class="gs-seat-range ${state}" data-kind="${range.kind}" data-seats="${count}" d="${activitySeatRange(start,count,venue.columns,pitch,rows,session.bottom)}" fill="url(#${key}-${range.kind})"><title>${e(range.label)}</title></path>`:'';
        return paint(range.start,range.filled,'booked')+paint(range.start+range.filled,range.capacity-range.filled,'vacant');
      }).join('');
      return `<g class="gs-seat-session" data-session-id="${attr(session.id)}" data-capacity="${session.capacity}" data-bottom="${session.bottom}" data-rows="${session.rows}">${paths}</g>`;
    }).join('');
    return `<g class="gs-seat-venue" data-venue-id="${attr(venue.id)}" data-columns="${venue.columns}" data-band="${venue.band}" transform="translate(${venue.x} 0)"><title>${e(venue.name||'场地')}</title><defs>${defs}</defs><g mask="url(#${key}-mask)">${sessions}</g></g>`;
  }).join('');
  const reference=`<defs>${pattern(id)}</defs><path class="gs-seat-reference" data-role="reference" d="M0 0h${layout.columns*pitch}v${pitch}H0z" mask="url(#${id}-mask)"/>`;
  return `<svg class="gs-seat-svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" data-columns="${layout.columns}" data-rows="${rows}" data-reference-rows="1" data-x-pitch="${pitch}" data-y-pitch="${pitch}" data-dot-size="${dot}" aria-hidden="true">${reference}${groups}</svg>`;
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
