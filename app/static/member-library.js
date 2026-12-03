/* Member-owned collections: bounded pages, capture-date groups, protected originals. */
let libraryVersion=0,libraryOffset=0,libraryRows=[];
const libraryPageSize=24;
const visibleLibraryTag=tag=>!/^\d{4}-\d{2}-\d{2}$/.test(tag);
function resetMemberLibrary(clear=true){
  libraryVersion++;q('#library-dialog')?.close();
  q('#library-detail')?.querySelectorAll('video').forEach(video=>video.pause());
  if(clear){libraryRows=[];libraryOffset=0;q('#library-wall')?.replaceChildren();q('#library-detail')?.replaceChildren();q('#library-tags')?.replaceChildren();q('#library-filters')?.reset();q('#library-count').textContent='';q('#library-page').textContent='';q('#library-prev').disabled=q('#library-next').disabled=true;}
}
const mediaDay=row=>(row.captured_at||row.event_date||row.created_at||'').slice(0,10);
function libraryCard(row){
  const photo=row.kind==='image',video=row.kind==='video',label=row.caption||row.name;
  const tags=[...new Set([...row.personal_tags,...row.tags])].filter(visibleLibraryTag);
  return `<figure class="gs-photo-card"><button type="button" class="gs-photo-preview" data-library-open="${esc(row.id)}" aria-label="查看 ${esc(label)}">${photo?`<img src="${esc(local(row.thumbnail_url))}" alt="${esc(label)}" loading="lazy" decoding="async">`:`<span class="gs-media-placeholder" data-icon="${video?'play':'file'}"></span><span class="gs-media-kind">${video?'视频':'文件'}</span>`}</button><figcaption><strong>${esc(label)}</strong><span class="gs-photo-origin">${esc(row.event_title)}</span><div class="gs-photo-tags">${tags.slice(0,3).map(tag=>`<button type="button" data-library-tag="${esc(tag)}">#${esc(tag)}</button>`).join('')}${tags.length>3?`<span>+${tags.length-3}</span>`:''}</div></figcaption></figure>`;
}
function paintLibraryWall(rows){
  if(!rows.length)return '<div class="empty gs-library-empty"><span data-icon="camera"></span><p>暂无符合条件的收录</p><button type="button" data-library-events>浏览赛事照片</button></div>';
  const months=new Map();
  for(const row of rows){const day=mediaDay(row),month=day.slice(0,7);if(!months.has(month))months.set(month,new Map());const days=months.get(month);if(!days.has(day))days.set(day,[]);days.get(day).push(row);}
  return [...months].map(([month,days])=>`<section class="gs-photo-month"><h3>${esc(month.slice(0,4))}<span>${Number(month.slice(5))}月</span></h3>${[...days].map(([day,items])=>`<section class="gs-photo-day"><time datetime="${esc(day)}"><strong>${esc(day.slice(8))}</strong><span>${['周日','周一','周二','周三','周四','周五','周六'][new Date(day+'T12:00:00').getDay()]||''}</span></time><div class="gs-photo-grid">${items.map(libraryCard).join('')}</div></section>`).join('')}</section>`).join('');
}
async function loadMemberLibrary(offset=0){
  const version=++libraryVersion,identity=identityVersion,wall=q('#library-wall');
  const query=params(q('#library-filters'));query.set('timeline','true');query.set('limit',libraryPageSize);query.set('offset',Math.max(0,offset));
  wall.setAttribute('aria-busy','true');wall.inert=true;q('#library-prev').disabled=true;q('#library-next').disabled=true;
  const current=()=>version===libraryVersion&&identity===identityVersion&&activeView==='media'&&member;
  try{
    const data=await api('collection?'+query);if(!current())return;
    if(data.count&&offset>=data.count)return loadMemberLibrary(Math.floor((data.count-1)/libraryPageSize)*libraryPageSize);
    libraryRows=data.rows;libraryOffset=data.offset;wall.innerHTML=paintLibraryWall(data.rows);wall.scrollTop=0;
    q('#library-count').textContent=`共 ${data.count} 项`;q('#library-page').textContent=`${data.count?Math.floor(data.offset/libraryPageSize)+1:0} / ${Math.ceil(data.count/libraryPageSize)}`;
    q('#library-prev').disabled=data.offset===0;q('#library-next').disabled=data.offset+libraryPageSize>=data.count;
    const chosen=String(query.get('tag')||'');
    q('#library-tags').innerHTML=`<button type="button" data-library-tag="" aria-pressed="${!chosen}">全部</button>`+data.tags.filter(visibleLibraryTag).slice(0,18).map(tag=>`<button type="button" data-library-tag="${esc(tag)}" aria-pressed="${chosen===tag}">#${esc(tag)}</button>`).join('');
  }catch(error){if(current()){wall.innerHTML='<p class="error" role="alert">'+esc(error.message)+'</p>';q('#library-count').textContent='读取失败';q('#library-page').textContent='';}}
  finally{if(current()){wall.inert=false;wall.removeAttribute('aria-busy');}}
}
function openLibraryItem(id){
  const row=libraryRows.find(item=>item.id===id);if(!row)return;const ownerIdentity=identityVersion;
  const url=local(row.url),label=row.caption||row.name;
  q('#library-detail-title').textContent=label;
  q('#library-detail').innerHTML=`<div class="gs-media-full">${row.kind==='image'?`<img src="${esc(url)}" alt="${esc(label)}">`:row.kind==='video'?`<video controls playsinline preload="metadata" src="${esc(url)}" aria-label="${esc(label)}"></video>`:'<span data-icon="file"></span>'}</div><div class="gs-media-meta"><p>${esc(mediaDay(row))} · ${esc(row.event_title)}</p><div class="gs-photo-tags">${row.tags.map(tag=>`<span>#${esc(tag)}</span>`).join('')}</div><form id="library-edit"><label>个人标签<input name="tags" value="${esc(row.personal_tags.join('，'))}" maxlength="800" placeholder="如：本人、决赛"></label><label>备注<input name="note" value="${esc(row.note)}" maxlength="300"></label><p class="error" role="alert"></p><footer><a href="${esc(url+'?download=true')}" download>下载原文件</a><button type="button" class="quiet" id="library-remove">移出收录</button><button type="submit" class="primary">保存标签</button></footer></form></div>`;
  q('#library-edit').onsubmit=event=>{event.preventDefault();const identity=identityVersion,form=event.target;busy(event.submitter,async()=>{try{const data=new FormData(form);await api('media/'+row.id+'/collection',{selected:true,tags:String(data.get('tags')).split(/[,，、\n]/).filter(Boolean),note:data.get('note')});if(identity!==identityVersion)return;q('#library-dialog').close();await loadMemberLibrary(libraryOffset);message('标签已保存',true);}catch(error){if(form.isConnected)form.querySelector('.error').textContent=error.message;}});};
  q('#library-remove').onclick=event=>{if(!confirm('将此素材移出个人收录？原文件会保留。'))return;busy(event.currentTarget,async()=>{const identity=identityVersion;await api('media/'+row.id+'/collection',{selected:false});if(identity!==identityVersion)return;q('#library-dialog').close();await loadMemberLibrary(libraryOffset);}).catch(error=>{const errorNode=q('#library-edit .error');if(errorNode&&ownerIdentity===identityVersion)errorNode.textContent=error.message;});};
  q('#library-dialog').showModal();
}
function installMemberLibrary(){
  q('#library-filters').onsubmit=event=>{event.preventDefault();loadMemberLibrary();};
  const filter=event=>{const button=event.target.closest('[data-library-tag]');if(button){q('#library-filters').elements.tag.value=button.dataset.libraryTag;loadMemberLibrary();}};
  q('#library-tags').onclick=filter;q('#library-wall').onclick=event=>{filter(event);const open=event.target.closest('[data-library-open]');if(open)openLibraryItem(open.dataset.libraryOpen);if(event.target.closest('[data-library-events]'))showView('matches');};
  q('#library-prev').onclick=()=>loadMemberLibrary(libraryOffset-libraryPageSize);q('#library-next').onclick=()=>loadMemberLibrary(libraryOffset+libraryPageSize);
  q('#library-close').onclick=()=>q('#library-dialog').close();
  q('#library-dialog').addEventListener('close',()=>q('#library-detail').querySelectorAll('video').forEach(video=>video.pause()));
  q('#event-archive-dialog').addEventListener('close',()=>{if(member&&activeView==='media')loadMemberLibrary(libraryOffset);});
}
