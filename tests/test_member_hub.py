"""Member identity, business routing and self-service boundaries over HTTP."""
import asyncio
import io
from datetime import datetime
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from app.commands import Commands
from app.db import TZ,connect
from app.main import create_app
from app.members import Members
from app.password_auth import PasswordAuth
from app.service import Service

TOKEN='synthetic-member-hub-admin-token-32-characters'
PASSWORD='synthetic-member-hub-password-123'


@pytest.fixture
def hub(tmp_path,monkeypatch):
    monkeypatch.setattr(PasswordAuth,'ITERATIONS',1000)
    clock=lambda:datetime(2026,12,2,18,tzinfo=TZ)
    app=create_app(tmp_path,TOKEN,start_scheduler=False,live=False,clock=clock,env_file='-')
    p=app.state.platform;admin=p.authenticate(TOKEN);ws=p.workspace_context();service=Service(ws,clock)
    service.update_config({'public_base_url':'https://example.test'})
    people=Members(ws,clock);groups=[people.save_group(name) for name in ('一组','二组')]
    for index,name in enumerate(('小林','小周','小陈','小李'),1):
        user='member'+str(index);people.touch(name,user,source='admin');people.review(user,'approved')
        people.set_groups(user,[groups[(index-1)%2]['id']])
        with connect(ws.db_path,True) as db:db.execute('UPDATE member_records SET phone=?,gender=? WHERE user_id=?',('1390000000'+str(index),'male' if index%2 else 'female',user))
    slots=service.slots();bots=[]
    for i in range(2):
        bots.append(p.create(admin,{'name':('一组助理','二组助理')[i],'chat_id':'synthetic-hub-group',
            'slot_keys':[slots[i]['slot_key']],'venue_ids':[1],
            'allow_external_substitute':True,'external_slot_keys':[slots[1-i]['slot_key']],
            'external_auto_promote':False,'simple_login_enabled':True,
            'user_policy':{'enabled':True,'match':'all','rules':[{'field':'group_ids','op':'any','value':[groups[i]['id']]}]},
            'webhook_url':'https://xz.wps.cn/api/v1/webhook/send?key=synthetic-hub-'+str(i)}))
    bots.append(p.create(admin,{'name':'管理机器人','chat_id':'synthetic-hub-group'}))
    with TestClient(app) as client:yield app,p,admin,ws,client,bots,clock,groups


def login(hub,index=1,**extra):
    response=hub[4].post('/member/simple-login',json={'name':('小林','小周','小陈','小李')[index-1],'phone':'1390000000'+str(index),**extra})
    assert response.status_code==200,response.text
    return {'X-CSRF-Token':response.json()['csrf_token']}


def booking(hub,headers,number=1,**extra):
    rows=hub[4].get('/member/sessions',params={'day':'2026-12-02'}).json()['sessions']
    row=next(row for row in rows if row['number']==number)
    payload={'action':'enroll','day':'2026-12-02','venue_id':row['venue_id'],'session_id':row['id'],'request_id':'b'*32,**extra}
    return hub[4].post('/member/enrollments',json=payload,headers=headers),row,payload


def test_login_entry_is_not_a_booking_scope_and_general_bot_cannot_bypass_substitutes(hub):
    _,p,a,ws,client,bots,clock,_=hub
    headers=login(hub,bot_id=bots[1]['id'])
    info=client.get('/member/session').json();assert info['name']=='小林' and info['bots']==[]
    rows=client.get('/member/sessions',params={'day':'2026-12-02'}).json()['sessions']
    assert rows[0]['external_substitute'] is False and rows[1]['external_substitute'] is True
    response,row,payload=booking(hub,headers,2,guest_count=1)
    assert response.status_code==200,response.text
    with connect(ws.db_path) as db:
        records=db.execute('SELECT source_bot_id,substitute_only FROM registrations').fetchall()
        assert len(records)==2 and all(r['source_bot_id']==bots[0]['id'] and r['substitute_only'] for r in records)
    response=client.post('/member/enrollments',json=dict(reversed(list(payload.items()))),headers=headers)
    assert response.status_code==200,response.text
    with connect(ws.db_path) as db:assert db.execute('SELECT COUNT(*) FROM registrations').fetchone()[0]==2


def test_primary_route_and_per_member_simplified_policy(hub):
    _,p,admin,ws,client,bots,clock,groups=hub
    headers=login(hub,2,bot_id=bots[0]['id'])
    response,_,_=booking(hub,headers,2);assert response.status_code==200
    with connect(ws.db_path) as db:assert db.execute('SELECT source_bot_id FROM registrations').fetchone()[0]==bots[1]['id']
    p.update(admin,bots[1]['id'],{'simple_login_enabled':False})
    assert client.get('/member/session').json()['password_required']
    assert client.get('/member/overview').status_code==403
    # Another group's enabled bot never exempts this user from initial setup.
    response=client.post('/member/simple-login',json={'name':'小周','phone':'13900000002','bot_id':bots[0]['id']})
    assert response.status_code==200 and client.get('/member/session').json()['password_required']


def test_member_home_and_personal_link_survive_origin_bot_removal(hub):
    app,p,admin,ws,client,bots,clock,_=hub
    ctx=p.context_for_channel(bots[0]['channels'][0]['id'],'member1',False,'callback')
    from app.enrollment_portal import EnrollmentPortal
    portal=EnrollmentPortal(p,clock);link=portal.link(ctx,page='me')
    assert '/me#' in link and 'member1' not in link
    response=client.post('/member/exchange',json={'token':link.split('#')[1]});assert response.status_code==200
    p.update(admin,bots[0]['id'],{'active':False})
    assert client.get('/member/session').status_code==200
    assert client.get('/me').status_code==200
    # Remaining policy may require setup, but the source is never the identity.
    assert client.get('/member/session').json()['name']=='小林'


