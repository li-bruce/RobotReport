'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../app/static/member.js'),'utf8');
const profileLoad=source.match(/async function loadProfile\(\)\{[\s\S]*?(?=\nfunction paintProfile)/)[0];
const avatarUpload=source.split('\n').find(line=>line.startsWith("q('#avatar-file').onchange="));
const deferred=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};};
function fixture(){
  const pendingProfile=deferred(),pendingAvatar=deferred(),nodes={};
  const node=selector=>nodes[selector]??=( {inert:false,disabled:false,value:'',textContent:'',setAttribute(){},removeAttribute(){}} );
  const ctx={profile:{avatar_version:''},identityVersion:1,avatarVersion:0,q:node,paintIdentity(){},paintProfile(){},
    api:which=>which==='profile'?pendingProfile.promise:pendingAvatar.promise};
  vm.createContext(ctx);vm.runInContext(profileLoad+'\n'+avatarUpload,ctx);
  return {ctx,pendingProfile,pendingAvatar,node};
}
(async()=>{
  {
    const f=fixture(),loading=f.ctx.loadProfile();
    const uploading=f.node('#avatar-file').onchange({target:{files:[{size:1,arrayBuffer:async()=>new ArrayBuffer(1)}],disabled:false}});
    f.pendingAvatar.resolve({avatar_version:'new-avatar'});await uploading;
    assert.equal(f.ctx.profile.avatar_version,'new-avatar');
    f.pendingProfile.resolve({avatar_version:'',name:'stale-profile'});await loading;
    assert.equal(f.ctx.profile.avatar_version,'new-avatar','an older profile read must preserve a newly saved avatar');
    assert.equal(f.node('#profile-form').inert,false);
  }
  {
    const f=fixture(),uploading=f.node('#avatar-file').onchange({target:{files:[{size:1,arrayBuffer:async()=>new ArrayBuffer(1)}],disabled:false}});
    f.ctx.identityVersion++;f.ctx.profile={avatar_version:'next-member'};f.node('#avatar-status').textContent='next member status';
    f.pendingAvatar.resolve({avatar_version:'previous-member'});await uploading;
    assert.equal(f.ctx.profile.avatar_version,'next-member','a previous member upload response must not overwrite the next member');
    assert.equal(f.node('#avatar-status').textContent,'next member status');
  }
  console.log('Member state checks passed: delayed profile reads preserve avatar writes and old identity responses are ignored.');
})().catch(error=>{console.error(error);process.exitCode=1;});
