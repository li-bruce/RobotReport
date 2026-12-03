'use strict';
const q=s=>document.querySelector(s), all=s=>[...document.querySelectorAll(s)];
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const local=path=>globalThis.GatherClub?GatherClub.path(path):path;
const views=new Set(['booking','activities','matches','media','profile']);
let member=null,profile=null,overview=null,sessions=[],selected=null,onsite=false,identityVersion=0;
let recordKind='',avatarVersion=0,activityOffset=0,matchOffset=0,activityCount=0,matchCount=0;
const recordPageSize=20;
let bookingVersion=0,activityVersion=0,matchVersion=0,activityRows=[],matchRows=[],activeView='booking',mutating=false,pendingAction=null;
function message(text,ok=false){q('#status').textContent=text;q('#status').classList.toggle('success',ok);}
async function api(path,body,raw=false){
  const multipart=body instanceof FormData;
  const response=await fetch(local('/member/'+path),{method:body===undefined?'GET':'POST',credentials:'same-origin',cache:'no-store',
    headers:{...(!multipart?{'Content-Type':raw?'application/octet-stream':'application/json'}:{}),...(member?.csrf_token?{'X-CSRF-Token':member.csrf_token}:{})},
    ...(body===undefined?{}:{body:raw||multipart?body:JSON.stringify(body)})});
  const result=await response.json();if(!response.ok){const error=new Error(result.detail||'操作失败，请重试');error.status=response.status;throw error;}return result;
}
async function busy(button,fn){if(button.disabled)return;button.disabled=true;try{await fn();}finally{button.disabled=false;}}
function actionId(){const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);return [...bytes].map(b=>b.toString(16).padStart(2,'0')).join('');}
function showLogin(){identityVersion++;closeArchive();resetMemberLibrary();member=null;profile=null;all('dialog[open]').forEach(el=>el.close());q('#member-panel').hidden=true;q('#password-setup-panel').hidden=true;q('#login-panel').hidden=false;}
function loginMode(mode){all('[data-login-mode]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.loginMode===mode)));q('#simple-login-form').hidden=mode!=='simple';q('#login-form').hidden=mode!=='password';}
function passwordSetup(){q('#initial-password-form').reset();q('#member-panel').hidden=true;q('#login-panel').hidden=true;q('#password-setup-panel').hidden=false;q('#setup-note').textContent=member.name+'，设置密码后即可继续。';q('#setup-error').textContent='';q('#setup-login-label').hidden=!member.needs_login_name;const input=q('#initial-password-form').elements.login;input.disabled=!member.needs_login_name;input.required=member.needs_login_name;}
async function initialize(){
  const fragment=location.hash.slice(1);activeView=views.has(fragment)?fragment:(location.pathname.endsWith('/me')?'activities':'booking');
  history.replaceState(null,'',location.pathname);message('正在读取…');
  try{await api('login-options');if(fragment&&!views.has(fragment))await api('exchange',{token:fragment});await loadMember();message('');}
  catch(error){showLogin();if(error.message.includes('使用密码'))loginMode('password');message(error.message.includes('请登录后继续')?'':error.message);}
}
async function loadMember(){
  const epoch=++identityVersion;const info=await api('session');if(epoch!==identityVersion)return;member=info;
  if(member.password_required){passwordSetup();return;}
  const data=await api('overview');if(epoch!==identityVersion)return;overview=data;profile=data.profile;
  globalThis.GatherFrost?.setAccent(data.appearance?.accent);
  q('#login-panel').hidden=true;q('#password-setup-panel').hidden=true;q('#member-panel').hidden=false;
  paintIdentity();paintSummary();paintTrend();
  q('#day').min=member.today;const last=new Date(member.today+'T12:00:00');last.setDate(last.getDate()+366);q('#day').max=[last.getFullYear(),String(last.getMonth()+1).padStart(2,'0'),String(last.getDate()).padStart(2,'0')].join('-');q('#day').value=q('#day').value||member.today;
  await showView(activeView);
}
function paintIdentity(){
  q('#greeting').textContent=profile?.name||member.name;
  const tags=[...(profile?.groups||[]).map(g=>g.name),profile?.level?profile.level+'级':'',profile?.membership?.status_label||'会员'];
  q('#member-tags').textContent=tags.filter(Boolean).join(' · ');
  const avatar=profile?.avatar_version?`<img src="${esc(local('/member/avatar?v='+profile.avatar_version))}" alt="本人头像">`:esc((profile?.name||member.name).slice(0,1));
  q('#avatar').innerHTML=avatar;q('#profile-avatar').innerHTML=avatar;
}
function paintSummary(){
  const s=overview.summary;const rows=[['报名记录',s.registrations,'含本人和同行'],['代报同行',s.guests,'人次'],['出赛记录',s.played,`${s.wins}胜 · ${s.losses}负`],['胜率',s.played?s.win_rate+'%':'—','已完成对局']];
  q('#member-summary').innerHTML=rows.map(([name,value,note],i)=>`<div class="summary-stat"><span><i data-icon="${['calendar','users','trophy','chart'][i]}"></i>${name}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`).join('');
}
function paintTrend(){
  // Presentation only: retain the existing rolling window and server counts.
  const counts=new Map(overview.trend.map(row=>[row.date,row.count]));
  const rows=Array.from({length:30},(_,index)=>{
    const day=new Date(member.today+'T12:00:00');day.setDate(day.getDate()-29+index);
    const date=[day.getFullYear(),String(day.getMonth()+1).padStart(2,'0'),String(day.getDate()).padStart(2,'0')].join('-');
    return {date,count:counts.get(date)||0};
  });
  const maximum=Math.max(1,...rows.map(row=>row.count)),total=rows.reduce((value,row)=>value+row.count,0);
  const startDay=new Date(rows[0].date+'T12:00:00'),offset=(startDay.getDay()+6)%7;
  const weeks=Math.ceil((offset+rows.length)/7),cells=Array.from({length:weeks*7},(_,index)=>{
    const row=rows[index-offset];
    if(!row)return '<span class="gs-trend-spacer" aria-hidden="true"></span>';
    const level=row.count?Math.max(1,Math.ceil(row.count/maximum*4)):0;
    return `<span class="gs-trend-day" tabindex="0" role="img" aria-label="${esc(row.date)}，${row.count}次" data-level="${level}"><i class="gs-trend-dot" aria-hidden="true"></i><span class="gs-trend-detail" aria-hidden="true">${esc(row.date)} · ${row.count}次</span></span>`;
  }).join('');
  const firstMonth=String(Number(rows[0].date.slice(5,7)))+'月',lastMonth=String(Number(rows[rows.length-1].date.slice(5,7)))+'月';
  q('#trend').innerHTML=`<div class="gs-trend-overview"><strong>${total}<span>次</span></strong><span>${rows[0].date} — ${rows[rows.length-1].date}</span>${overview.trend.length?'':'<span class="trend-empty">近30天暂无报名记录</span>'}</div><div class="gs-trend-matrix"><div class="gs-trend-months" aria-hidden="true"><span>${firstMonth}</span>${lastMonth===firstMonth?'':`<span>${lastMonth}</span>`}</div><div class="gs-trend-grid">${cells}</div></div>`;
}
async function showView(view){
  if(!views.has(view))return;activeView=view;resetMemberLibrary(false);all('[data-panel]').forEach(el=>el.hidden=el.dataset.panel!==view);all('[data-view]').forEach(el=>el.setAttribute('aria-current',el.dataset.view===view?'page':'false'));
  history.replaceState(null,'',location.pathname+'#'+view);
  try{if(view==='booking')await loadSessions();else if(view==='activities')await loadActivities();else if(view==='matches')await loadMatches();else if(view==='media')await loadMemberLibrary();else await loadProfile();}catch(error){message(error.message);}
}
async function loadSessions(){
  const epoch=identityVersion,version=++bookingVersion;q('#sessions').setAttribute('aria-busy','true');q('#sessions').inert=true;
  try{const data=await api('sessions?day='+encodeURIComponent(q('#day').value));if(epoch!==identityVersion||version!==bookingVersion)return;sessions=data.sessions;
    const venues=[...new Map(sessions.map(s=>[s.venue_id,s.venue_name])).entries()],old=q('#venue').value;
    q('#venue').innerHTML='<option value="">所有场地</option>'+venues.map(([id,name])=>`<option value="${id}">${esc(name)}</option>`).join('');q('#venue').value=venues.some(([id])=>String(id)===old)?old:'';renderSessions();
  }finally{if(epoch===identityVersion&&version===bookingVersion){q('#sessions').removeAttribute('aria-busy');q('#sessions').inert=false;}}
}
function renderSessions(){
  const rows=sessions.filter(s=>(!q('#venue').value||String(s.venue_id)===q('#venue').value)&&(!onsite||s.status==='ongoing'));
  const venues=[...new Map(rows.map(s=>[s.venue_id,s.venue_name])).entries()];
  q('#onsite-note').hidden=!onsite;q('#onsite').setAttribute('aria-pressed',String(onsite));
  q('#sessions').innerHTML=venues.map(([id,name])=>`<section class="venue-section"><h3 class="venue-title">${esc(name)}</h3><div class="session-grid">${rows.filter(s=>s.venue_id===id).map(sessionCard).join('')}</div></section>`).join('')||`<p class="empty">${onsite?'当前没有正在进行的场次。':'这一天暂无活动，换个日期看看吧。'}</p>`;
}
function sessionCard(s){
  const phase={ongoing:'进行中',upcoming:'未开始',ended:'已结束'}[s.status]||'';
  return `<article class="session-card" data-session="${s.id}"><div class="session-top"><h3>第${s.number}场</h3><span class="pill ${s.status==='ongoing'?'ongoing':s.external_substitute?'secondary':''}">${phase}${s.external_substitute?' · 替补报名':''}</span></div><p class="session-time">${s.start}–${s.end}</p><div class="session-capacity">已报名 ${s.count} 人 · 正式 ${s.capacity} 位 / 替补 ${s.substitute_capacity} 位</div>${s.reason?`<p class="hint">${esc(s.reason)}</p>`:''}${s.own.length?`<ul class="own-list">${s.own.map(r=>`<li>${r.guest_index&&r.can_cancel?`<label><input type="checkbox" value="${esc(r.guest_name||r.name)}" aria-label="选择取消 ${esc(r.name)}"><span>${esc(r.name)}<small>本人代报 · ${esc(r.category)}</small></span></label>`:`<span>${esc(r.name)}<small>${r.guest_index?'本人代报':'本人'} · ${esc(r.category)}</small></span>`}${!r.guest_index&&r.can_cancel?'<button class="quiet" data-action="cancel">取消本人</button>':''}</li>`).join('')}</ul>`:''}<div class="session-actions">${s.can_enroll?`<button class="primary" data-action="enroll">${s.own.some(r=>!r.guest_index)?'追加同行':s.status==='ongoing'?'现场报名':'报名'}</button>`:''}${s.own.some(r=>r.guest_index&&r.can_cancel)?'<button data-action="cancel_guests">取消选中同行</button>':''}</div></article>`;
}
async function mutate(data){
  if(mutating)throw new Error('正在保存，请稍候');mutating=true;const epoch=identityVersion;q('#sessions').inert=true;q('#filters').inert=true;
  try{const signature=JSON.stringify(data);if(!pendingAction||pendingAction.signature!==signature)pendingAction={signature,id:actionId()};
    const result=await api('enrollments',{...data,request_id:pendingAction.id});if(epoch!==identityVersion)return;
    pendingAction=null;sessions=result.sessions;renderSessions();message(result.message,true);
    if(activeView==='activities')await loadActivities();
    overview=await api('overview');if(epoch===identityVersion){profile=overview.profile;paintIdentity();paintSummary();paintTrend();}
  }finally{if(epoch===identityVersion){mutating=false;q('#sessions').inert=false;q('#filters').inert=false;}}
}
function params(form){const values=new URLSearchParams();for(const [key,value] of new FormData(form))if(value)values.set(key,value);return values;}
async function loadActivities(offset=0){
  const requested=Math.max(0,offset);
  const epoch=identityVersion,version=++activityVersion,query=params(q('#activity-filters'));query.set('offset',requested);query.set('limit',recordPageSize);q('#activities').setAttribute('aria-busy','true');q('#activities').inert=true;
  q('#activities-prev').disabled=q('#activities-next').disabled=true;
  try{const data=await api('activities?'+query);if(epoch!==identityVersion||version!==activityVersion)return;if(data.count&&requested>=data.count)return loadActivities(Math.floor((data.count-1)/recordPageSize)*recordPageSize);activityRows=data.rows;activityOffset=requested;activityCount=data.count;
  q('#activities').innerHTML=activityRows.length?'<div class="activity-list">'+activityRows.map((r,i)=>`<article class="activity-row"><time class="gs-activity-date" datetime="${esc(r.date)}" aria-label="${esc(r.date)}"><strong aria-hidden="true">${esc(r.date.slice(-2))}</strong><span aria-hidden="true">${esc(r.date.slice(0,7))}</span></time><div class="gs-activity-description"><h3>${esc(r.venue_name)} · ${r.number?'第'+r.number+'场':esc(r.session_name)}</h3><p>${esc(r.start)}–${esc(r.end)}</p></div><div class="activity-person">${esc(r.name)}<small>${r.status==='cancelled'?'已取消':{ongoing:'进行中',upcoming:'已报名',past:'历史记录'}[r.phase]}</small></div>${r.can_cancel?`<button type="button" data-cancel-record="${i}">${r.guest_index?'取消同行':'取消本人'}</button>`:''}</article>`).join('')+'</div>':'<p class="empty">暂无符合条件的报名记录。</p>';
  q('#activities').scrollTop=0;message('');
  }finally{if(epoch===identityVersion&&version===activityVersion){paintRecordPager('activities',activityCount,activityOffset);q('#activities').inert=false;q('#activities').removeAttribute('aria-busy');}}
}
function team(people){return people.map(p=>p.name).join('，');}
function compactTable(headers,rows){return `<div class="table-wrap"><table class="member-table"><thead><tr>${headers.map(v=>`<th>${esc(v)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(v=>`<td>${esc(v)}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`;}
async function loadMatches(offset=0){
  const requested=Math.max(0,offset);
  const epoch=identityVersion,version=++matchVersion,query=params(q('#match-filters'));query.set('record_kind',recordKind);query.set('offset',requested);query.set('limit',recordPageSize);
  q('#matches-prev').disabled=q('#matches-next').disabled=true;
  try{const [data,events]=await Promise.all([api('matches?'+query),api('events'+(recordKind&&recordKind!=='casual'?'?kind='+recordKind:''))]);if(epoch!==identityVersion||version!==matchVersion)return;
  if(data.count&&requested>=data.count)return loadMatches(Math.floor((data.count-1)/recordPageSize)*recordPageSize);matchRows=data.rows;matchOffset=requested;matchCount=data.count;const stats=data.statistics;
  q('#match-statistics').innerHTML=(stats.by_discipline.length?`<section class="member-card">${compactTable(['类型','场次','胜 / 负','胜率'],stats.by_discipline.map(r=>[r.label,r.played,r.wins+' / '+r.losses,r.win_rate+'%']))}</section>`:'')+
    '<div class="match-combinations">'+[['partners','搭档组合'],['opponents','对手个人'],['opponent_teams','对手组合']].filter(([key])=>stats[key].length).map(([key,label])=>`<details class="member-card"><summary>${label}</summary>${compactTable([label,'场次','我方胜率'],stats[key].slice(0,15).map(r=>[team(r.people),r.played,r.win_rate+'%']))}</details>`).join('')+'</div>';
  q('#match-records').innerHTML=matchRows.length?matchRows.map(r=>`<article class="member-card"><div class="record-header"><h3><small class="record-kind">${r.source==='casual'?'零散对局':r.event_kind==='large'?'大型赛事':'每日比赛'}</small>${esc(r.title||'零散对局')}${r.match_number?' · 第'+r.match_number+'场':''}</h3><span>${r.discipline==='singles'?'单打':({open:'双打',mixed:'混双',mens:'男双',womens:'女双'}[r.doubles_category]||'组队')}</span></div><p class="hint">${esc(r.date)} · ${esc(r.venue_name)}</p><div class="versus"><span>${esc(team(r.team_a))}</span><strong>${r.scores.length?esc(r.scores.map(pair=>pair.join(' : ')).join(' / ')):(r.winner==='a'?'胜 : 负':'负 : 胜')}</strong><span>${esc(team(r.team_b))}</span></div><p class="win-note">${esc(team(r['team_'+r.winner]))} 获胜</p></article>`).join(''):'<p class="empty">还没有已完成的对局。可在群里发送“记录”记下比赛。</p>';
  renderMemberEvents(recordKind==='casual'?[]:events.events);
  }finally{if(epoch===identityVersion&&version===matchVersion)paintRecordPager('matches',matchCount,matchOffset);}
}
async function loadProfile(){const epoch=identityVersion,avatarRevision=avatarVersion;q('#profile-form').inert=true;q('#profile-panel').setAttribute('aria-busy','true');if(profile)paintProfile();try{const data=await api('profile');if(epoch!==identityVersion)return;if(avatarRevision!==avatarVersion&&profile)data.avatar_version=profile.avatar_version;profile=data;paintIdentity();paintProfile();q('#profile-form').inert=false;}finally{if(epoch===identityVersion)q('#profile-panel').removeAttribute('aria-busy');}}
function paintProfile(){
  const form=q('#profile-form'),draft={...profile,...profile.draft};form.elements.name.value=draft.name||'';form.elements.gender.value=['male','female'].includes(draft.gender)?draft.gender:'';form.elements.phone.value=draft.phone||'';form.elements.level.value=draft.level??draft.requested_level??'';form.elements.show_level.checked=profile.show_level;
  q('#profile-groups').innerHTML=profile.available_groups.map(g=>`<label><input type="checkbox" name="group_ids" value="${g.id}"${(draft.group_ids||[]).includes(g.id)?' checked':''}>${esc(g.name)}</label>`).join('')||'<span class="hint">暂无分组</span>';
  q('#profile-requests').innerHTML=profile.requests.slice(0,5).map(r=>`<section class="request-item"><h4>${esc({pending:'资料申请 · 待审核',approved:'资料申请 · 已通过',rejected:'资料申请 · 未通过',cancelled:'资料申请 · 已撤回',superseded:'资料申请 · 已更新'}[r.status]||r.status)}</h4><p>${esc(r.submitted_at?.slice(0,16).replace('T',' '))}</p><ul>${r.items.map(i=>`<li>${esc(i.label)}：${esc(i.before)} → ${esc(i.after)}</li>`).join('')}</ul>${r.status==='pending'?'<button type="button" data-cancel-profile>撤回申请</button>':''}</section>`).join('');
  const term=profile.membership,state=term.status_label||({active:'有效',expired:'已到期',gap:'会籍间隔',future:'尚未生效',unrecorded:'待登记'}[term.status]||'会员');
  q('#membership').innerHTML=`<p class="membership-state">${esc(state)}</p>`+(profile.terms.length?profile.terms.map(t=>`<div class="membership-period">${esc(t.start_date)} — ${esc(t.end_date)}<small>${t.voided_at?'已作废 · ':''}${esc(t.note||'会籍记录')}</small></div>`).join(''):'<p class="hint">尚未登记会籍，请联系管理员。</p>');
  q('#current-password-label').hidden=!member.has_password;q('#password-form').elements.current_password.required=member.has_password;
  q('#password-login-label').hidden=member.has_password||!member.needs_login_name;q('#password-form').elements.login.required=!member.has_password&&member.needs_login_name;
  q('#account-note').textContent=member.has_password?'登录账号：'+member.login_name+'。修改密码需验证当前密码。':member.simple_login_enabled?'密码选填，设置后可使用账号密码登录。':'请设置登录密码。';
}
all('[data-view]').forEach(button=>button.onclick=()=>showView(button.dataset.view));
all('[data-login-mode]').forEach(button=>button.onclick=()=>loginMode(button.dataset.loginMode));
for(const id of ['simple-login-form','login-form'])q('#'+id).onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{try{const form=new FormData(event.target);await api(id==='simple-login-form'?'simple-login':'login',id==='simple-login-form'?{name:form.get('name'),phone:form.get('phone')}:{login:form.get('login'),password:form.get('password')});event.target.reset();message('');await loadMember();}catch(error){if(error.message.includes('已设置密码')){q('#login-form').elements.login.value=event.target.elements.phone?.value||'';loginMode('password');}message(error.message);}});};
q('#initial-password-form').onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{try{const data=new FormData(event.target);if(data.get('password')!==data.get('repeat'))throw new Error('两次输入的密码不一致');await api('initial-password',{password:data.get('password'),...(data.get('login')?{login:data.get('login')}:{})});event.target.reset();await loadMember();message('密码已设置',true);}catch(error){q('#setup-error').textContent=error.message;}});};
async function logout(button){await busy(button,async()=>{try{await api('logout',{});showLogin();message('已退出');}catch(error){showLogin();message(error.message);}});}
q('#logout').onclick=()=>logout(q('#logout'));q('#setup-logout').onclick=()=>logout(q('#setup-logout'));
q('#filters').onsubmit=event=>event.preventDefault();q('#day').onchange=()=>{onsite=false;if(q('#day').checkValidity())loadSessions().catch(error=>message(error.message));};q('#venue').onchange=renderSessions;
q('#today').onclick=()=>{onsite=false;q('#day').value=member.today;loadSessions().catch(error=>message(error.message));};q('#onsite').onclick=()=>{onsite=!onsite;q('#day').value=member.today;loadSessions().catch(error=>message(error.message));};
q('#sessions').onclick=event=>{
  if(mutating||q('#sessions').getAttribute('aria-busy')==='true')return;const button=event.target.closest('[data-action]');if(!button)return;
  const card=button.closest('[data-session]'),row=sessions.find(s=>s.id===Number(card.dataset.session));if(!row)return;
  if(button.dataset.action==='enroll'){selected=row;pendingAction=null;q('#booking-form').reset();q('#booking-form').elements.notify_group.disabled=!row.can_announce;q('#booking-error').textContent='';q('#booking-label').textContent=`${member.name} · ${q('#day').value} · ${row.venue_name} · 第${row.number}场 ${row.start}–${row.end}${row.external_substitute?' · 替补报名':''}`;q('#booking-dialog').showModal();return;}
  const guests=button.dataset.action==='cancel_guests'?[...card.querySelectorAll('input:checked')].map(el=>el.value):[];
  if(button.dataset.action==='cancel_guests'&&!guests.length){message('请先勾选要取消的同行');return;}
  if(!confirm(guests.length?'取消选中的同行：'+guests.join('、')+'？':'取消您本人这一场的报名？'))return;
  busy(button,()=>mutate({action:button.dataset.action,day:q('#day').value,venue_id:row.venue_id,session_id:row.id,guests})).catch(error=>message(error.message));
};
q('#booking-form').onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{try{const data=new FormData(event.target),guests=String(data.get('guests')||'').split(/[,，、\n]/).map(s=>s.trim()).filter(Boolean),count=Number(data.get('guest_count'));if(guests.length&&count)throw new Error('同行姓名和人数选择一种填写即可');await mutate({action:'enroll',day:q('#day').value,venue_id:selected.venue_id,session_id:selected.id,guests,guest_count:guests.length||count,onsite:selected.status==='ongoing',notify_group:data.get('notify_group')==='on'});q('#booking-dialog').close();}catch(error){q('#booking-error').textContent=error.message;}});};
all('[data-close]').forEach(button=>button.onclick=()=>q('#'+button.dataset.close).close());
q('#activity-filters').onsubmit=event=>{event.preventDefault();loadActivities().catch(error=>message(error.message));};for(const [id,delta] of [['activities-prev',-1],['activities-next',1]])q('#'+id).onclick=()=>loadActivities(activityOffset+delta*recordPageSize).catch(error=>message(error.message));
q('#activities').onclick=event=>{const button=event.target.closest('[data-cancel-record]');if(!button)return;const row=activityRows[Number(button.dataset.cancelRecord)];if(!row?.can_cancel||!confirm('取消 '+row.name+' 在 '+row.date+' '+row.start+' 的报名？'))return;busy(button,()=>mutate({action:row.guest_index?'cancel_guests':'cancel',day:row.date,venue_id:row.venue_id,session_id:row.session_id,guests:row.guest_index?[row.guest_name||row.name]:[]})).catch(error=>message(error.message));};
q('#record-kinds').onclick=event=>{const button=event.target.closest('[data-record-kind]');if(!button)return;recordKind=button.dataset.recordKind;all('[data-record-kind]').forEach(el=>el.setAttribute('aria-pressed',String(el===button)));loadMatches().catch(error=>message(error.message));};
q('#match-filters').onsubmit=event=>{event.preventDefault();loadMatches().catch(error=>message(error.message));};for(const [id,delta] of [['matches-prev',-1],['matches-next',1]])q('#'+id).onclick=()=>loadMatches(matchOffset+delta*recordPageSize).catch(error=>message(error.message));
q('#profile-form').onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{try{const f=new FormData(event.target);const result=await api('profile',{name:f.get('name'),gender:f.get('gender'),phone:f.get('phone'),level:f.get('level')?Number(f.get('level')):null,group_ids:f.getAll('group_ids').map(Number),show_level:f.has('show_level')});profile=result.profile;paintProfile();paintIdentity();q('#profile-error').textContent='';message(result.message,true);}catch(error){q('#profile-error').textContent=error.message;}});};
q('#profile-requests').onclick=event=>{const button=event.target.closest('[data-cancel-profile]');if(!button)return;busy(button,async()=>{try{const result=await api('profile/cancel',{});profile=result.profile;paintProfile();message(result.message,true);}catch(error){message(error.message);}});};
q('#avatar-file').onchange=async event=>{const input=event.target,file=input.files[0];if(!file)return;const epoch=identityVersion,revision=++avatarVersion;input.disabled=true;q('#avatar-status').textContent='正在保存头像…';try{if(file.size>4*1024*1024)throw new Error('头像请控制在4MB以内');const result=await api('avatar',await file.arrayBuffer(),true);if(epoch!==identityVersion||revision!==avatarVersion)return;profile.avatar_version=result.avatar_version;paintIdentity();q('#avatar-status').textContent='头像已更新';}catch(error){if(epoch===identityVersion&&revision===avatarVersion)q('#avatar-status').textContent=error.message;}finally{if(revision===avatarVersion){input.disabled=false;input.value='';}}};
q('#password-form').onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{try{const data=new FormData(event.target);if(data.get('password')!==data.get('repeat'))throw new Error('两次输入的密码不一致');const result=await api(member.has_password?'password':'initial-password',member.has_password?{current_password:data.get('current_password'),password:data.get('password')}:{password:data.get('password'),...(data.get('login')?{login:data.get('login')}:{})});event.target.reset();await loadMember();message(result.message,true);}catch(error){q('#password-error').textContent=error.message;}});};
q('#request-binding').onclick=()=>busy(q('#request-binding'),async()=>{try{const result=await api('account/request',{});q('#confirmation-command').textContent=result.command;q('#binding-command').hidden=false;q('#recovery-error').textContent='';}catch(error){q('#recovery-error').textContent=error.message;}});
q('#copy-command').onclick=async()=>{try{await navigator.clipboard.writeText(q('#confirmation-command').textContent);q('#copy-command').textContent='已复制';}catch{const range=document.createRange();range.selectNodeContents(q('#confirmation-command'));const selection=getSelection();selection.removeAllRanges();selection.addRange(range);q('#recovery-error').textContent='已选中指令，请复制后发送。';}};
q('#check-binding').onclick=()=>busy(q('#check-binding'),async()=>{try{const result=await api('account/status');if(!result.confirmed)throw new Error('尚未收到确认，请在群里由本人发送指令');q('#recovery-form').hidden=false;q('#binding-command').hidden=true;q('#recovery-error').textContent='';}catch(error){q('#recovery-error').textContent=error.message;}});
q('#recovery-form').onsubmit=event=>{event.preventDefault();busy(event.submitter,async()=>{try{const data=new FormData(event.target);if(data.get('password')!==data.get('repeat'))throw new Error('两次输入的密码不一致');await api('account',{login:'',password:data.get('password')});event.target.reset();q('#recovery-form').hidden=true;await loadMember();message('密码已重设',true);}catch(error){q('#recovery-error').textContent=error.message;}});};
function paintRecordPager(prefix,count,offset){q('#'+prefix+'-count').textContent=`共 ${count} 条`;q('#'+prefix+'-page').textContent=`${count?Math.floor(offset/recordPageSize)+1:0} / ${Math.ceil(count/recordPageSize)}`;q('#'+prefix+'-prev').disabled=offset===0;q('#'+prefix+'-next').disabled=offset+recordPageSize>=count;}
q('.upload-avatar').onkeydown=event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();q('#avatar-file').click();}};
installMemberLibrary();
installMemberArchive();
installDailyMedia();
initialize();
