'use strict';
function robotWorkspaceTabs(){return `<nav class="section-tabs" aria-label="机器人与群"><a href="#bots" data-route="bots" class="${state.route==='bots'?'active':''}">机器人管理</a><a href="#bot-links" data-route="bot-links" class="${state.route==='bot-links'?'active':''}">群关联</a></nav>`;}
function robotManagerMarkup(){
 return head('机器人管理','',btn('新建机器人','bot-new','primary'))+`<div class="robot-overview"><span><strong>${state.bots.length}</strong> 个机器人</span></div><div class="stack robot-manager">${state.bots.map(bot=>`<article class="robot-card" data-bot-id="${attr(bot.id)}"><button type="button" class="robot-card-summary" aria-expanded="false" aria-label="${attr('设置 '+bot.name)}">${robotSettingsSummary(bot)}</button>${botDrawerMarkup(bot)}</article>`).join('')||empty('尚未创建机器人','',btn('新建机器人','bot-new','primary'))}</div>`;
}

// Layout is a browser preference scoped to this club, never connection data.
function relationLayoutKey(){
  const club=typeof clubIdentity==='function'?clubIdentity().id:(typeof location!=='undefined'?location.pathname.split('/admin')[0]:'default');
  return 'gatherspace.graph.v1:'+club;
}
function readRelationLayout(){
  try{const raw=localStorage.getItem(relationLayoutKey());if(!raw||raw.length>100000)return {positions:{}};const value=JSON.parse(raw);return value?.version===1&&value.positions&&typeof value.positions==='object'&&!Array.isArray(value.positions)?value:{positions:{}};}catch{return {positions:{}};}
}
function savedNodePosition(key,x,y){const value=readRelationLayout().positions[key];return value&&Number.isFinite(value.x)&&Number.isFinite(value.y)&&value.x>=12&&value.y>=12&&value.x<=6000&&value.y<=6000?{x:value.x,y:value.y}:{x,y};}
function relationLayout(bots,channels,groups){
  const connected=channels.filter(c=>!c.archived),index=new Map(groups.map((g,i)=>[g.id,i]));
  const ordered=[...bots].sort((a,b)=>(index.get(connected.find(c=>c.bot_id===a.id)?.group_id)??groups.length)-(index.get(connected.find(c=>c.bot_id===b.id)?.group_id)??groups.length));
  const height=Math.max(360,ordered.length*132+90,groups.length*148+90);
  const result={width:900,height,bots:ordered.map((bot,i)=>({bot,...savedNodePosition('bot:'+bot.id,32,58+i*132)})),groups:groups.map((group,i)=>({group,...savedNodePosition('group:'+group.id,636,58+(i+.5)*(height-100)/Math.max(1,groups.length)-40)})),channels:connected};
  for(const node of [...result.bots,...result.groups]){result.width=Math.max(result.width,node.x+264);result.height=Math.max(result.height,node.y+130);}
  return result;
}
function relationCurve(a,b){
  const right=a.x<=b.x,from={x:a.x+(right?232:0),y:a.y+49},to={x:b.x+(right?0:232),y:b.y+49},bend=Math.max(70,Math.abs(to.x-from.x)*.45)*(right?1:-1);
  return {d:`M ${from.x} ${from.y} C ${from.x+bend} ${from.y} ${to.x-bend} ${to.y} ${to.x} ${to.y}`,x:(from.x+to.x)/2,y:(from.y+to.y)/2};
}
function graphConnectionLabel(c){return c.send_configured?(c.receive_commands?'收 / 发':'仅发送'):(c.receive_commands?'仅接收':'未配置');}
function relationGraphMarkup(bots,channels,groups){
  const layout=relationLayout(bots,channels,groups),lines=[],nodes=[];
  for(const {bot,x,y} of layout.bots){
    const channel=layout.channels.find(c=>c.bot_id===bot.id),[status,tone]=botStatus(bot,channel);
    const data=`data-bot-id="${attr(bot.id)}" data-id="${attr(channel?.id||'')}"`;
    nodes.push(`<button class="relation-node relation-bot" data-node-key="bot:${attr(bot.id)}" title="拖动调整布局；点击配置连接" style="left:${x}px;top:${y}px" data-action="${channel?'channel-edit':'channel-new'}" ${data}><span class="relation-node-top">${icon('bot')}<span class="relation-node-type">机器人</span></span><strong>${e(bot.name)}</strong><span class="relation-node-meta"><i class="relation-state-dot ${tone}" aria-hidden="true"></i><span>${status}</span>${channel?'':'选择群 →'}</span></button>`);
    const end=layout.groups.find(g=>g.group.id===channel?.group_id||(!channel?.group_id&&g.group.chat_id===channel?.chat_id));
    if(end){
      const curve=relationCurve({x,y},end),d=curve.d;
      lines.push(`<g data-from="bot:${attr(bot.id)}" data-to="group:${attr(end.group.id)}" class="relation-edge ${channel.active?'':'is-paused'}" role="button" tabindex="0" aria-label="${attr(bot.name+'连接到'+end.group.name+'，配置收发地址')}" data-action="channel-edit" ${data}><path class="relation-edge-hit" d="${d}"/><path class="relation-edge-line" d="${d}"/></g>`);
      nodes.push(`<button class="relation-edge-label" data-edge-label="${attr(channel.id)}" style="left:${curve.x}px;top:${curve.y}px" data-action="channel-edit" ${data} aria-label="${attr(bot.name+'收发配置')}">${graphConnectionLabel(channel)}</button>`);
    }
  }
  for(const {group,x,y} of layout.groups){
    const count=layout.channels.filter(c=>c.group_id===group.id).length;
    nodes.push(`<button class="relation-node relation-group" data-node-key="group:${attr(group.id)}" title="拖动调整布局；点击编辑群" style="left:${x}px;top:${y}px" data-action="group-edit" data-id="${attr(group.id)}"><span class="relation-node-top">${icon('users')}<span class="relation-node-type">群</span></span><strong>${e(group.name)}</strong><span class="relation-node-meta">${count} 个机器人 · ${group.chat_id?'已识别':'待识别'}</span></button>`);
  }
  return `<div class="relation-viewport" tabindex="0" aria-label="机器人与群连接图，拖动节点调整布局，方向键微调，点击编辑"><div class="relation-world" data-width="${layout.width}" data-height="${layout.height}" style="width:${layout.width}px;height:${layout.height}px"><div class="relation-canvas" style="width:${layout.width}px;height:${layout.height}px"><svg class="relation-edges" width="${layout.width}" height="${layout.height}" aria-label="机器人到群的连接">${lines.join('')}</svg>${nodes.join('')}</div></div></div>`;
}
function robotRelationsMarkup(){
 const groups=state.page.botGroups||[],selected=state.botGroupFilter||'';
 const shownGroups=selected?groups.filter(g=>g.id===selected):groups,channels=state.channels.filter(c=>!c.archived&&(!selected||c.group_id===selected));
 const bots=selected?state.bots.filter(b=>channels.some(c=>c.bot_id===b.id)):state.bots;
 return head('群关联','',btn('新建群','group-new','primary'))+`<div class="group-relations-layout"><aside class="group-directory" aria-label="群管理"><header class="group-directory-heading"><h2>群</h2><span>${groups.length}</span></header>${groups.map(g=>{const count=state.channels.filter(c=>!c.archived&&c.group_id===g.id).length;return `<article class="group-directory-card"><div><strong>${e(g.name)}</strong><span>${count} 个机器人 · ${g.chat_id?'已连接':'等待识别'}</span></div><details class="group-menu"><summary aria-label="${attr(g.name+'操作')}">•••</summary><div>${btn('重命名','group-edit','quiet',`data-id="${attr(g.id)}"`)}${btn('删除群','group-delete','danger-quiet',`data-id="${attr(g.id)}"`)}</div></details><button type="button" class="group-view-link" data-graph-group="${attr(g.id)}">查看连接 <span aria-hidden="true">↗</span></button></article>`;}).join('')||'<p class="caption">新建一个群，再连接机器人。</p>'}</aside><section class="panel relation-board" aria-label="群连接"><div class="relation-toolbar"><label class="graph-filter-label">连接范围<select data-graph-filter aria-label="连接范围"><option value="">所有连接</option>${groups.map(g=>`<option value="${attr(g.id)}"${selected===g.id?' selected':''}>${e(g.name)}</option>`).join('')}</select></label><span class="graph-save-status" role="status" title="布局自动保存在本浏览器中" data-graph-saved></span><div class="actions"><button class="btn small" data-graph-reset>重置布局</button><button class="btn small" data-graph-zoom="-0.15" aria-label="缩小连接图">−</button><button class="btn small" data-graph-fit>适应宽度</button><button class="btn small" data-graph-zoom="0.15" aria-label="放大连接图">＋</button></div></div>${relationGraphMarkup(bots,channels,shownGroups)}${!bots.length?'<p class="relation-empty">本群暂无机器人，可在“所有连接”中选择机器人关联。</p>':''}</section></div>`;
}

