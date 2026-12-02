/* Shared presentation adapters. Original form fields and handlers remain authoritative. */
'use strict';
(() => {
  const pickers = new Map();
  let opened = null, nextId = 0, queued = false;
  const exitIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 4H4v16h6m4-12 4 4-4 4m-5-4h12"/></svg>';
  const chevron = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 8 5 5 5-5"/></svg>';
  const closeIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>';
  function storage(key, value) {
    try { if(value === undefined)return localStorage.getItem(key);localStorage.setItem(key,value); } catch (_) { /* Preference storage is optional. */ }
  }
  function closePicker(focus = false) {
    if(!opened)return;
    const entry=opened;opened=null;
    if(entry.list.hidePopover && entry.list.matches(':popover-open'))entry.list.hidePopover();
    entry.list.hidden=true;entry.button.setAttribute('aria-expanded','false');
    entry.button.removeAttribute('aria-activedescendant');
    if(focus && entry.button.isConnected)entry.button.focus();
  }
  function sync(entry) {
    const {select,button,text}=entry;
    const label=select.selectedOptions[0]?.textContent || '请选择';
    if(text.textContent!==label)text.textContent=label;
    if(button.disabled!==select.disabled)button.disabled=select.disabled;
    button.setAttribute('aria-required',String(select.required));
    const labels=[...(select.labels||[])].map(label=>{
      if(!label.id)label.id='gs-field-label-'+(++nextId);
      return label.id;
    });
    if(labels.length)button.setAttribute('aria-labelledby',labels.concat(text.id).join(' '));
    else button.setAttribute('aria-label',select.getAttribute('aria-label')||select.name||'选择');
  }
  function place(entry) {
    const rect=entry.button.getBoundingClientRect(),height=Math.min(300,entry.list.scrollHeight,innerHeight-32);
    const below=innerHeight-rect.bottom-12,above=rect.top-12;
    const top=below>=Math.min(height,160)||below>=above?rect.bottom+6:Math.max(8,rect.top-height-6);
    entry.list.style.left=Math.max(8,Math.min(rect.left,innerWidth-Math.min(Math.max(rect.width,180),innerWidth-16)-8))+'px';
    entry.list.style.top=top+'px';
    entry.list.style.width=Math.min(Math.max(rect.width,180),innerWidth-16)+'px';
    entry.list.style.maxHeight=Math.max(80,Math.min(300,top>rect.top?innerHeight-top-8:rect.top-14))+'px';
  }
  function highlight(entry,index) {
    const options=[...entry.list.querySelectorAll('[role=option]')];
    if(!options.length)return;
    index=Math.min(options.length-1,Math.max(0,index));
    entry.active=index;
    options.forEach((item,i)=>item.classList.toggle('is-highlighted',i===index));
    entry.button.setAttribute('aria-activedescendant',options[index].id);
    options[index].scrollIntoView({block:'nearest'});
  }
  function choose(entry,index) {
    const item=entry.list.querySelectorAll('[role=option]')[index];
    if(!item||item.getAttribute('aria-disabled')==='true')return;
    const select=entry.select,old=select.selectedIndex;
    select.selectedIndex=Number(item.dataset.index);sync(entry);closePicker(true);
    if(old!==select.selectedIndex){select.dispatchEvent(new Event('input',{bubbles:true}));select.dispatchEvent(new Event('change',{bubbles:true}));}
  }
  function openPicker(entry) {
    if(entry.button.disabled)return;
    closePicker();sync(entry);entry.list.replaceChildren();
    let lastGroup=null;
    [...entry.select.options].forEach((option,index)=>{
      if(option.hidden)return;
      const group=option.parentElement.tagName==='OPTGROUP'?option.parentElement:null;
      if(group&&group!==lastGroup){const heading=document.createElement('div');heading.className='gs-option-group';heading.textContent=group.label;entry.list.append(heading);}
      lastGroup=group;
      const item=document.createElement('div');item.id=entry.list.id+'-'+index;item.setAttribute('role','option');
      item.setAttribute('aria-selected',String(option.selected));item.setAttribute('aria-disabled',String(option.disabled||Boolean(group?.disabled)));
      item.dataset.index=String(index);item.textContent=option.textContent;
      item.onpointerdown=event=>event.preventDefault();
      item.onclick=()=>choose(entry,[...entry.list.querySelectorAll('[role=option]')].indexOf(item));
      entry.list.append(item);
    });
    opened=entry;entry.list.hidden=false;entry.button.setAttribute('aria-expanded','true');
    place(entry);if(entry.list.showPopover)entry.list.showPopover();
    const options=[...entry.list.querySelectorAll('[role=option]')];
    highlight(entry,Math.max(0,options.findIndex(item=>item.getAttribute('aria-selected')==='true')));
    place(entry);
  }
  function enhanceSelect(select) {
    if(pickers.has(select)||select.multiple||select.size>1||select.dataset.nativePicker==='true')return;
    const wrapper=document.createElement('span');wrapper.className='gs-select';
    const button=document.createElement('button');button.type='button';button.className='gs-select-trigger';
    button.setAttribute('role','combobox');button.setAttribute('aria-haspopup','listbox');button.setAttribute('aria-expanded','false');
    const text=document.createElement('span');text.id='gs-selected-'+(++nextId);button.append(text);button.insertAdjacentHTML('beforeend',chevron);
    const list=document.createElement('div');list.id='gs-options-'+nextId;list.className='gs-select-menu';list.setAttribute('role','listbox');list.hidden=true;
    if('popover' in list)list.setAttribute('popover','manual');
    button.setAttribute('aria-controls',list.id);
    select.before(wrapper);wrapper.append(select,button,list);select.classList.add('gs-native-select');select.tabIndex=-1;select.setAttribute('aria-hidden','true');
    const entry={select,wrapper,button,list,text,active:0,typed:'',typedAt:0};pickers.set(select,entry);sync(entry);
    select.addEventListener('change',()=>sync(entry));select.addEventListener('input',()=>sync(entry));
    select.addEventListener('focus',()=>button.focus());
    select.addEventListener('invalid',()=>{button.setAttribute('aria-invalid','true');setTimeout(()=>button.focus(),0);});
    select.addEventListener('change',()=>button.removeAttribute('aria-invalid'));
    button.onclick=event=>{event.preventDefault();opened===entry?closePicker():openPicker(entry);};
    button.onkeydown=event=>{
      if(event.key==='Escape'){if(opened===entry){event.preventDefault();event.stopPropagation();closePicker(true);}return;}
      if(event.key==='Tab'){closePicker();return;}
      if(['ArrowDown','ArrowUp','Home','End','Enter',' '].includes(event.key)){
        event.preventDefault();
        if(opened!==entry){openPicker(entry);return;}
        if(event.key==='Enter'||event.key===' '){choose(entry,entry.active);return;}
        const total=entry.list.querySelectorAll('[role=option]').length;
        highlight(entry,event.key==='Home'?0:event.key==='End'?total-1:entry.active+(event.key==='ArrowDown'?1:-1));return;
      }
      if(event.key.length===1&&!event.ctrlKey&&!event.metaKey){
        if(opened!==entry)openPicker(entry);
        entry.typed=Date.now()-entry.typedAt>700?event.key:entry.typed+event.key;entry.typedAt=Date.now();
        const at=[...entry.list.querySelectorAll('[role=option]')].findIndex(item=>item.textContent.toLocaleLowerCase().startsWith(entry.typed.toLocaleLowerCase()));
        if(at>=0)highlight(entry,at);
      }
    };
  }
  function mountShell() {
    const shell=document.querySelector('.shell'),toggle=document.querySelector('.gs-sidebar-collapse');
    if(!shell||!toggle)return;
    if(!toggle.dataset.bound){
      toggle.dataset.bound='true';shell.classList.toggle('gs-sidebar-collapsed',storage('gatherspace.sidebar')==='collapsed');
      toggle.onclick=()=>{const compact=shell.classList.toggle('gs-sidebar-collapsed');storage('gatherspace.sidebar',compact?'collapsed':'expanded');mountShell();};
    }
    const compact=shell.classList.contains('gs-sidebar-collapsed');
    toggle.setAttribute('aria-expanded',String(!compact));toggle.setAttribute('aria-label',compact?'展开侧栏':'收起侧栏');toggle.title=compact?'展开侧栏':'收起侧栏';
    shell.querySelectorAll('.nav a').forEach(link=>{link.title=link.textContent.trim();});
  }
  function mountSession() {
    const surface=document.documentElement.dataset.surface;
    if(surface==='member'){
      const header=document.querySelector('main>.page-heading');if(!header)return;header.classList.add('gs-member-topbar');
      let actions=header.querySelector('.gs-header-tools');
      if(!actions){actions=document.createElement('div');actions.className='gs-header-tools';header.append(actions);}
      for(const id of ['logout','setup-logout']){
        const button=document.getElementById(id);if(!button)continue;
        if(button.parentNode!==actions)actions.append(button);
        const panel=document.getElementById(id==='logout'?'member-panel':'password-setup-panel');
        const hidden=!panel||panel.hidden;if(button.hidden!==hidden)button.hidden=hidden;
      }
    }
    document.querySelectorAll('.gs-session-exit,#logout,#setup-logout').forEach(button=>{
      button.classList.add('gs-session-exit');button.classList.remove('quiet');
      if(!button.dataset.gsExit){button.dataset.gsExit='true';button.innerHTML=exitIcon+'<span>退出</span>';button.setAttribute('aria-label','退出登录');button.title='退出登录';}
    });
  }
  function mountChrome() {
    // Keep native details behavior and existing close handlers; share only their presentation.
    document.querySelectorAll('details:not(.group-menu)>summary').forEach(summary=>{
      summary.parentElement.classList.add('gs-disclosure');summary.classList.add('gs-disclosure-trigger');
    });
    document.querySelectorAll('.modal-close,dialog button[aria-label^="关闭"],dialog .dialog-heading>.close').forEach(button=>{
      if(button.classList.contains('drawer-close'))return;
      button.classList.add('gs-icon-close');
      if(!button.dataset.gsClose){button.dataset.gsClose='true';button.innerHTML=closeIcon;}
      if(!button.getAttribute('aria-label'))button.setAttribute('aria-label','关闭窗口');
      button.title=button.getAttribute('aria-label');
    });
  }
  function mount() {
    mountShell();mountSession();mountChrome();
    for(const [select,entry] of pickers){if(!select.isConnected){if(opened===entry)closePicker();pickers.delete(select);}else sync(entry);}
    document.querySelectorAll('select').forEach(enhanceSelect);
    document.querySelectorAll('button').forEach(button=>{if(/^刷新/.test(button.textContent.trim())&&!button.hidden)button.hidden=true;});
  }
  function schedule(){if(queued)return;queued=true;requestAnimationFrame(()=>{queued=false;mount();});}
  function ready(){
    mount();new MutationObserver(schedule).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['disabled','hidden','selected']});
    document.addEventListener('pointerdown',event=>{if(opened&&!opened.wrapper.contains(event.target))closePicker();},true);
    document.addEventListener('keydown',event=>{if(event.key==='Escape'&&opened){event.preventDefault();event.stopImmediatePropagation();closePicker(true);}},true);
    document.addEventListener('click',schedule);document.addEventListener('reset',schedule);
    window.addEventListener('resize',()=>{if(opened)place(opened);});
    document.addEventListener('scroll',event=>{if(opened&&!opened.list.contains(event.target))place(opened);},true);
  }
  window.GatherUI=Object.freeze({mount,closePicker});
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
})();
