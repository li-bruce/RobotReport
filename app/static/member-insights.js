/* Personal overview presentation. Counts come from the authenticated overview;
 * never infer attendance, membership permissions or seating from the graph. */
'use strict';
const MemberInsights = (() => {
  const escape = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const count = value => Math.max(0, Number(value) || 0);
  // UTC is used only for date arithmetic on an already-local YYYY-MM-DD value.
  // No activity timestamp is converted, so the club's calendar day is retained.
  const shift = (value, days) => {const day=new Date(value+'T12:00:00Z');day.setUTCDate(day.getUTCDate()+days);return day.toISOString().slice(0,10);};

  function calendar(data, today, span=365) {
    const end=data.date_to || today, days=[30,90,365].includes(Number(span))?Number(span):365;
    const first=shift(end,1-days), values=new Map((data.entries||[]).map(row=>[row.date,count(row.count)]));
    const rows=Array.from({length:days},(_,i)=>({date:shift(first,i),count:values.get(shift(first,i))||0}));
    const offset=(new Date(first+'T12:00:00Z').getUTCDay()+6)%7, weeks=Math.ceil((offset+days)/7);
    const maximum=Math.max(1,...rows.map(row=>row.count));
    return {rows,offset,weeks,first,end,maximum,total:rows.reduce((sum,row)=>sum+row.count,0),active:rows.filter(row=>row.count>0).length};
  }

  function graph(data,today,span=365) {
    const model=calendar(data,today,span),{rows,offset,weeks,first,end,maximum}=model;
    let previous='';
    const months=Array.from({length:weeks},(_,i)=>{
      const week=rows.slice(Math.max(0,i*7-offset),Math.max(0,(i+1)*7-offset));
      const date=(week.find(row=>row.date.endsWith('-01'))||week[0])?.date || end, month=date.slice(0,7), show=month!==previous;
      previous=month;return `<span>${show?Number(month.slice(-2))+'月':''}</span>`;
    }).join('');
    const cells=Array.from({length:weeks*7},(_,i)=>{
      const row=rows[i-offset];if(!row)return '<span class="gs-mi-blank" aria-hidden="true"></span>';
      const level=row.count?Math.max(1,Math.ceil(row.count/maximum*4)):0;
      const label=`${row.date} · ${row.count}次报名`;
      return `<button type="button" class="gs-mi-day gs-trend-day" data-insight-day="${row.date}" data-count="${row.count}" data-level="${level}" tabindex="${row.date===end?'0':'-1'}" aria-label="${label}" title="${label}"></button>`;
    }).join('');
    return `<div class="gs-mi-graph-heading"><div><h3>报名足迹</h3><p><strong>${model.total}</strong> 次报名 · ${model.active} 天有报名</p></div><div class="gs-mi-range" role="group" aria-label="报名足迹时间范围">${[[30,'30天'],[90,'90天'],[365,'近一年']].map(([n,label])=>`<button type="button" data-insight-range="${n}" aria-pressed="${n===Number(span)}">${label}</button>`).join('')}</div></div>
      <div class="gs-mi-graph-scroll" tabindex="0" aria-label="报名日历，可横向滚动"><div class="gs-mi-graph" style="--mi-weeks:${weeks}"><div class="gs-mi-months" aria-hidden="true">${months}</div><div class="gs-mi-weekdays" aria-hidden="true"><span>一</span><span></span><span>三</span><span></span><span>五</span><span></span><span>日</span></div><div class="gs-mi-cells">${cells}</div></div></div>
      <div class="gs-mi-graph-footer"><span>${first} — ${end}</span><span class="gs-mi-legend" aria-label="颜色越深，报名越多">少 ${[0,1,2,3,4].map(level=>`<i data-level="${level}"></i>`).join('')} 多</span></div>
      <div class="gs-mi-day-detail"><span id="member-insight-day" aria-live="polite">${end} · ${rows[rows.length-1].count}次报名</span><button type="button" class="quiet" data-insight-history="${end}">查看当天记录 <span aria-hidden="true">→</span></button></div>`;
  }

  function bars(rows,empty='暂无记录') {
    if(!rows.length)return `<p class="gs-mi-empty">${empty}</p>`;
    const maximum=Math.max(1,...rows.map(row=>count(row.count)));
    return `<div class="gs-mi-bars">${rows.map(row=>`<div class="gs-mi-bar"><div><span>${escape(row.name)}</span><strong>${count(row.count)}</strong></div><div class="gs-mi-track" aria-hidden="true"><i style="width:${count(row.count)/maximum*100}%"></i></div></div>`).join('')}</div>`;
  }

  function render(data,today,span=365) {
    const summary=data.summary||{},insights=data.insights||{date_to:today,entries:data.trend||[]};
    const metrics=[['本人报名',Math.max(0,count(summary.registrations)-count(summary.guests)),'累计记录 · 含已取消'],['报名天数',count(insights.active_days),'近一年'],['已完成对局',count(summary.played),`${count(summary.wins)}胜 · ${count(summary.losses)}负`],['胜率',summary.played?count(summary.win_rate)+'%':'—','已完成对局']];
    const stats=data.match_insights||{},disciplines=stats.by_discipline||[];
    const upcoming=(data.upcoming||[]).slice(0,3);
    const weekdays=insights.weekdays||[],maximum=Math.max(1,...weekdays.map(row=>count(row.count)));
    return `<section class="member-card gs-mi-card"><dl id="member-summary" class="gs-mi-metrics" aria-label="个人统计">${metrics.map(([label,value,note])=>`<div><dt>${label}</dt><dd>${escape(value)}</dd><small>${escape(note)}</small></div>`).join('')}</dl><div id="trend" class="gs-mi-contributions">${graph(insights,today,span)}</div></section>
    <div class="gs-mi-distributions"><section class="gs-mi-section"><header><h3>活动习惯</h3><span>近一年</span></header><div class="gs-mi-week-bars" aria-label="按星期统计的本人报名">${weekdays.map(row=>`<div><strong>${count(row.count)}</strong><div><i style="height:${count(row.count)/maximum*100}%"></i></div><span>${'一二三四五六日'[row.weekday]}</span></div>`).join('')}</div><h4>常去场地</h4>${bars(insights.venues||[])}<div class="gs-mi-source"><span>累计代报 <strong>${count(summary.guests)}人次</strong></span><span>取消记录 <strong>${count(summary.cancelled)}条</strong></span></div></section>
    <section class="gs-mi-section"><header><h3>比赛表现</h3><button type="button" class="quiet" data-insight-view="matches">全部 <span aria-hidden="true">→</span></button></header>${disciplines.length?disciplines.map(row=>`<div class="gs-mi-match"><div><strong>${escape(row.label)}</strong><span>${count(row.played)}场</span></div><div class="gs-mi-win-bar" aria-label="${escape(row.label)} ${count(row.wins)}胜 ${count(row.losses)}负"><i style="width:${row.played?count(row.wins)/row.played*100:0}%"></i></div><p><span>${count(row.wins)}胜 · ${count(row.losses)}负</span><strong>${count(row.win_rate)}%</strong></p></div>`).join(''):'<p class="gs-mi-empty">还没有已完成的对局</p>'}<div class="gs-mi-source"><span>赛事对局 <strong>${count(stats.sources?.tournament)}</strong></span><span>零散对局 <strong>${count(stats.sources?.casual)}</strong></span></div></section>
    <section class="gs-mi-section"><header><h3>接下来的活动</h3><button type="button" class="quiet" data-insight-view="activities">全部 <span aria-hidden="true">→</span></button></header>${upcoming.length?`<div class="gs-mi-upcoming">${upcoming.map(row=>`<article><time datetime="${escape(row.date)}"><strong>${escape(row.date.slice(-2))}</strong><span>${escape(row.date.slice(5,7))}月</span></time><div><h4>${escape(row.venue_name)} · ${row.number?'第'+escape(row.number)+'场':escape(row.session_name)}</h4><p>${escape(row.date)} · ${escape(row.start)}–${escape(row.end)}</p><small>${row.guest_index?'代报 · '+escape(row.name):row.phase==='ongoing'?'进行中':'已报名'}</small></div></article>`).join('')}</div>`:'<p class="gs-mi-empty">暂无待参加的活动</p>'}<button class="quiet gs-mi-book" type="button" data-insight-view="booking">去报名 <span aria-hidden="true">→</span></button></section></div>`;
  }

  function install(host,options) {
    let span=365;
    const positionGraph=()=>requestAnimationFrame(()=>{const scroller=host.querySelector('.gs-mi-graph-scroll');if(scroller)scroller.scrollLeft=scroller.scrollWidth-scroller.clientWidth;});
    function mark(button) {
      if(!button)return;
      host.querySelectorAll('[data-insight-day]').forEach(node=>node.tabIndex=node===button?0:-1);
      host.querySelector('#member-insight-day').textContent=button.getAttribute('aria-label');
      host.querySelector('[data-insight-history]').dataset.insightHistory=button.dataset.insightDay;
    }
    host.addEventListener('click',event=>{
      const range=event.target.closest('[data-insight-range]');
      if(range){span=Number(range.dataset.insightRange);host.querySelector('#trend').innerHTML=graph(options.data().insights||{},options.today(),span);positionGraph();host.querySelector(`[data-insight-range="${span}"]`).focus();return;}
      const link=event.target.closest('[data-insight-view]');if(link){options.view(link.dataset.insightView);return;}
      const history=event.target.closest('[data-insight-history]');if(history){options.history(history.dataset.insightHistory);return;}
      mark(event.target.closest('[data-insight-day]'));
    });
    host.addEventListener('focusin',event=>mark(event.target.closest('[data-insight-day]')));
    host.addEventListener('keydown',event=>{
      const day=event.target.closest('[data-insight-day]');if(!day)return;
      const buttons=[...host.querySelectorAll('[data-insight-day]')],index=buttons.indexOf(day),step={ArrowUp:-1,ArrowDown:1,ArrowLeft:-7,ArrowRight:7}[event.key];
      const next=step===undefined?event.key==='Home'?0:event.key==='End'?buttons.length-1:null:Math.max(0,Math.min(buttons.length-1,index+step));
      if(next===null)return;event.preventDefault();buttons[next].focus();
    });
    return {paint:()=>{host.innerHTML=render(options.data(),options.today(),span);positionGraph();}};
  }
  return Object.freeze({calendar,graph,render,install});
})();
