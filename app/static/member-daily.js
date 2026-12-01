/* Daily media shares the authenticated archive, without requiring a tournament. */
let dailyVersion=0,dailyOptions=null,dailyBusy=false,dailyQueue=null,dailyOptionsVersion=0;
function resetDailyMedia(){dailyVersion++;dailyOptionsVersion++;dailyBusy=false;dailyQueue=null;dailyOptions=null;const slot=q('#daily-upload-slot');slot.hidden=true;slot.replaceChildren();}
const dailyVisibility=(value,groups=true)=>[['groups','同组可见'],['club','全俱乐部可见'],['owner','仅本人可见']].filter(([key])=>groups||key!=='groups').map(([key,label])=>`<option value="${key}"${key===value?' selected':''}>${label}</option>`).join('');
async function openDailyAlbum(){
  resetDailyMedia();archiveMode='daily';archiveEvent=null;archiveRows=[];archiveQuery={tag:'',kind:'',date_from:'',date_to:''};archiveTab='media';
  q('#archive-title').textContent='日常相册';q('#archive-subtitle').textContent='照片、视频与日常活动记录';q('#archive-tabs').replaceChildren();q('#archive-body').textContent='正在读取…';
  if(!q('#event-archive-dialog').open)q('#event-archive-dialog').showModal();
  const version=dailyVersion,identity=identityVersion;
  try{const options=await api('daily-media/options');if(version!==dailyVersion||identity!==identityVersion)return;dailyOptions=options;paintDailyUpload();await showArchiveTab('media');}
  catch(error){if(version===dailyVersion&&identity===identityVersion)q('#archive-body').textContent=error.message;}
}
function dailyFilterFields(){return `<label>开始日期<input type="date" name="date_from" value="${esc(archiveQuery.date_from||'')}" max="${esc(member.today)}"></label><label>结束日期<input type="date" name="date_to" value="${esc(archiveQuery.date_to||'')}" max="${esc(member.today)}"></label>`;}
function paintDailyUpload(){
  const slot=q('#daily-upload-slot');slot.hidden=false;
  slot.innerHTML=`<details class="daily-upload"><summary>上传日常照片 / 视频</summary><form id="daily-upload-form"><fieldset id="daily-upload-fields"><label>照片或视频<input name="files" type="file" accept=".png,.jpg,.jpeg,.webp,.mp4,.webm" multiple required><small class="hint">一次最多10个 · 照片10MiB，视频100MiB</small></label><div class="daily-upload-grid"><label>活动日期<input name="day" type="date" required max="${esc(dailyOptions.today)}" value="${esc(dailyOptions.day)}"></label><label>可见范围<select name="visibility">${dailyVisibility(dailyOptions.default_visibility,dailyOptions.groups.length>0)}</select></label><label>场地<span class="hint">选填</span><select name="venue_id"><option value="">不关联场地</option>${dailyOptions.venues.map(v=>`<option value="${v.id}">${esc(v.name)}</option>`).join('')}</select></label><label>场次<span class="hint">选填</span><select name="session_id" disabled><option value="">不关联场次</option></select></label></div><label>说明<input name="caption" maxlength="500" placeholder="如：晚间训练、活动合影"></label><label>补充标签<input name="tags" maxlength="800" placeholder="如：练习、合影，多个用逗号分隔"></label><div><span class="hint">自动标签</span><div class="archive-tags automatic-tags" id="daily-auto-tags"></div></div></fieldset><div class="quick-actions"><button type="submit" id="daily-upload-submit">上传并收录</button><button type="button" class="quiet" id="daily-upload-clear" hidden>结束本次上传</button></div><p id="daily-upload-status" role="status" aria-live="polite"></p><p id="daily-upload-error" class="error" role="alert"></p></form></details>`;
  q('#daily-upload-fields').onchange=event=>{if(['day','venue_id'].includes(event.target.name))updateDailyOptions().catch(showDailyUploadError);else if(event.target.name==='session_id')paintAutomaticTags();};
  q('#daily-upload-form').onsubmit=saveDailyUploads;
  q('#daily-upload-clear').onclick=()=>{if(dailyBusy)return;dailyQueue=null;q('#daily-upload-fields').disabled=false;q('#daily-upload-submit').textContent='上传并收录';q('#daily-upload-clear').hidden=true;q('#daily-upload-form').elements.files.value='';};
  paintAutomaticTags();
}
function showDailyUploadError(error){q('#daily-upload-error').textContent=error.message;}
function paintAutomaticTags(){
  const form=q('#daily-upload-form');if(!form||!dailyOptions)return;
  const labels=[...dailyOptions.auto_tags],venue=dailyOptions.venues.find(v=>String(v.id)===form.elements.venue_id.value),session=dailyOptions.sessions.find(s=>String(s.id)===form.elements.session_id.value);
  if(venue)labels.push('场地:'+venue.name);if(session)labels.push('场次:第'+session.number+'场','时段:'+session.start+'–'+session.end);
  q('#daily-auto-tags').innerHTML=labels.map(label=>`<span>${esc(label)}</span>`).join('');
}
async function updateDailyOptions(){
  if(dailyBusy)return;const form=q('#daily-upload-form'),version=++dailyOptionsVersion,identity=identityVersion,query=new URLSearchParams({day:form.elements.day.value});
  if(form.elements.venue_id.value)query.set('venue_id',form.elements.venue_id.value);
  const options=await api('daily-media/options?'+query);if(version!==dailyOptionsVersion||identity!==identityVersion||archiveMode!=='daily')return;
  dailyOptions=options;const selected=form.elements.session_id.value;
  form.elements.session_id.innerHTML='<option value="">不关联场次</option>'+options.sessions.map(s=>`<option value="${s.id}">第${s.number}场 · ${esc(s.start)}–${esc(s.end)}</option>`).join('');
  form.elements.session_id.disabled=!form.elements.venue_id.value;if(options.sessions.some(s=>String(s.id)===selected))form.elements.session_id.value=selected;
  paintAutomaticTags();q('#daily-upload-error').textContent='';
}
async function saveDailyUploads(event){
  event.preventDefault();if(dailyBusy)return;const form=event.target,version=dailyVersion,identity=identityVersion;
  const current=()=>version===dailyVersion&&identity===identityVersion&&archiveMode==='daily'&&q('#event-archive-dialog').open;
  q('#daily-upload-error').textContent='';
  try{
    if(!dailyQueue){
      const files=[...form.elements.files.files];if(!files.length||files.length>10)throw new Error('请选择1至10个照片或视频');
      for(const file of files){const video=/\.(mp4|webm)$/i.test(file.name);if(!/\.(png|jpe?g|webp|mp4|webm)$/i.test(file.name)||file.size>(video?100:10)*1024*1024)throw new Error('请选择10MiB以内照片或100MiB以内MP4/WebM视频');}
      const data=new FormData(form),fields=Object.fromEntries([...data].filter(([key])=>key!=='files'));
      dailyQueue={files,fields,ids:files.map(()=>actionId()),next:0};
    }
    dailyBusy=true;q('#daily-upload-fields').disabled=true;q('#daily-upload-submit').disabled=true;q('#daily-upload-clear').disabled=true;
    while(dailyQueue&&dailyQueue.next<dailyQueue.files.length&&current()){
      const index=dailyQueue.next,data=new FormData();for(const [key,value] of Object.entries(dailyQueue.fields))if(value)data.set(key,value);
      data.set('file',dailyQueue.files[index]);data.set('request_id',dailyQueue.ids[index]);
      q('#daily-upload-status').textContent='正在上传 '+(index+1)+' / '+dailyQueue.files.length;
      await api('daily-media',data);if(!current())return;dailyQueue.next++;
      q('#daily-upload-status').textContent='已上传 '+dailyQueue.next+' / '+dailyQueue.files.length;
    }
    if(!current())return;const total=dailyQueue.files.length;dailyQueue=null;form.reset();form.elements.session_id.innerHTML='<option value="">不关联场次</option>';form.elements.session_id.disabled=true;
    q('#daily-upload-submit').textContent='上传并收录';q('#daily-upload-clear').hidden=true;const options=await api('daily-media/options');if(!current())return;dailyOptions=options;form.elements.day.value=options.day;form.elements.day.max=options.today;paintAutomaticTags();q('#daily-upload-fields').disabled=false;await loadArchiveMedia();if(current()){q('.daily-upload').open=false;q('.daily-upload>summary').textContent='上传日常照片 / 视频 · 已上传'+total+'项';}
  }catch(error){
    if(current()){
      showDailyUploadError(error);
      if(dailyQueue&&dailyQueue.next===0&&[400,403,422].includes(error.status)){dailyQueue=null;q('#daily-upload-fields').disabled=false;}
      q('#daily-upload-status').textContent=dailyQueue?'已完成 '+dailyQueue.next+' / '+dailyQueue.files.length:'本次尚未上传';q('#daily-upload-submit').textContent=dailyQueue?'重试剩余':'上传并收录';q('#daily-upload-clear').hidden=!dailyQueue;
    }
  }finally{if(current()){dailyBusy=false;q('#daily-upload-submit').disabled=false;q('#daily-upload-clear').disabled=false;}}
}
function dailyCardTools(row){
  return `<details class="daily-organize"><summary>整理上传</summary><p class="hint">自动日期、组别与场次标签保留。</p><form data-daily-edit="${esc(row.id)}" data-version="${row.version}"><label>说明<input name="caption" value="${esc(row.caption)}" maxlength="500"></label><label>补充标签<input name="tags" value="${esc(row.custom_tags.join('，'))}" maxlength="800"></label><label>可见范围<select name="visibility">${dailyVisibility(row.visibility,row.groups.length>0)}</select></label><div class="quick-actions"><button type="submit">保存整理</button><button type="button" class="quiet" data-daily-remove="${esc(row.id)}">删除上传</button></div><p class="error" role="alert"></p></form></details>`;
}
function installDailyMedia(){
  q('#open-daily-album').onclick=openDailyAlbum;
  q('#archive-body').addEventListener('submit',event=>{
    const form=event.target;if(!form.dataset.dailyEdit)return;event.preventDefault();const version=dailyVersion,identity=identityVersion;
    busy(event.submitter,async()=>{try{const data=new FormData(form);await api('daily-media/'+form.dataset.dailyEdit,{caption:data.get('caption'),tags:data.get('tags'),visibility:data.get('visibility'),expected_version:Number(form.dataset.version)});if(version===dailyVersion&&identity===identityVersion&&q('#event-archive-dialog').open)await loadArchiveMedia();}catch(error){if(form.isConnected)form.querySelector('.error').textContent=error.message;}});
  });
  q('#archive-body').addEventListener('click',event=>{
    const button=event.target.closest('[data-daily-remove]');if(!button||!confirm('删除这份日常上传？其他会员的相册与收录也会隐藏。'))return;
    const version=dailyVersion,identity=identityVersion;
    busy(button,async()=>{try{await api('daily-media/'+button.dataset.dailyRemove+'/remove',{});if(version===dailyVersion&&identity===identityVersion&&q('#event-archive-dialog').open)await loadArchiveMedia();}catch(error){const form=button.closest('form');if(form?.isConnected)form.querySelector('.error').textContent=error.message;}});
  });
}
