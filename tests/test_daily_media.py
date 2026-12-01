"""Daily sources, immutable automatic labels, safe upload and personal history."""
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest
from PIL import Image
from tests.test_member_hub import hub,login
from tests.test_event_archive import mp4
from app.daily_media import DailyMedia
from app.event_archive import EventArchive
from app.media import Media
from app.db import connect
from app.members import Members
from app.service import Service


def photo():
    out=io.BytesIO();Image.new('RGB',(900,600),'green').save(out,'PNG');return out.getvalue()


def upload(hub,headers,request_id='a'*32,**data):
    return hub[4].post('/member/daily-media',files={'file':('日常.png',photo(),'image/png')},
                       data={'request_id':request_id,**data},headers=headers)


def test_daily_upload_needs_no_tournament_auto_labels_groups_date_and_collection(hub):
    headers=login(hub);response=upload(hub,headers,tags='训练，合影')
    assert response.status_code==200,response.text
    item=response.json()['item'];assert item['source_kind']=='daily' and item['tournament_id'] is None
    assert {'日常','2026-12-02','组别:一组','训练','合影'}<=set(item['tags'])
    assert item['groups']==[{'id':hub[7][0]['id'],'name':'一组'}] and item['collected']
    assert item['owner_name']=='小林' and item['visibility']=='groups'
    assert 'member1' not in response.text and 'owner_id' not in response.text and 'path' not in item
    daily=hub[4].get('/member/daily-media?tag=日常').json();assert daily['count']==1
    assert hub[4].get('/member/collection?tag=组别:一组').json()['count']==1
    with connect(hub[3].db_path) as db:assert db.execute('SELECT COUNT(*) FROM tour_events').fetchone()[0]==0


def test_only_same_group_sees_group_daily_and_collection_stays_personal(hub):
    headers=login(hub);item=upload(hub,headers).json()['item']
    login(hub,2);assert hub[4].get('/member/daily-media').json()['count']==0
    assert hub[4].get(item['url']).status_code==403
    headers3=login(hub,3);assert hub[4].get('/member/daily-media').json()['count']==1
    assert hub[4].get('/member/collection').json()['count']==0
    assert hub[4].get(item['url']).status_code==200
    assert hub[4].post('/member/daily-media/'+item['id'],json={'caption':'changed','tags':[],'visibility':'club','expected_version':1},headers=headers3).status_code==403
    assert hub[4].post('/member/daily-media/'+item['id']+'/remove',json={},headers=headers3).status_code==403


def test_missing_groups_defaults_private_and_club_choice_is_explicit(hub):
    Members(hub[3],hub[6]).set_groups('member1',[])
    headers=login(hub)
    assert hub[4].post('/member/initial-password',json={'password':'abcd1234'},headers=headers).status_code==200
    item=upload(hub,headers).json()['item']
    assert item['visibility']=='owner' and item['groups']==[] and '组别:一组' not in item['tags']
    headers=login(hub,2);assert hub[4].get('/member/daily-media').json()['count']==0
    item=upload(hub,headers,request_id='b'*32,visibility='club').json()['item']
    login(hub,3);assert hub[4].get(item['url']).status_code==200


def test_upload_retry_is_atomic_including_concurrency_and_rejects_changed_intent(hub):
    headers=login(hub);response=upload(hub,headers,caption='same');assert response.status_code==200
    again=hub[4].post('/member/daily-media',files={'file':('日常.png',photo(),'image/png')},data={'caption':'same','request_id':'a'*32},headers=headers)
    assert again.status_code==200 and again.json()['item']['id']==response.json()['item']['id']
    assert upload(hub,headers,caption='different').status_code==400
    with ThreadPoolExecutor(max_workers=3) as pool:
        replies=list(pool.map(lambda _:upload(hub,headers,request_id='b'*32),range(3)))
    assert all(r.status_code==200 for r in replies),[r.text for r in replies]
    assert len({r.json()['item']['id'] for r in replies})==1
    with connect(hub[3].db_path) as db:
        assert db.execute('SELECT COUNT(*) FROM daily_media').fetchone()[0]==2
        assert db.execute('SELECT COUNT(*) FROM member_media_collection').fetchone()[0]==2
    assert len(list((hub[3].root/'uploads').glob('*.bin')))==2


