/* Monthly, anonymous registration insights. No chart derives people from guest seats. */
'use strict';
const insightWeekdays=['一','二','三','四','五','六','日'];
const insightPalette=['#12b9b0','#2bafe1','#418ef0','#658de6','#3d9dcc','#28b5c6','#40c2ca'];
function insightWeekday(day){return (new Date(day+'T12:00:00+08:00').getUTCDay()+6)%7;}
function insightDayText(row){return `${row.date} · ${nf(row.count)} 人次 · ${nf(row.session_count)} 场 · 同行 ${nf(row.guest_count)} 人次`;}
function insightFilters(month,venue,venues){
  return `<div class="insight-filters"><label><span class="sr-only">统计月份</span><input class="control" id="insight-month" type="month" value="${attr(month)}" required></label><label><span class="sr-only">统计场地</span><select class="control" id="insight-venue"><option value="">全部场地</option>${venues.map(v=>`<option value="${attr(v.id??v.venue_id)}"${String(v.id??v.venue_id)===String(venue)?' selected':''}>${e(v.name)}${v.deleted?'（已移除）':''}</option>`).join('')}</select></label></div>`;
}
function insightLineChart(model){
  const rows=model.daily,max=Math.max(1,...rows.map(r=>num(r.count))),width=Math.max(240,Math.round(($('.activity-insights')?.clientWidth||732)-(innerWidth<=760?36:52))),height=134,left=30,right=12,top=12,bottom=24;
  const x=i=>left+i*(width-left-right)/Math.max(1,rows.length-1),y=value=>height-bottom-value/max*(height-top-bottom);
  const points=rows.map((row,i)=>`${x(i).toFixed(2)},${y(row.count).toFixed(2)}`);
  const past=rows.filter(r=>r.date<=model.today).length;
  const historical=points.slice(0,past),future=points.slice(Math.max(0,past-1));
  const label=`${model.month} 有效报名人次，最高 ${model.summary.peak_count} 人次${model.summary.peak_date?'，'+model.summary.peak_date:''}。实线为截至今日的活动，虚线为已预约的未来活动。`;
  return `<svg class="insight-line" viewBox="0 0 ${width} ${height}" role="img" aria-label="${attr(label)}"><title>${e(label)}</title>${[0,max].map(n=>`<line class="insight-gridline" x1="${left}" x2="${width-right}" y1="${y(n)}" y2="${y(n)}"/><text class="insight-axis" x="${left-7}" y="${y(n)+4}" text-anchor="end">${nf(n)}</text>`).join('')}${historical.length>1?`<polyline class="insight-trend-stroke" points="${historical.join(' ')}"/>`:''}${past<rows.length?`<polyline class="insight-trend-stroke is-future" points="${future.join(' ')}"/>`:''}${rows.filter(r=>r.count>0).map(row=>{const i=rows.indexOf(row);return `<circle cx="${x(i)}" cy="${y(row.count)}" r="2.8" fill="${insightPalette[insightWeekday(row.date)]}"><title>${e(insightDayText(row))}</title></circle>`;}).join('')}${rows.map((row,i)=>i===0||i===rows.length-1||[9,19].includes(i)?`<text class="insight-axis" x="${x(i)}" y="${height-3}" text-anchor="${i===0?'start':i===rows.length-1?'end':'middle'}">${Number(row.date.slice(-2))} 日</text>`:'').join('')}</svg>`;
}
function insightDotMatrix(model){
  const max=Math.max(1,...model.daily.map(r=>num(r.count))),unit=Math.max(1,Math.ceil(max/12)),levels=Math.ceil(max/unit);
  const selected=model.daily.find(row=>row.date===model.summary.peak_date)||model.daily[0];
  return `<div class="insight-matrix-wrap" style="--insight-days:${model.daily.length}"><div class="insight-matrix" role="group" aria-label="每天报名人次，逐日选择查看详情">${model.daily.map(row=>{
    const value=num(row.count),weekday=insightWeekday(row.date),number=Number(row.date.slice(-2));
    return `<button type="button" class="insight-day${row.date===model.today?' is-today':''}${row.date>model.today?' is-future':''}" data-insight-date="${attr(row.date)}" aria-label="${attr(insightDayText(row))}" aria-pressed="false" style="--insight-color:${insightPalette[weekday]}"><span class="insight-dot-column" aria-hidden="true">${Array.from({length:levels},(_,i)=>{const amount=Math.max(0,Math.min(1,(value-i*unit)/unit));return `<i class="insight-dot${amount?' is-filled':''}" style="--insight-fill:${Math.round(amount*10000)/100}%"></i>`;}).join('')}</span><span class="insight-day-number" aria-hidden="true">${number===1||number%5===0?number:'·'}</span></button>`;
  }).join('')}</div><div class="insight-matrix-foot"><span>1 格 = ${nf(unit)} 人次${unit>1?' · 尾格按比例填充':''}</span><span>浅色为未来预约</span></div><output class="insight-day-detail" id="insight-day-detail" aria-live="polite">${e(insightDayText(selected))}</output></div>`;
}
function insightHeatmap(model){
  const rows=model.weekday_time,timeKeys=[...new Set(rows.map(r=>r.start+'–'+r.end))].sort(),maximum=Math.max(1,...rows.map(r=>r.count));
  if(!timeKeys.length)return '<p class="insight-empty">暂无时段分布</p>';
  const values=new Map(rows.map(r=>[`${r.start}–${r.end}|${r.weekday}`,r.count]));
  return `<div class="insight-heat-scroll"><div class="insight-heat" role="group" aria-label="星期与活动时段报名热度"><span class="insight-heat-corner">活动时段</span>${insightWeekdays.map(d=>`<span class="insight-heat-day">${d}</span>`).join('')}${timeKeys.map(time=>`<span class="insight-heat-time">${e(time)}</span>${insightWeekdays.map((day,index)=>{const count=values.get(`${time}|${index}`)||0,label=`周${day} ${time} · ${nf(count)} 人次`;return `<button type="button" class="insight-heat-cell${count?' has-value':''}" style="--insight-color:#20b5cf;--insight-heat:${count?(.12+.76*count/maximum).toFixed(3):'0'}" aria-label="${attr(label)}" data-insight-heat="${attr(label)}" title="${attr(label)}">${count?nf(count):'·'}</button>`;}).join('')}`).join('')}</div></div><output id="insight-heat-detail" class="insight-note" aria-live="polite">按活动时段汇总，颜色越深，人次越多。</output>`;
}
function insightFrequency(model){
  const maximum=Math.max(1,...model.frequency.map(row=>num(row.people))),total=num(model.summary.primary_people);
  return `<div class="insight-frequency" role="list" aria-label="主报名人每月报名场次分布">${model.frequency.map((row,index)=>`<div class="insight-frequency-item" role="listitem" style="--insight-color:${['#20b9b4','#30b0dc','#4d91e8','#e68d81'][index]}"><strong>${nf(row.people)}<small> 人</small></strong><div class="insight-frequency-track" aria-hidden="true"><i style="height:${100*num(row.people)/maximum}%"></i></div><span>${e(row.label)}</span><small>${total?Math.round(num(row.people)/total*100):0}%</small></div>`).join('')}</div><p class="insight-note">主报名人，不含同行；每场计一次。</p>`;
}
function insightVenueDistribution(model){
  const venues=[...model.venues].sort((a,b)=>b.count-a.count),maximum=Math.max(1,...venues.map(v=>num(v.count)));
  return venues.length?`<div class="insight-venue-list">${venues.map((venue,index)=>`<div class="insight-venue-row" style="--insight-color:${insightPalette[index%insightPalette.length]}"><span title="${attr(venue.name)}">${e(venue.name)}${venue.deleted?'<small> 已移除</small>':''}</span><span class="insight-venue-track" aria-hidden="true"><i style="width:${100*num(venue.count)/maximum}%"></i></span><strong>${nf(venue.count)}<small> 人次</small></strong></div>`).join('')}</div>`:'<p class="insight-empty">暂无可查看的场地</p>';
}
function renderActivityInsights(model,venue,choices=model.venues){
  const s=model.summary;
  return `<section class="panel activity-insights" aria-labelledby="insight-title"><div class="insight-heading"><div><h2 id="insight-title">报名趋势</h2></div>${insightFilters(model.month,venue,choices)}</div><div class="insight-metrics"><div class="insight-metric is-primary"><span>有效报名</span><strong>${nf(s.registrations)}<small> 人次</small></strong></div><div class="insight-metric"><span>主报名人</span><strong>${nf(s.primary_people)}<small> 人</small></strong></div><div class="insight-metric"><span>有报名的场次</span><strong>${nf(s.sessions)}<small> 场</small></strong></div><div class="insight-metric"><span>同行报名</span><strong>${nf(s.guest_registrations)}<small> 人次</small></strong></div></div>${s.registrations?`<div class="insight-trend"><div class="insight-section-heading"><h3>每天的人气</h3><span><i class="insight-line-key"></i>截至今日 <i class="insight-line-key is-future"></i>未来预约</span></div>${insightLineChart(model)}${insightDotMatrix(model)}</div><div class="insight-distributions"><div class="insight-distribution insight-time-distribution"><div class="insight-section-heading"><h3>报名热度</h3><span>星期 × 时段</span></div>${insightHeatmap(model)}</div><div class="insight-distribution"><div class="insight-section-heading"><h3>用户活跃度</h3><span>${nf(s.primary_people)} 位主报名人</span></div>${insightFrequency(model)}</div></div><div class="insight-venues"><div class="insight-section-heading"><h3>场地分布</h3><span>有效报名人次</span></div>${insightVenueDistribution(model)}</div>`:'<div class="insight-no-data"><span aria-hidden="true">◇</span><h3>本月暂无有效报名</h3><p>换个月份或场地，看看大家的活动记录。</p></div>'}<div class="insight-footnote">按活动日期统计，含同行，不含已取消；报名不等于到场。${s.registrations?`<details class="insight-data-table"><summary>查看每日数据</summary><div class="table-wrap"><table><caption class="sr-only">${e(model.month)} 每日匿名报名统计</caption><thead><tr><th scope="col">活动日期</th><th scope="col">有效人次</th><th scope="col">同行人次</th><th scope="col">有报名场次</th></tr></thead><tbody>${model.daily.map(r=>`<tr><th scope="row">${e(r.date)}</th><td>${nf(r.count)}</td><td>${nf(r.guest_count)}</td><td>${nf(r.session_count)}</td></tr>`).join('')}</tbody></table></div></details>`:''}</div></section>`;
}
function bindActivityInsights(model,onFilter){
  const card=$('.activity-insights');if(!card)return;
  $('#insight-month').addEventListener('change',event=>{if(event.target.value)onFilter({month:event.target.value});});
  $('#insight-venue').addEventListener('change',event=>onFilter({venue:event.target.value}));
  const rows=new Map(model.daily.map(r=>[r.date,r]));
  function choose(button){const row=rows.get(button.dataset.insightDate);if(!row)return;$$('[data-insight-date]',card).forEach(el=>el.setAttribute('aria-pressed',String(el===button)));$('#insight-day-detail').textContent=insightDayText(row);}
  card.addEventListener('click',event=>{const button=event.target.closest('[data-insight-date]');if(button)choose(button);const heat=event.target.closest('[data-insight-heat]');if(heat)$('#insight-heat-detail').textContent=heat.dataset.insightHeat;});
  card.addEventListener('focusin',event=>{const button=event.target.closest('[data-insight-date]');if(button)choose(button);const heat=event.target.closest('[data-insight-heat]');if(heat)$('#insight-heat-detail').textContent=heat.dataset.insightHeat;});
  card.addEventListener('pointerover',event=>{const heat=event.target.closest('[data-insight-heat]');if(heat)$('#insight-heat-detail').textContent=heat.dataset.insightHeat;});
  card.addEventListener('keydown',event=>{const button=event.target.closest('[data-insight-date]');if(!button||!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const items=$$('[data-insight-date]',card),index=items.indexOf(button),next=event.key==='Home'?0:event.key==='End'?items.length-1:Math.max(0,Math.min(items.length-1,index+(event.key==='ArrowRight'?1:-1)));items[next].focus();});
}

let insightResizeFrame=0;
window.addEventListener('resize',()=>{
  cancelAnimationFrame(insightResizeFrame);
  insightResizeFrame=requestAnimationFrame(()=>{
    const graph=document.querySelector('.activity-insights .insight-line');
    if(graph&&state.route==='stats'&&state.page.insights)graph.outerHTML=insightLineChart(state.page.insights);
  });
});
