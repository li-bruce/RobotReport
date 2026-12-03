/* Event archives and personal media collections share the member session. */
let archiveVersion=0,archiveEvent=null,archiveTab='summary',archiveRows=[],archiveQuery={tag:'',kind:''},archiveMode='event';
const archiveStatus=status=>({running:'进行中',paused:'已暂停',completed:'已结束',closed:'待开赛',registration:'报名中',draft:'筹备中',archived:'已归档',cancelled:'已取消'}[status]||status);
function renderMemberEvents(events){
  q('#my-events').innerHTML=events.length?events.map(event=>`<article class="event-item"><div class="section-heading"><div><h3>${esc(event.title)}</h3><p class="hint">${event.kind==='large'?'大型赛事':'每日比赛'} · ${esc(event.date)} · ${esc(archiveStatus(event.status))}</p></div><button type="button" data-open-event="${event.id}">查看档案</button></div>${event.champions.length?`<p class="win-note">获胜：${esc(event.champions.join('、'))}</p>`:''}${event.matches.length?compactTable(['场次','甲方','比分 / 状态','乙方'],event.matches.slice(0,10).map(m=>['第'+m.number+'场',m.side_a,m.status==='completed'?(m.scores.length?m.scores.map(pair=>pair.join(':')).join(' / '):m.winner==='a'?'胜 / 负':'负 / 胜'):archiveStatus(m.status),m.side_b])):'<p class="hint">暂无本人赛程。</p>'}</article>`).join(''):'<p class="hint">暂无此类赛事记录。</p>';
}
function archiveCurrent(version,identity){return version===archiveVersion&&identity===identityVersion&&q('#event-archive-dialog').open;}
function closeArchive(){resetDailyMedia();archiveVersion++;all('video',q('#archive-body')).forEach(video=>video.pause());q('#event-archive-dialog').close();q('#archive-body').replaceChildren();archiveRows=[];archiveEvent=null;}
async function openArchive(eventId=null){
  resetDailyMedia();
  archiveMode=eventId===null?'collection':'event';archiveEvent=null;archiveRows=[];archiveQuery={tag:'',kind:''};archiveTab=eventId===null?'media':'summary';
  q('#archive-title').textContent=eventId===null?'我的素材收录':'赛事档案';q('#archive-subtitle').textContent='';q('#archive-body').innerHTML='<p class="hint">正在读取…</p>';q('#archive-tabs').innerHTML='';
  if(!q('#event-archive-dialog').open)q('#event-archive-dialog').showModal();
  const version=++archiveVersion,identity=identityVersion;
  try{
    if(eventId!==null){const data=await api('events/'+eventId);if(!archiveCurrent(version,identity))return;archiveEvent=data;q('#archive-title').textContent=data.title;q('#archive-subtitle').textContent=`${data.kind==='large'?'大型赛事':'每日比赛'} · ${data.date} · ${data.venue_name} · ${archiveStatus(data.status)}`;}
    else q('#archive-subtitle').textContent='本人收录的照片、视频和资料';
    await showArchiveTab(archiveTab);
  }catch(error){if(archiveCurrent(version,identity))q('#archive-body').textContent=error.message;}
}
async function showArchiveTab(tab){
  archiveTab=tab;all('video',q('#archive-body')).forEach(video=>video.pause());
  const choices=archiveMode!=='event'?[]:[['summary','赛事概况'],['schedule','赛程'],['results','成绩'],['media','照片与视频']];
  q('#archive-tabs').innerHTML=choices.map(([key,label])=>`<button type="button" data-archive-tab="${key}" aria-pressed="${key===tab}">${label}</button>`).join('');
  const body=q('#archive-body'),event=archiveEvent;
  if(tab==='media'){archiveRows=[];await loadArchiveMedia();return;}
  archiveVersion++;
  if(tab==='summary'){
    body.innerHTML=`<div class="archive-summary"><p><strong>${event.participant_count}</strong> 人参赛 · <strong>${event.completed_matches}</strong> 场已完成</p>${event.champions.length?`<p class="win-note">获胜：${esc(event.champions.join('、'))}</p>`:''}${[['赛事说明',event.description],['比赛规则',event.rules],['集合安排',event.meeting_instructions]].filter(([,text])=>text).map(([label,text])=>`<section><h3>${label}</h3><p class="archive-text">${esc(text)}</p></section>`).join('')}${event.registration_open?`<p class="hint">报名：${esc(event.registration_open.slice(0,16).replace('T',' '))} — ${esc((event.registration_close||'').slice(0,16).replace('T',' '))}</p>`:''}<h3>分组</h3>${event.groups.length?event.groups.map(group=>`<section class="archive-group"><h4>${esc(group.name)}组</h4>${group.teams.map(t=>`<p${t.mine?' class="own-row"':''}>${esc(t.name)}${t.mine?' · 本人':''}</p>`).join('')}</section>`).join(''):'<p class="hint">尚未分组。</p>'}</div>`;
  }else if(tab==='schedule'){
    body.innerHTML=`<label class="check-line schedule-mine"><input type="checkbox" id="archive-schedule-mine" checked>只看本人赛程</label><div id="archive-schedule"></div>`;paintArchiveSchedule(true);
  }else{
    body.innerHTML=(event.champions.length?`<p class="membership-state">获胜：${esc(event.champions.join('、'))}</p>`:'<p class="hint">赛事尚未决出获胜者。</p>')+(event.standings.length?compactTable(['组别','排名','队伍 / 成员','场次','胜 / 负','净胜分'],event.standings.map(r=>[r.group_id,r.rank,r.name+(r.mine?' · 本人':''),r.played,r.won+' / '+r.lost,r.point_diff])):'<p class="hint">暂无积分记录。</p>');
  }
}
function paintArchiveSchedule(mine){
  const rows=archiveEvent.matches.filter(m=>!mine||m.mine),score=m=>m.status==='completed'?(m.scores.length?m.scores.map(pair=>pair.join(':')).join(' / '):m.winner==='a'?'胜 / 负':'负 / 胜'):({pending:'未开始',ready:'待比赛',bye:'轮空'}[m.status]||m.status);
  q('#archive-schedule').innerHTML=rows.length?compactTable(archiveEvent.kind==='large'?['场次','时间 / 场地','甲方','比分 / 状态','乙方']:['场次','甲方','比分 / 状态','乙方'],rows.map(m=>['第'+m.number+'场',...(archiveEvent.kind==='large'?[[m.scheduled_at?.slice(0,16).replace('T',' '),m.court].filter(Boolean).join(' · ')||'待安排']:[]),m.side_a,score(m),m.side_b])):'<p class="hint">暂无赛程。</p>';
}
function archiveMediaCard(row){
  const url=local(row.url),thumb=local(row.thumbnail_url),photo=row.kind==='image',video=row.kind==='video';
  return `<article class="archive-media-card" data-media-id="${esc(row.id)}">${photo?`<a class="archive-photo" href="${esc(url)}" target="_blank" rel="noopener"><img src="${esc(thumb)}" alt="${esc(row.caption||row.name)}" loading="lazy"></a>`:video?`<video controls playsinline preload="none" poster="${esc(local('/static/video-placeholder.svg'))}" src="${esc(url)}" aria-label="${esc(row.caption||row.name)}"></video>`:'<div class="archive-file">赛事文件</div>'}<div class="archive-media-info"><h3>${esc(row.caption||row.name)}</h3><p class="hint">${esc(row.event_title)} · ${esc(row.captured_at?.slice(0,10)||row.event_date)}</p>${row.source_kind==='daily'?'<p class="hint">'+esc(row.owner_name)+' · '+esc(({groups:'同组可见',club:'全俱乐部可见',owner:'本人可见'})[row.visibility]||'')+'</p>':''}<div class="archive-tags">${row.tags.map(t=>`<button type="button" data-archive-tag="${esc(t)}">#${esc(t)}</button>`).join('')}</div><a class="archive-download" href="${esc(url+'?download=true')}" download>下载${photo?'原图':video?'视频':'文件'}</a><details${row.collected?' open':''}><summary>${row.collected?'已收录 · 编辑个人标签':'收录到我的历史'}</summary><form data-collect="${esc(row.id)}"><label>个人标签<input name="tags" maxlength="800" value="${esc(row.personal_tags.join('，'))}" placeholder="如：本人、决赛、精彩瞬间"></label><label>个人备注<input name="note" maxlength="300" value="${esc(row.note)}"></label><div class="quick-actions"><button type="submit">${row.collected?'保存标签':'确认收录'}</button>${row.collected?`<button type="button" class="quiet" data-uncollect="${esc(row.id)}">移出</button>`:''}</div><p class="error" role="alert"></p></form></details>${row.source_kind==='daily'&&row.can_manage?dailyCardTools(row):''}</div></article>`;
}
function archiveFilters(){return `<form id="archive-media-filters" class="archive-filters"><label>标签<input name="tag" value="${esc(archiveQuery.tag)}" maxlength="800" placeholder="多个标签用逗号分隔"></label><label>类型<select name="kind">${[['','全部'],['image','照片'],['video','视频'],['file','文件']].map(([key,label])=>`<option value="${key}"${key===archiveQuery.kind?' selected':''}>${label}</option>`).join('')}</select></label>${archiveMode==='daily'?dailyFilterFields():''}<button type="submit">筛选</button></form>`;}
async function loadArchiveMedia(more=false){
  const version=++archiveVersion,identity=identityVersion,body=q('#archive-body');
  if(!more)body.innerHTML='<p class="hint">正在读取素材…</p>';
  const query=new URLSearchParams({...archiveQuery,offset:more?archiveRows.length:0}),path=archiveMode==='collection'?'collection':archiveMode==='daily'?'daily-media':'events/'+archiveEvent.id+'/media';
  let data;try{data=await api(path+'?'+query);}catch(error){if(archiveCurrent(version,identity))body.innerHTML=archiveFilters()+'<p class="error" role="alert">'+esc(error.message)+'</p>';return;}if(!archiveCurrent(version,identity)||archiveTab!=='media')return;
  archiveRows=more?[...archiveRows,...data.rows]:data.rows;
  body.innerHTML=`${archiveFilters()}<div class="archive-tags">${data.tags.map(t=>`<button type="button" data-archive-tag="${esc(t)}">#${esc(t)}</button>`).join('')}</div><p class="hint">共 ${data.count} 项${archiveMode==='collection'?'个人收录':''}</p><div class="archive-media-grid">${archiveRows.map(archiveMediaCard).join('')}</div>${archiveRows.length<data.count?'<button class="more quiet" type="button" id="archive-more">加载更多</button>':''}${!data.count?'<p class="empty">暂无符合条件的素材。</p>':''}`;
}
function installMemberArchive(){
q('#archive-close').onclick=closeArchive;
q('#event-archive-dialog').addEventListener('cancel',event=>{event.preventDefault();closeArchive();});
q('#my-events').onclick=event=>{const button=event.target.closest('[data-open-event]');if(button)openArchive(Number(button.dataset.openEvent));};
// Personal collections have a dedicated workspace entry.
q('#archive-tabs').onclick=event=>{const button=event.target.closest('[data-archive-tab]');if(button)showArchiveTab(button.dataset.archiveTab).catch(error=>message(error.message));};
q('#archive-body').onchange=event=>{if(event.target.id==='archive-schedule-mine')paintArchiveSchedule(event.target.checked);};
q('#archive-body').onclick=event=>{
  const tag=event.target.closest('[data-archive-tag]');if(tag){archiveQuery.tag=tag.dataset.archiveTag;loadArchiveMedia().catch(error=>message(error.message));return;}
  const more=event.target.closest('#archive-more');if(more){busy(more,()=>loadArchiveMedia(true)).catch(error=>message(error.message));return;}
  const remove=event.target.closest('[data-uncollect]');if(remove&&confirm('将此素材移出个人历史？原素材仍保留在赛事中。'))busy(remove,async()=>{await api('media/'+remove.dataset.uncollect+'/collection',{selected:false});await loadArchiveMedia();}).catch(error=>message(error.message));
};
q('#archive-body').onsubmit=event=>{
  event.preventDefault();const form=event.target;
  if(form.id==='archive-media-filters'){const data=new FormData(form);archiveQuery={tag:data.get('tag'),kind:data.get('kind'),...(archiveMode==='daily'?{date_from:data.get('date_from')||'',date_to:data.get('date_to')||''}:{})};loadArchiveMedia().catch(error=>message(error.message));return;}
  if(form.dataset.collect)busy(event.submitter,async()=>{const version=identityVersion,target=archiveVersion;try{const data=new FormData(form);await api('media/'+form.dataset.collect+'/collection',{selected:true,tags:String(data.get('tags')).split(/[,，、\n]/).filter(Boolean),note:data.get('note')});if(version===identityVersion&&target===archiveVersion&&q('#event-archive-dialog').open)await loadArchiveMedia();}catch(error){if(form.isConnected)form.querySelector('.error').textContent=error.message;}});
};

}