def test_optional_session_labels_and_original_group_and_time_snapshots(hub):
    service=Service(hub[3],hub[6]);session=service.sessions()[0];headers=login(hub)
    item=upload(hub,headers,venue_id='1',session_id=str(session['id'])).json()['item']
    assert {'场地:主场地','场次:第1场','时段:17:30–20:30'}<=set(item['tags'])
    Members(hub[3],hub[6]).set_groups('member1',[hub[7][1]['id']])
    with connect(hub[3].db_path,True) as db:
        db.execute("UPDATE member_groups SET name='新组名' WHERE id=?",(hub[7][0]['id'],))
        db.execute("UPDATE sessions SET start='18:00' WHERE id=?",(session['id'],))
    original=hub[4].get('/member/collection').json()['rows'][0]
    assert original['groups'][0]['name']=='一组' and original['session']['start']=='17:30'
    assert '组别:一组' in original['auto_tags']
    assert hub[4].get('/member/daily-media',params={'group_id':hub[7][0]['id']}).json()['count']==1


def test_daily_metadata_cannot_remove_automatic_tags_and_uses_revision(hub):
    headers=login(hub);item=upload(hub,headers,tags='练习').json()['item']
    path='/member/daily-media/'+item['id']
    result=hub[4].post(path,json={'caption':'记忆','tags':['精彩瞬间'],'visibility':'club','expected_version':item['version']},headers=headers)
    assert result.status_code==200,result.text
    assert {'日常','2026-12-02','组别:一组','精彩瞬间'}<=set(result.json()['tags'])
    assert '练习' not in result.json()['tags']
    assert hub[4].post(path,json={'tags':[],'visibility':'owner','expected_version':1},headers=headers).status_code==400
    assert hub[4].post(path,json={'day':'2000-01-01'},headers=headers).status_code==400


def test_remove_hides_daily_and_saved_copies_but_keeps_physical_history(hub):
    headers=login(hub);item=upload(hub,headers).json()['item']
    original=hub[3].root/'uploads'
    assert hub[4].post('/member/daily-media/'+item['id']+'/remove',json={},headers=headers).status_code==200
    assert hub[4].get('/member/daily-media').json()['count']==0
    assert hub[4].get('/member/collection').json()['count']==0
    assert hub[4].get(item['url']).status_code==403
    assert len(list(original.glob('*.bin')))==1


def test_regular_announcement_files_never_become_daily_or_member_visible(hub):
    row=Media(hub[3],hub[6]).save('notice.png',photo())
    login(hub)
    assert hub[4].get('/member/daily-media').json()['count']==0
    assert hub[4].get('/member/media/'+row['id']+'/content').status_code==403


@pytest.mark.parametrize('data',[{'day':'2099-01-01'},{'day':'2026-02-30'},{'owner_id':'member2'},{'groups':'fake'},
                                {'venue_id':'9999'},{'session_id':'1'},{'visibility':'public'},{'tags':'x'*41}])
def test_invalid_or_forged_daily_input_has_no_file_or_row(hub,data):
    headers=login(hub);response=upload(hub,headers,**data)
    assert response.status_code==400,response.text
    with connect(hub[3].db_path) as db:assert db.execute('SELECT COUNT(*) FROM media').fetchone()[0]==0
    assert not list((hub[3].root/'uploads').glob('*.bin'))


def test_authentication_and_csrf_happen_before_multipart_parsing(hub,monkeypatch):
    from starlette.requests import Request
    def forbidden(*args,**kwargs):raise AssertionError('body parsed before authentication')
    monkeypatch.setattr(Request,'form',forbidden)
    assert upload(hub,{}).status_code==403
    login(hub);assert upload(hub,{}).status_code==403


def test_video_and_date_filters_and_approved_members_only(hub):
    headers=login(hub)
    response=hub[4].post('/member/daily-media',files={'file':('现场.mp4',mp4(),'video/mp4')},
        data={'day':'2026-12-01','request_id':'c'*32},headers=headers)
    assert response.status_code==200,response.text
    item=response.json()['item']
    assert '2026-12-01' in item['auto_tags'] and item['kind']=='video'
    assert hub[4].get('/member/daily-media?date_from=2026-12-02').json()['count']==0
    assert hub[4].get('/member/daily-media?date_to=2026-12-01&kind=video').json()['count']==1
    assert hub[4].get(item['url'],headers={'Range':'bytes=0-7'}).status_code==206
    Members(hub[3],hub[6]).review('member1','suspended')
    assert hub[4].get(item['url']).status_code==403


def test_phone_photo_orientation_is_applied_before_metadata_is_removed(hub):
    out=io.BytesIO();image=Image.new('RGB',(80,40),'red');exif=Image.Exif();exif[274]=6
    image.save(out,'JPEG',exif=exif)
    headers=login(hub)
    response=hub[4].post('/member/daily-media',files={'file':('phone.jpg',out.getvalue(),'image/jpeg')},headers=headers)
    assert response.status_code==200,response.text
    original=hub[4].get(response.json()['item']['url'])
    with Image.open(io.BytesIO(original.content)) as decoded:
        assert decoded.size==(40,80) and decoded.getexif().get(274,1)==1