function bindRelationGraph(){
  const area=$('.relation-viewport'),world=$('.relation-world'),canvas=$('.relation-canvas');
  if(!area||!Number(world?.dataset?.width))return;
  const nodes=[...canvas.querySelectorAll('[data-node-key]')],positions=new Map(nodes.map(node=>[node.dataset.nodeKey,{x:parseFloat(node.style.left),y:parseFloat(node.style.top)}]));
  let zoom=1,drag=null,suppressClick=0,saveTimer;
  const saved=readRelationLayout();
  function paint(){
    let width=900,height=360;
    for(const node of nodes){const p=positions.get(node.dataset.nodeKey);node.style.left=p.x+'px';node.style.top=p.y+'px';width=Math.max(width,p.x+264);height=Math.max(height,p.y+130);}
    for(const edge of canvas.querySelectorAll('.relation-edge')){
      const a=positions.get(edge.dataset.from),b=positions.get(edge.dataset.to);if(!a||!b)continue;
      const curve=relationCurve(a,b);edge.querySelectorAll('path').forEach(path=>path.setAttribute('d',curve.d));
      const label=[...canvas.querySelectorAll('[data-edge-label]')].find(item=>item.dataset.edgeLabel===edge.dataset.id);if(label){label.style.left=curve.x+'px';label.style.top=curve.y+'px';}
    }
    world.dataset.width=width;world.dataset.height=height;canvas.style.width=width+'px';canvas.style.height=height+'px';
    const svg=canvas.querySelector('svg');svg.setAttribute('width',width);svg.setAttribute('height',height);
    world.style.width=width*zoom+'px';world.style.height=height*zoom+'px';
  }
  const scale=value=>{zoom=Math.min(1.5,Math.max(.4,value));canvas.style.transform=`scale(${zoom})`;paint();};
  function save(){
    const value=readRelationLayout();value.version=1;value.zoom=zoom;
    for(const [key,p] of positions)value.positions[key]={x:Math.round(p.x),y:Math.round(p.y)};
    const status=$('[data-graph-saved]');
    try{localStorage.setItem(relationLayoutKey(),JSON.stringify(value));if(status)status.textContent='布局已保存';}catch{if(status)status.textContent='布局未保存';}
  }
  function laterSave(){clearTimeout(saveTimer);saveTimer=setTimeout(save,180);}
  $$('[data-graph-zoom]').forEach(button=>button.onclick=()=>{scale(zoom+Number(button.dataset.graphZoom));save();});
  $('[data-graph-fit]').onclick=()=>{scale(Math.min(1,(area.clientWidth-16)/Number(world.dataset.width)));save();};
  $('[data-graph-reset]').onclick=()=>{clearTimeout(saveTimer);try{localStorage.removeItem(relationLayoutKey());}catch{}renderRoute();};
  scale(Number.isFinite(saved.zoom)?saved.zoom:Math.min(1,(area.clientWidth-16)/Number(world.dataset.width)));
  $('[data-graph-filter]').onchange=event=>{state.botGroupFilter=event.target.value;renderRoute();};
  $$('[data-graph-group]').forEach(button=>button.onclick=()=>{state.botGroupFilter=button.dataset.graphGroup;renderRoute();});
  area.addEventListener('keydown',event=>{
    const node=event.target.closest('[data-node-key]');
    if(node&&['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(event.key)){
      event.preventDefault();const p=positions.get(node.dataset.nodeKey),step=event.shiftKey?40:10;
      p.x=Math.max(12,Math.min(6000,p.x+(event.key==='ArrowRight'?step:event.key==='ArrowLeft'?-step:0)));
      p.y=Math.max(12,Math.min(6000,p.y+(event.key==='ArrowDown'?step:event.key==='ArrowUp'?-step:0)));paint();laterSave();return;
    }
    const edge=event.target.closest('.relation-edge');if(edge&&(event.key==='Enter'||event.key===' ')){event.preventDefault();editChannelScope(edge.dataset.botId,edge.dataset.id);}
  });
  area.addEventListener('click',event=>{if(Date.now()<suppressClick){event.preventDefault();event.stopImmediatePropagation();}},true);
  area.addEventListener('pointerdown',event=>{
    if(event.button!==0)return;
    const node=event.target.closest('[data-node-key]');
    if(node){const start={...positions.get(node.dataset.nodeKey)};drag={node,start,x:event.clientX,y:event.clientY,moved:false};node.setPointerCapture(event.pointerId);node.focus({preventScroll:true});event.preventDefault();}
    else if(!event.target.closest('button,[role=button]')&&event.pointerType!=='touch'){drag={x:event.clientX,y:event.clientY,left:area.scrollLeft,top:area.scrollTop,moved:false};area.setPointerCapture(event.pointerId);}
  });
  area.addEventListener('pointermove',event=>{
    if(!drag)return;const dx=event.clientX-drag.x,dy=event.clientY-drag.y;if(!drag.moved&&Math.hypot(dx,dy)<5)return;drag.moved=true;
    if(drag.node){drag.node.classList.add('is-dragging');positions.set(drag.node.dataset.nodeKey,{x:Math.max(12,Math.min(6000,drag.start.x+dx/zoom)),y:Math.max(12,Math.min(6000,drag.start.y+dy/zoom))});paint();}
    else{area.scrollLeft=drag.left-dx;area.scrollTop=drag.top-dy;}
  });
  function finish(cancelled=false){if(!drag)return;const current=drag;drag=null;if(current.node){current.node.classList.remove('is-dragging');if(cancelled){positions.set(current.node.dataset.nodeKey,current.start);paint();}else if(current.moved)save();}if(current.moved)suppressClick=Date.now()+300;}
  area.addEventListener('pointerup',()=>finish());area.addEventListener('pointercancel',()=>finish(true));
}
