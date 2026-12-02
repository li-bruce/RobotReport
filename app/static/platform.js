'use strict';
(() => {
  const main=document.querySelector('#platform-main'),dialog=document.querySelector('#platform-dialog');
  const $=s=>document.querySelector(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let csrf='',setup=false,clubs=[],sports=[],rules=[],tab='clubs';
  async function call(path,body,method){
    const response=await fetch('/platform/'+path,{method:method||(body===undefined?'GET':'POST'),credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},...(body===undefined?{}:{body:JSON.stringify(body)})});
    const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'操作未完成，请检查后重试。');return result;
  }
  function notify(message){$('#platform-status').textContent=message;setTimeout(()=>$('#platform-status').textContent='',6000);}
  function bind(form,handler){form.onsubmit=async event=>{event.preventDefault();const button=form.querySelector('[type=submit]');button.disabled=true;form.querySelector('.error').textContent='';try{await handler(new FormData(form));}catch(error){form.querySelector('.error').textContent=error.message;}finally{button.disabled=false;}};}
  const input=(label,name,value='',type='text',extra='')=>`<label>${esc(label)}<input name="${esc(name)}" value="${esc(value)}" type="${type}" ${extra}></label>`;
  const select=(label,name,values,current)=>`<label>${esc(label)}<select name="${name}">${values.map(([v,n])=>`<option value="${esc(v)}"${String(v)===String(current)?' selected':''}>${esc(n)}</option>`).join('')}</select></label>`;
  const end=label=>`<div class="error" role="alert"></div><div class="actions"><button type="button" data-close>取消</button><button class="primary" type="submit">${label}</button></div>`;
  function modal(title,content,handler){$('#dialog-body').innerHTML=`<header class="dialog-heading"><h2>${esc(title)}</h2><button type="button" class="gs-icon-close" aria-label="关闭窗口" data-close><span data-icon="close"></span></button></header><form class="stack">${content}</form>`;dialog.showModal();dialog.querySelectorAll('[data-close]').forEach(button=>button.onclick=()=>dialog.close());bind(dialog.querySelector('form'),handler);}
  function login(message=''){
    $('#logout').hidden=true;main.innerHTML=`<section class="platform-login"><h1>平台管理员</h1><p>管理俱乐部与共用赛事规则</p><form class="stack">${input('平台管理员密码','password','','password','required autocomplete="current-password"')}<div class="error" role="alert">${esc(message)}</div><button type="submit" class="primary">登录</button></form></section>`;
    bind(main.querySelector('form'),async data=>{const r=await call('auth/login',{password:data.get('password')});csrf=r.csrf_token;setup=r.password_setup;await render();});
  }
  function passwordForm(required=false){
    const content=`${required?'<p>首次登录，请设置独立的平台密码。原俱乐部密码保持不变。</p>':''}${input('当前平台密码','current_password','','password','required autocomplete="current-password"')}${input('新平台密码','new_password','','password','required minlength="12" autocomplete="new-password"')}${input('再次输入新密码','confirm','','password','required minlength="12" autocomplete="new-password"')}${end('保存新密码')}`;
    const handler=async data=>{if(data.get('new_password')!==data.get('confirm'))throw Error('两次密码不一致。');await call('auth/password',Object.fromEntries(data));dialog.close();csrf='';login('平台密码已设置，请重新登录。');};
    if(required){main.innerHTML=`<section class="platform-login"><h1>设置平台密码</h1><form class="stack">${content}</form></section>`;main.querySelector('[data-close]').hidden=true;bind(main.querySelector('form'),handler);}else modal('修改平台密码',content,handler);
  }
  async function render(){
    $('#logout').hidden=false;if(setup)return passwordForm(true);
    const data=await call('api/clubs');clubs=data.clubs;sports=data.sports;
    main.innerHTML=`<div class="heading"><h1>平台管理</h1><button class="quiet" data-password><span data-icon="key"></span>修改密码</button></div><div class="gs-platform-workspace"><nav class="platform-nav" aria-label="平台功能"><button data-tab="clubs"${tab==='clubs'?' aria-current="page"':''}><span data-icon="building"></span><span>俱乐部</span></button><button data-tab="rules"${tab==='rules'?' aria-current="page"':''}><span data-icon="trophy"></span><span>赛事规则</span></button><button data-tab="storage"${tab==='storage'?' aria-current="page"':''}><span data-icon="storage"></span><span>数据与迁移</span></button><button data-tab="audit"${tab==='audit'?' aria-current="page"':''}><span data-icon="history"></span><span>操作记录</span></button></nav><div id="platform-content"></div></div>`;
    main.querySelector('[data-password]').onclick=()=>passwordForm();main.querySelectorAll('[data-tab]').forEach(button=>button.onclick=async()=>{tab=button.dataset.tab;await safe(render);});
    if(tab==='clubs')renderClubs();else if(tab==='rules')await renderRules();else if(tab==='storage')await GatherStorage.render($('#platform-content'),call,esc,notify);else await renderAudit();
  }
  function renderClubs(){
    $('#platform-content').innerHTML=`<div class="heading"><h2>俱乐部 <span class="gs-count">${clubs.length}</span></h2><button class="primary" data-create>新建俱乐部</button></div><div class="club-grid">${clubs.map(c=>`<article class="club-card" data-club="${c.id}"><header><span class="gs-club-mark" data-icon="building"></span><h2>${esc(c.name)}</h2><span class="badge ${c.status}">${({active:'使用中',archived:'已停用',failed:'初始化失败',provisioning:'初始化中'})[c.status]||esc(c.status)}</span></header><p>${c.sport_ids.map(id=>esc(sports.find(s=>s.id===id)?.name||id)).join(' · ')}</p><div class="club-actions">${c.status==='active'?'<button class="primary" data-action="enter">进入后台</button>':''}<button data-action="edit">设置</button><button data-action="admins">管理员</button><button data-action="reset">重置密码</button>${['active','archived'].includes(c.status)?`<button data-action="${c.status==='active'?'archive':'restore'}" class="${c.status==='active'?'danger':''}">${c.status==='active'?'移除俱乐部':'恢复使用'}</button>`:''}</div></article>`).join('')}</div>`;
    $('[data-create]').onclick=()=>clubForm();main.querySelectorAll('[data-club]').forEach(card=>card.querySelectorAll('[data-action]').forEach(button=>button.onclick=()=>safe(()=>clubAction(clubs.find(c=>c.id===card.dataset.club),button.dataset.action))));
  }
  function clubForm(club){
    modal(club?'俱乐部设置':'新建俱乐部',`${input('俱乐部名称','name',club?.name||'','text','required maxlength="80"')}<fieldset><legend>开展的运动</legend><div class="checks">${sports.map(s=>`<label><input type="checkbox" name="sport_ids" value="${s.id}"${(club?.sport_ids||['badminton']).includes(s.id)?' checked':''}>${esc(s.name)}</label>`).join('')}</div></fieldset>${select('主要运动','default_sport',sports.map(s=>[s.id,s.name]),club?.default_sport||'badminton')}${club?'':input('俱乐部管理员密码','password','','password','required minlength="12" autocomplete="new-password"')}${end(club?'保存':'创建俱乐部')}`,async data=>{const body={name:data.get('name'),sport_ids:data.getAll('sport_ids'),default_sport:data.get('default_sport'),...(club?{expected_version:club.version}:{password:data.get('password')})};await call('api/clubs'+(club?'/'+club.id:''),body,club?'PATCH':'POST');dialog.close();notify(club?'俱乐部已更新。':'俱乐部已创建。');await render();});
  }
  async function clubAction(club,action){
    const base='api/clubs/'+club.id;
    if(action==='edit')return clubForm(club);
    if(action==='enter'){const result=await call(base+'/enter',{});location.assign(result.url);return;}
    if(action==='reset')return modal('重置 · '+club.name,input('新管理员密码','password','','password','required minlength="12" autocomplete="new-password"')+end('重置密码'),async data=>{await call(base+'/password',{password:data.get('password')});dialog.close();notify('密码已重置，原登录会话已退出。');});
    if(action==='admins'){
      const result=await call(base+'/members');
      return modal('管理员 · '+club.name,`<p>管理员具备本俱乐部全部管理权限。</p><div class="member-list">${result.members.length?result.members.map(m=>`<label class="member-choice"><input type="checkbox" name="user_ids" value="${esc(m.user_id)}"${m.roles.includes('club_admin')?' checked':''}>${esc(m.name)}</label>`).join(''):'<p>请先在俱乐部内导入或审核会员。</p>'}</div>${end('保存管理员')}`,async data=>{await call(base+'/admins',{user_ids:data.getAll('user_ids')},'PUT');dialog.close();notify('管理员已更新。');});
    }
    if(action==='archive'){
      return modal('移除 · '+club.name,`<p>停用登录、机器人和定时任务。业务历史保留，可恢复。</p>${end('确认移除')}`,async()=>{await call(base,undefined,'DELETE');dialog.close();await render();});
    }
    await call(base+'/restore',{});await render();
  }
  async function renderRules(){
    const data=await call('api/rules');rules=data.rules;const latest=rules.filter(r=>!rules.some(s=>s.id===r.id&&s.version>r.version));
    $('#platform-content').innerHTML=`<div class="heading"><h2>按运动共用</h2><button class="primary" data-new-rule>新建规则</button></div><div class="rule-list gs-rule-grid">${latest.map(r=>`<article class="rule-card"><header><div><h2>${esc(r.name)}</h2><p>${esc(sports.find(s=>s.id===r.sport_id)?.name)} · 版本 ${r.version} · ${r.active?'启用':'停用'}</p></div><button data-rule="${esc(r.id)}">编辑</button></header><p>${r.settings.discipline==='teams'?`每队 ${r.settings.team_size} 人`:'单打 / 双打'} · ${r.settings.points} 分 · ${r.settings.best_of} 局</p></article>`).join('')}</div>`;
    $('[data-new-rule]').onclick=()=>ruleForm();main.querySelectorAll('[data-rule]').forEach(b=>b.onclick=()=>ruleForm(latest.find(r=>r.id===b.dataset.rule)));
  }
  function ruleForm(rule){
    const s=rule?.settings||{},team=!rule||s.discipline==='teams';
    modal(rule?'更新规则版本':'新建组队规则',`${input('规则名称','name',rule?.name||'','text','required maxlength="80"')}${rule?`<p>${esc(sports.find(x=>x.id===rule.sport_id)?.name)} · 当前版本 ${rule.version}</p>`:select('运动分类','sport_id',sports.map(x=>[x.id,x.name]),'air_volleyball')}${team?input('每队人数','team_size',s.team_size||5,'number','required min="1" max="20"'):''}<div class="form-row">${input('每局目标分','points',s.points||21,'number','required min="1" max="100"')}${input('封顶分','cap',s.cap||30,'number','required min="1" max="150"')}${select('比赛局数','best_of',[[1,'一局'],[3,'三局两胜'],[5,'五局三胜']],s.best_of||3)}${select('领先分数','win_by',[[1,'1分'],[2,'2分']],s.win_by||2)}${input('决胜局目标分','deciding_points',s.deciding_points||s.points||15,'number','required min="1" max="100"')}${input('决胜局封顶分','deciding_cap',s.deciding_cap||s.cap||30,'number','required min="1" max="150"')}</div><label class="member-choice"><input type="checkbox" name="active"${!rule||rule.active?' checked':''}>启用新建赛事使用</label><p>保存为新版本，已创建的赛事保持原规则。</p>${end('保存新版本')}`,async data=>{const settings={...s,...Object.fromEntries(['points','cap','best_of','win_by','deciding_points','deciding_cap'].map(k=>[k,Number(data.get(k))]))};if(team)Object.assign(settings,{discipline:'teams',team_size:Number(data.get('team_size')),formats:s.formats||['team_round_robin','team_knockout']});await call('api/rules',{...(rule?{id:rule.id}:{}),name:data.get('name'),sport_id:rule?.sport_id||data.get('sport_id'),expected_version:rule?.version||0,settings,active:data.has('active')});dialog.close();await render();});
  }
  async function renderAudit(){const data=await call('api/audit');const labels={'club.create':'新建俱乐部','club.update':'修改俱乐部','club.active':'启用俱乐部','club.archived':'移除俱乐部','club.enter':'进入俱乐部后台','club.password':'重置俱乐部密码','club.admins':'修改管理员'};$('#platform-content').innerHTML=`<div class="rule-list gs-audit-list">${data.records.map(r=>`<article class="rule-card"><strong>${esc(labels[r.action]||r.action)}</strong><p>${esc(clubs.find(c=>c.id===r.club_id)?.name||'平台')} · ${esc(r.created_at.replace('T',' ').slice(0,19))}</p></article>`).join('')||'<p class="empty">暂无操作记录</p>'}</div>`;}
  async function safe(fn){try{await fn();}catch(error){notify(error.message);}}
  $('#logout').onclick=()=>safe(async()=>{await call('auth/logout',{});csrf='';login();});
  (async()=>{try{const s=await call('auth/session');csrf=s.csrf_token;setup=s.password_setup;await render();}catch{login();}})();
})();
