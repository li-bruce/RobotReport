"""Per-robot password policy is enforced by the API, including existing sessions."""
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.db import TZ, connect
from app.enrollment_portal import EnrollmentPortal
from app.main import create_app
from app.members import Members
from app.password_auth import PasswordAuth
from app.security import Platform
from app.service import Service

TOKEN='synthetic-simple-login-admin-token-32-characters'
PASSWORD='synthetic-member-password-123'
PHONE='13900000001'


@pytest.fixture
def portal(tmp_path,monkeypatch):
    monkeypatch.setattr(PasswordAuth,'ITERATIONS',1000)
    clock=lambda:datetime(2026,11,27,16,tzinfo=TZ)
    app=create_app(tmp_path,TOKEN,start_scheduler=False,live=False,clock=clock,env_file='-')
    p=app.state.platform;a=p.authenticate(TOKEN)
    bots=[p.create(a,{'name':name,'chat_id':'synthetic-simple-group'}) for name in ('一组助理','二组助理')]
    ctx=p.workspace_context(actor='admin',is_admin=True);people=Members(ctx,clock)
    Service(ctx,clock).update_config({'public_base_url':'http://localhost'})
    for user,name,phone in [('one','小林',PHONE),('two','小周','13900000002')]:
        people.touch(name,user,source='admin');people.review(user,'approved')
        with connect(ctx.db_path,True) as db:db.execute('UPDATE member_records SET phone=? WHERE user_id=?',(phone,user))
    with TestClient(app) as client:
        yield p,a,bots,ctx,client,EnrollmentPortal(p,clock),clock


def signin(env,name='小林',phone=PHONE,index=0):
    return env[4].post('/member/simple-login',json={'name':name,'phone':phone,'bot_id':env[2][index]['id']})


def initial(env,csrf,password=PASSWORD,**extra):
    return env[4].post('/member/initial-password',json={'password':password,**extra},headers={'X-CSRF-Token':csrf})


def test_default_policy_requires_initial_password_on_the_server(portal):
    p,a,bots,ctx,client,_,clock=portal
    assert not client.get('/member/login-options',params={'bot_id':bots[0]['id']}).json()['simple_login_enabled']
    response=signin(portal);assert response.status_code==200
    csrf=response.json()['csrf_token'];info=client.get('/member/session').json()
    assert info['password_required'] and not info['has_password'] and not info['needs_login_name']
    assert client.get('/member/sessions',params={'day':'2026-11-27'}).status_code==403
    assert client.post('/member/enrollments',json={},headers={'X-CSRF-Token':csrf}).status_code==403
    assert client.post('/member/initial-password',json={'password':PASSWORD}).status_code==403
    assert client.post('/member/initial-password',json={'password':PASSWORD},headers={'X-CSRF-Token':csrf,'Origin':'https://elsewhere.invalid'}).status_code==403
    assert initial(portal,csrf,'short').status_code==400
    assert initial(portal,csrf).status_code==200
    info=client.get('/member/session').json();assert info['has_password'] and not info['password_required']
    choices=client.get('/member/sessions',params={'day':'2026-11-27'}).json()['sessions'];assert choices
    row=choices[0]
    assert client.post('/member/enrollments',json={'action':'enroll','day':'2026-11-27','venue_id':row['venue_id'],'session_id':row['id'],'request_id':'a'*32},headers={'X-CSRF-Token':csrf}).status_code==200
    assert signin(portal).status_code==403
    response=client.post('/member/login',json={'login':'+86 '+PHONE,'password':PASSWORD,'bot_id':bots[0]['id']})
    assert response.status_code==200,response.text


def test_enabled_simple_login_is_optional_password_and_cannot_reset_existing_password(portal):
    p,a,bots,ctx,client,_,_=portal
    p.update(a,bots[0]['id'],{'simple_login_enabled':True})
    response=signin(portal);assert response.status_code==200
    csrf=response.json()['csrf_token'];info=client.get('/member/session').json()
    assert not info['password_required'] and not info['has_password']
    assert client.get('/member/sessions',params={'day':'2026-11-27'}).status_code==200
    assert initial(portal,csrf).status_code==200
    response=signin(portal);assert response.status_code==200
    assert initial(portal,response.json()['csrf_token'],'attempt-to-overwrite-password').status_code==403
    assert client.post('/member/account',json={'login':'hijacked','password':'attempt-to-overwrite-password'},headers={'X-CSRF-Token':response.json()['csrf_token']}).status_code==403
    assert client.post('/member/login',json={'login':PHONE,'password':PASSWORD}).status_code==200


@pytest.mark.parametrize('existing_password',[False,True])
def test_disabling_simple_login_applies_to_open_sessions(portal,existing_password):
    p,a,bots,_,client,_,_=portal;p.update(a,bots[0]['id'],{'simple_login_enabled':True})
    response=signin(portal)
    if existing_password:
        assert initial(portal,response.json()['csrf_token']).status_code==200
        response=signin(portal)
    p.update(a,bots[0]['id'],{'simple_login_enabled':False})
    assert client.get('/member/sessions',params={'day':'2026-11-27'}).status_code==403
    if existing_password:
        assert client.get('/member/session').status_code==403
    else:
        assert client.get('/member/session').json()['password_required']
        assert initial(portal,response.json()['csrf_token']).status_code==200


