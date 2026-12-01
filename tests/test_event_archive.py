"""Event records, full media and independently owned personal collections."""
import io
from datetime import timedelta
import pytest
from PIL import Image
from tests.test_member_hub import hub,login,TOKEN
from app.db import connect,stamp
from app.tournaments import Tournaments
from app.service import Service
from app.media import Media,validate_event_file
from app.event_archive import EventArchive
from app.password_auth import PasswordAuth
from app.enrollment_portal import MemberPasswordAuth


def mp4():
    def box(kind,payload):return (8+len(payload)).to_bytes(4,'big')+kind+payload
    return box(b'ftyp',b'isom\0\0\0\0isommp42')+box(b'moov',b'fixture')+box(b'mdat',b'fixture-video')


@pytest.fixture
def event(hub,monkeypatch):
    _,p,admin,ws,client,bots,clock,_=hub
    monkeypatch.setattr('app.competitions._now',clock)
    manager=Tournaments(ws,clock)
    item=manager.create({'title':'冬季会员杯','kind':'large','format':'round_robin','keyword':'冬季杯',
        'date':'2026-12-03','venue_id':1,'registration_open':stamp(clock()-timedelta(days=1)),
        'registration_close':stamp(clock()+timedelta(days=1)),'options':{'discipline':'singles'}})
    manager.transition(item['id'],'open_registration')
    for user in ('member1','member2'):manager.enroll(item['id'],user,'ignored')
    manager.transition(item['id'],'close_registration');item=manager.transition(item['id'],'start')
    image=io.BytesIO();Image.new('RGB',(1200,800),'green').save(image,'PNG')
    row=Media(ws,clock).save('决赛.png',image.getvalue(),item['id'],'决赛全景')
    archive=EventArchive(ws,clock);archive.metadata(row['id'],{'tags':['决赛','合影'],'captured_at':'2026-12-03T18:00:00'})
    return item,row,image.getvalue()


def test_eight_character_member_password_does_not_change_admin_policy(hub):
    client=hub[4];headers=login(hub)
    assert MemberPasswordAuth._verify('abcd1234',dict(zip(('salt','password_hash','iterations'),MemberPasswordAuth._hash('abcd1234'))))
    with pytest.raises(ValueError):PasswordAuth._hash('abcd1234')
    for short in ('1234567','        '):
        assert client.post('/member/initial-password',json={'password':short},headers=headers).status_code==400
    assert client.post('/member/initial-password',json={'password':'abcd1234'},headers=headers).status_code==200
    assert client.post('/member/password',json={'current_password':'abcd1234','password':'efgh5678'},headers=headers).status_code==200
    client.post('/member/logout',json={},headers=headers)
    assert client.post('/member/login',json={'login':'13900000001','password':'efgh5678'}).status_code==200


def test_large_archive_keeps_full_schedule_groups_results_separate_from_daily(hub,event):
    item,row,_=event;client=hub[4];login(hub)
    manager=Tournaments(hub[3],hub[6]);match=item['matches'][0];manager.score(item['id'],match['id'],[[21,10]],match['version'])
    detail=client.get('/member/events/'+str(item['id']));assert detail.status_code==200,detail.text
    data=detail.json();assert data['kind']=='large' and data['groups'] and data['standings'] and data['champions']
    assert data['matches'][0]['scores']==[[21,10]] and data['matches'][0]['mine']
    assert data['media_count']==1 and data['participants'][0]['name'] in ('小林','小周')
    assert all(secret not in detail.text for secret in ('member1','member2','password','phone','callback'))
    large=client.get('/member/events?kind=large').json()['events'];assert len(large)==1
    assert not client.get('/member/events?kind=daily').json()['events']
    assert client.get('/member/matches?record_kind=large').json()['statistics']['played']==1
    assert client.get('/member/matches?record_kind=daily').json()['count']==0
    assert client.get('/member/matches?record_kind=casual').json()['count']==0
    assert client.get('/member/matches?record_kind=bad').status_code==400


def test_full_resolution_photos_thumbnail_tags_and_no_anonymous_or_other_member_access(hub,event):
    item,row,_=event;client=hub[4]
    url='/member/media/'+row['id']+'/content'
    assert client.get(url).status_code==403
    headers=login(hub)
    photo=client.get(url);assert photo.status_code==200 and Image.open(io.BytesIO(photo.content)).size==(1200,800)
    thumb=client.get('/member/media/'+row['id']+'/thumbnail');assert max(Image.open(io.BytesIO(thumb.content)).size)<=640
    listed=client.get(f"/member/events/{item['id']}/media?tag=决赛").json();assert listed['count']==1 and listed['rows'][0]['tags']==['决赛','合影']
    assert not listed['rows'][0]['collected'] and 'path' not in listed['rows'][0]
    assert client.get(url+'?download=true').headers['content-disposition'].startswith('attachment')
    login(hub,3)
    assert client.get(url).status_code==403
    assert client.get('/member/events/'+str(item['id'])).status_code==403
    assert client.get(f"/member/events/{item['id']}/media").json()['count']==0


