"""Timeline pagination keeps personal ownership and uses activity/capture dates."""
import io
from PIL import Image
from tests.test_member_hub import hub, login
from tests.test_event_archive import event
from app.db import connect


def test_collection_orders_by_capture_date_and_keeps_filters_and_ownership(hub,event):
    client=hub[4];headers=login(hub);item,photo,_=event
    assert client.post('/member/media/'+photo['id']+'/collection',json={'tags':['本人']},headers=headers).status_code==200
    data=io.BytesIO();Image.new('RGB',(64,64),'navy').save(data,'PNG')
    older=client.post('/member/daily-media',files={'file':('older.png',data.getvalue(),'image/png')},
        data={'day':'2026-11-01','request_id':'b'*32,'tags':'训练'},headers=headers)
    assert older.status_code==200,older.text
    newer=client.post('/member/daily-media',files={'file':('newer.png',data.getvalue(),'image/png')},
        data={'day':'2026-12-01','request_id':'c'*32},headers=headers)
    assert newer.status_code==200,newer.text
    first=client.get('/member/collection?timeline=true&limit=2').json()
    second=client.get('/member/collection?timeline=true&limit=2&offset=2').json()
    assert first['count']==second['count']==3
    assert [r['id'] for r in first['rows']]==[photo['id'],newer.json()['item']['id']]
    assert [r['id'] for r in second['rows']]==[older.json()['item']['id']]
    filtered=client.get('/member/collection?timeline=true&date_from=2026-12-03&date_to=2026-12-03&tag=本人').json()
    assert [r['id'] for r in filtered['rows']]==[photo['id']]
    assert client.get('/member/collection?timeline=true&date_from=2027-01-01&date_to=2026-01-01').status_code==400
    login(hub,2)
    assert client.get('/member/collection?timeline=true').json()['count']==0


def test_hundreds_of_activity_records_are_paged_and_private(hub):
    from app.service import Service
    ctx,clock=hub[3],hub[6]
    service=Service(ctx,clock)
    session=service.sessions('2026-12-02')[0]
    with connect(ctx.db_path,True) as db:
        for index in range(351):
            db.execute('''INSERT INTO registrations(session_id,chat_id,user_id,name,guest_index,status,queue_seq,created_at,updated_at)
                VALUES(?,?,?,?,?,'cancelled',?,'2026-12-02','2026-12-02')''',
                (session['id'],ctx.scope_id,'member1','小林',index,index))
    login(hub)
    for offset,expected in [(0,20),(20,20),(340,11),(360,0)]:
        response=hub[4].get(f'/member/activities?offset={offset}&limit=20&status=cancelled')
        assert response.status_code==200,response.text
        page=response.json();assert page['count']==351 and len(page['rows'])==expected
    login(hub,2);assert hub[4].get('/member/activities').json()['count']==0


def test_avatar_read_survives_a_concurrent_upload(hub,monkeypatch):
    from app.member_workspace import MemberWorkspace
    from dataclasses import replace
    owner=MemberWorkspace(replace(hub[3],actor='member1',is_admin=False,source='member'),hub[6])
    def photo(color):
        body=io.BytesIO();Image.new('RGB',(80,80),color).save(body,'PNG');return body.getvalue()
    owner.save_avatar(photo('red'));original=MemberWorkspace.avatar;changed=[]
    def raced(workspace):
        path=original(workspace)
        if not changed:changed.append(True);owner.save_avatar(photo('blue'))
        return path
    monkeypatch.setattr(MemberWorkspace,'avatar',raced)
    login(hub);response=hub[4].get('/member/avatar')
    assert response.status_code==200
    assert Image.open(io.BytesIO(response.content)).getpixel((0,0))==(0,0,255)