def test_wrong_name_pending_members_and_duplicate_phones_do_not_create_sessions(portal):
    p,a,bots,ctx,client,_,clock=portal
    assert signin(portal,name='另一个人').status_code==403
    Members(ctx,clock).review('one','suspended')
    assert signin(portal).status_code==403
    Members(ctx,clock).review('one','approved')
    with connect(ctx.db_path,True) as db:db.execute('UPDATE member_records SET phone=? WHERE user_id=?',(PHONE,'two'))
    assert signin(portal).status_code==403
    with connect(p.path) as db:assert db.execute('SELECT COUNT(*) FROM member_web_tokens').fetchone()[0]==0


def test_normalized_phone_and_name_match_without_loosening_bot_conditions(portal):
    p,a,bots,ctx,client,_,_=portal
    p.update(a,bots[0]['id'],{'simple_login_enabled':True})
    with connect(ctx.db_path,True) as db:db.execute("UPDATE member_records SET phone='+86 139-0000-0001' WHERE user_id='one'")
    assert signin(portal,name=' 小 林 ',phone='＋８６ １３９－００００－０００１').status_code==200
    csrf=client.get('/member/session').json()['csrf_token']
    assert initial(portal,csrf).status_code==200
    assert client.post('/member/login',json={'login':'+86 139 0000 0001','password':PASSWORD,'bot_id':bots[0]['id']}).status_code==200
    p.update(a,bots[1]['id'],{'capabilities':['registration'],'simple_login_enabled':True})
    assert signin(portal,index=1).status_code==200  # Legacy entry does not choose business scope.
    assert client.post('/member/simple-login',json={'name':'小林','phone':PHONE,'bot_id':bots[0]['id'],'user_id':'two'}).status_code==400


def test_simplified_login_rate_limit_and_expiry(portal):
    p,a,bots,ctx,client,service,clock=portal
    for _ in range(6):assert signin(portal,name='不匹配').status_code==403
    response=signin(portal);assert response.status_code==403 and '稍后' in response.text


def test_trusted_personal_links_also_enforce_setup_but_allow_first_password_without_copying_codes(portal):
    p,a,bots,_,client,service,_=portal
    member=p.context_for_channel(bots[0]['channels'][0]['id'],'one',False,'callback')
    token=service.link(member).split('#')[1]
    response=client.post('/member/exchange',json={'token':token});assert response.status_code==200
    assert client.get('/member/session').json()['password_required']
    assert initial(portal,response.json()['csrf_token']).status_code==200


def test_missing_phone_on_a_trusted_link_uses_an_optional_login_name(portal):
    p,a,bots,ctx,client,service,_=portal
    with connect(ctx.db_path,True) as db:db.execute("UPDATE member_records SET phone='' WHERE user_id='one'")
    member=p.context_for_channel(bots[0]['channels'][0]['id'],'one',False,'callback')
    response=client.post('/member/exchange',json={'token':service.link(member).split('#')[1]})
    assert client.get('/member/session').json()['needs_login_name']
    csrf=response.json()['csrf_token'];assert initial(portal,csrf).status_code==400
    assert initial(portal,csrf,login='member.one').status_code==200


def test_simple_login_configuration_is_per_bot_strict_and_preserved_on_reload(portal):
    p,a,bots,ctx,client,_,_=portal
    assert not p.bot(bots[0]['id'])['simple_login_enabled']
    with pytest.raises(ValueError):p.update(a,bots[0]['id'],{'simple_login_enabled':'true'})
    with pytest.raises(ValueError):p.create(a,{'name':'错误配置','simple_login_enabled':1})
    p.update(a,bots[0]['id'],{'simple_login_enabled':True})
    assert not p.bot(bots[1]['id'])['simple_login_enabled']
    reloaded=Platform(p.root,TOKEN)
    assert reloaded.visible_bot(reloaded.bot(bots[0]['id']),a)['simple_login_enabled']


def test_legacy_registry_gets_default_closed_without_replacing_existing_rows(portal):
    p,a,bots,_,_,_,_=portal
    with connect(p.path,True) as db:db.execute('ALTER TABLE bots DROP COLUMN simple_login_enabled')
    reloaded=Platform(p.root,TOKEN)
    assert reloaded.bot(bots[0]['id'])['name']=='一组助理'
    assert not reloaded.bot(bots[0]['id'])['simple_login_enabled']


def test_parallel_initial_setup_cannot_overwrite_an_existing_password(portal):
    p,a,bots,_,client,service,_=portal
    first=service.simple_login('小林',PHONE,'first',bot_id=bots[0]['id'])
    second=service.simple_login('小林',PHONE,'second',bot_id=bots[0]['id'])
    service.initial_password(first['token'],first['csrf_token'],PASSWORD)
    with pytest.raises(PermissionError):
        service.initial_password(second['token'],second['csrf_token'],'another-strong-password')
    assert client.post('/member/login',json={'login':PHONE,'password':PASSWORD}).status_code==200


def test_weak_sessions_cannot_switch_to_a_password_required_bot_or_survive_suspension(portal):
    p,a,bots,ctx,client,_,clock=portal
    p.update(a,bots[0]['id'],{'simple_login_enabled':True})
    response=signin(portal);csrf=response.json()['csrf_token']
    assert client.post('/member/bot',json={'bot_id':bots[1]['id']},headers={'X-CSRF-Token':csrf}).status_code==200
    assert client.get('/member/session').json()['bots']==[]
    Members(ctx,clock).review('one','suspended')
    assert client.get('/member/session').status_code==403
    assert client.get('/member/sessions',params={'day':'2026-11-27'}).status_code==403