def test_personal_collection_is_idempotent_indexed_and_cannot_edit_original(hub,event):
    item,row,_=event;client=hub[4];headers=login(hub);path='/member/media/'+row['id']+'/collection'
    assert client.post(path,json={'tags':['本人']}).status_code==403
    for _ in range(2):
        response=client.post(path,json={'tags':['本人','Final','ＦＩＮＡＬ'],'note':'第一次决赛'},headers=headers)
        assert response.status_code==200,response.text
    own=client.get('/member/collection?tag=final').json();assert own['count']==1
    assert own['rows'][0]['personal_tags']==['final','本人'] and own['rows'][0]['note']=='第一次决赛'
    assert own['rows'][0]['tags']==['决赛','合影']
    assert client.post(path,json={'user_id':'member2'},headers=headers).status_code==400
    with connect(hub[3].db_path) as db:
        assert db.execute('SELECT COUNT(*) FROM member_media_collection').fetchone()[0]==1
        assert db.execute('SELECT caption FROM media WHERE id=?',(row['id'],)).fetchone()[0]=='决赛全景'
    headers2=login(hub,2);assert client.get('/member/collection').json()['count']==0
    assert client.get('/member/events/'+str(item['id'])).status_code==200
    headers=login(hub)
    assert client.post(path,json={'selected':False},headers=headers).status_code==200
    assert client.get('/member/collection').json()['count']==0
    assert client.get('/member/media/'+row['id']+'/content').status_code==200


def test_visibility_and_shared_metadata_require_event_management(hub,event):
    item,row,_=event;client=hub[4];headers=login(hub)
    metadata='/api/media/'+row['id']+'/metadata'
    assert client.patch(metadata,json={'visibility':'club'},headers=headers).status_code in (401,403)
    admin={'Authorization':'Bearer '+TOKEN}
    response=client.patch(metadata,json={'visibility':'club','tags':['全场'],'expected_version':1},headers=admin)
    assert response.status_code==200,response.text
    assert client.patch(metadata,json={'caption':'stale','expected_version':1},headers=admin).status_code==400
    login(hub,3);assert client.get('/member/media/'+row['id']+'/content').status_code==200
    assert client.get('/member/events/'+str(item['id'])).status_code==403


def test_video_upload_download_range_and_private_collection(hub,event):
    item,row,_=event;client=hub[4];admin={'Authorization':'Bearer '+TOKEN}
    result=client.post(f"/api/tournaments/{item['id']}/media",headers=admin,
        files={'file':('决赛.mp4',mp4(),'video/mp4')},data={'tags':'决赛,视频','caption':'比赛视频'})
    assert result.status_code==200,result.text
    video=result.json();assert video['kind']=='video'
    login(hub);path='/member/media/'+video['id']+'/content'
    response=client.get(path);assert response.content==mp4() and response.headers['content-type']=='video/mp4'
    partial=client.get(path,headers={'Range':'bytes=0-7'});assert partial.status_code==206 and partial.content==mp4()[:8]
    assert client.get(f"/member/events/{item['id']}/media?kind=video&tag=决赛").json()['count']==1
    assert client.get('/member/media/'+video['id']+'/thumbnail').status_code==400
    assert client.post('/api/media',headers=admin,files={'file':('no.mp4',mp4())}).status_code==400


@pytest.mark.parametrize('filename,content',[('bad.mp4',b'html'),('bad.webm',b'\x1a\x45\xdf\xa3fake'),('bad.mp4',b'\0\0\0\x08ftyp')])
def test_video_type_and_structure_validation(filename,content):
    with pytest.raises(ValueError):validate_event_file(filename,content)


def test_tag_indexes_and_rejected_member_and_foreign_scope(hub,event):
    item,row,_=event;login(hub)
    with connect(hub[3].db_path) as db:
        indexes={r[1] for r in db.execute("PRAGMA index_list('event_media_tags')")}
        assert 'event_media_tag_lookup' in indexes
    headers=login(hub)
    assert hub[4].post('/member/media/'+row['id']+'/collection',json={'tags':['x'*41]},headers=headers).status_code==400
    with connect(hub[3].db_path,True) as db:db.execute("UPDATE tour_events SET chat_id='foreign-club' WHERE id=?",(item['id'],))
    assert hub[4].get('/member/media/'+row['id']+'/content').status_code==403