def test_member_own_history_stats_and_profile_approval(hub):
    _,p,admin,ws,client,bots,clock,groups=hub
    headers=login(hub);assert booking(hub,headers)[0].status_code==200
    info=client.get('/member/overview');assert info.status_code==200,info.text
    assert info.json()['profile']['name']=='小林' and info.json()['summary']['registrations']==1
    response=client.post('/member/profile',json={'name':'林同学','level':5,'group_ids':[groups[1]['id']],'show_level':True},headers=headers)
    assert response.status_code==200,response.text
    profile=response.json()['profile'];assert profile['name']=='小林' and profile['draft']['name']=='林同学'
    assert profile['show_level'] is True and profile['requests'][0]['status']=='pending'
    assert client.post('/member/profile',json={'roles':['club_admin']},headers=headers).status_code==400
    assert client.post('/member/profile',json={'phone':'13900000009'},headers={}).status_code==403
    assert client.get('/member/activities',params={'user_id':'member2'}).json()['count']==1
    assert client.post('/member/profile/cancel',json={},headers=headers).status_code==200
    assert client.get('/member/profile').json()['requests'][0]['status']=='cancelled'


def test_initial_and_changed_passwords_revoke_other_sessions(hub):
    _,p,admin,ws,client,bots,clock,_=hub
    headers=login(hub)
    assert client.post('/member/initial-password',json={'password':PASSWORD},headers=headers).status_code==200
    headers=login(hub)
    assert client.post('/member/password',json={'current_password':'wrong','password':PASSWORD+'new'},headers=headers).status_code==403
    assert client.post('/member/password',json={'current_password':PASSWORD,'password':PASSWORD+'new'},headers=headers).status_code==200
    assert client.post('/member/login',json={'login':'13900000001','password':PASSWORD}).status_code==403
    assert client.post('/member/login',json={'login':'13900000001','password':PASSWORD+'new','bot_id':'f'*32}).status_code==200


def test_avatar_is_private_verified_and_large_image_upload_is_supported(hub):
    _,p,admin,ws,client,bots,clock,_=hub;headers=login(hub)
    picture=Image.effect_noise((400,400),60).convert('RGB');data=io.BytesIO();picture.save(data,format='PNG');assert len(data.getvalue())>65536
    response=client.post('/member/avatar',content=data.getvalue(),headers={**headers,'Content-Type':'image/png'})
    assert response.status_code==200,response.text
    image=client.get('/member/avatar');assert image.status_code==200
    assert Image.open(io.BytesIO(image.content)).size==(512,512)
    assert client.post('/member/avatar',content=b'<svg onload="x()"/>',headers=headers).status_code==400
    login(hub,2);assert client.get('/member/avatar').status_code==400
    assert client.post('/member/avatar',content=b'x'*(4*1024*1024+1),headers=headers).status_code==413


def test_onsite_booking_is_current_only_and_link_uses_same_destination_as_qr(hub):
    _,p,admin,ws,client,bots,clock,_=hub;headers=login(hub)
    response,row,_=booking(hub,headers,1,onsite=True);assert row['status']=='ongoing' and response.status_code==200
    response,_,_=booking(hub,headers,2,onsite=True,request_id='c'*32);assert response.status_code==400
    response=client.get('/public/enrollment-qr.png');assert response.status_code==200 and response.headers['content-type']=='image/png'
    assert response.content==client.get('/public/enrollment-qr.png').content
    from app.enrollment_portal import public_enrollment_url
    assert public_enrollment_url(p.workspace_context())=='https://example.test/enroll'


def test_group_home_and_onsite_commands_use_normal_member_identity(hub):
    _,p,admin,ws,client,bots,clock,_=hub
    ctx=p.context_for_channel(bots[0]['channels'][0]['id'],'member1',False,'callback')
    home=asyncio.run(Commands(ctx,clock).run('我的主页'));assert '/me#' in home and '小林' in home
    onsite=asyncio.run(Commands(ctx,clock).run('现场报名'));assert '报名成功' in onsite
    with connect(ws.db_path) as db:
        row=db.execute('SELECT s.start FROM registrations r JOIN sessions s ON s.id=r.session_id').fetchone()
        assert row['start']=='17:30'


def test_parallel_web_retry_adds_guests_and_announcement_once(hub):
    from concurrent.futures import ThreadPoolExecutor
    from app.messages import Outbox
    _,p,admin,ws,client,bots,clock,_=hub;headers=login(hub)
    rows=client.get('/member/sessions',params={'day':'2026-12-02'}).json()['sessions'];row=rows[0]
    payload={'action':'enroll','day':'2026-12-02','venue_id':1,'session_id':row['id'],'guest_count':2,'notify_group':True,'request_id':'d'*32}
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses=list(pool.map(lambda _:client.post('/member/enrollments',json=payload,headers=headers),range(4)))
    assert all(response.status_code==200 for response in responses),[r.text for r in responses]
    with connect(ws.db_path) as db:assert db.execute('SELECT COUNT(*) FROM registrations').fetchone()[0]==3
    ctx=p.context_for_channel(bots[0]['channels'][0]['id'],'member1',False,'callback')
    assert len(Outbox(ctx).list())==1


def test_manual_and_home_links_do_not_use_the_issuing_robot_group_for_identity(hub):
    _,p,admin,ws,client,bots,clock,_=hub
    wrong=p.context_for_channel(bots[1]['channels'][0]['id'],'member1',False,'callback')
    for command,page in [('我的主页','/me#'),('手动报名','/enroll#')]:
        text=asyncio.run(Commands(wrong,clock).run(command));assert page in text and '小林' in text
