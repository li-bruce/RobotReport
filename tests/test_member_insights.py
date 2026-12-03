"""Member overview aggregation preserves identity and historic calendar facts."""
import json

from app.db import connect
from tests.test_member_hub import hub, login, booking


def test_overview_is_private_and_empty_calendar_is_bounded(hub):
    client = hub[4]
    assert client.get('/member/overview').status_code == 403
    login(hub)
    response = client.get('/member/overview')
    assert response.status_code == 200
    data = response.json()
    assert data['insights'] == {
        'date_from':'2025-12-03','date_to':'2026-12-02','days':365,
        'total':0,'active_days':0,'entries':[],'venues':[],
        'weekdays':[{'weekday':i,'count':0} for i in range(7)],
    }
    assert data['trend'] == []
    assert data['match_insights'] == {'by_discipline':[], 'sources':{'casual':0,'tournament':0}}


def test_calendar_counts_only_own_active_bookings_in_session_scope(hub):
    _, _, _, ws, client, _, clock, _ = hub
    first = login(hub)
    assert booking(hub, first, guest_count=2)[0].status_code == 200
    login(hub,2)
    assert booking(hub,login(hub,2))[0].status_code == 200
    login(hub)
    with connect(ws.db_path,True) as db:
        # Another scope with the same actor must never affect this profile.
        record=dict(db.execute('SELECT * FROM registrations WHERE user_id=? AND guest_index=0',('member1',)).fetchone())
        record.pop('id');record['chat_id']='other-club-scope'
        columns=list(record)
        db.execute('INSERT INTO registrations('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+')',list(record.values()))
    data=client.get('/member/overview?user_id=member2').json()
    assert data['summary']['registrations']==3 and data['summary']['guests']==2
    assert data['insights']['total']==1 and data['insights']['active_days']==1
    assert data['insights']['entries']==[{'date':'2026-12-02','count':1}]
    assert data['insights']['weekdays'][2]['count']==1
    assert 'user_id' not in json.dumps(data['insights'])
    assert booking(hub,login(hub),action='cancel',request_id='e'*32)[0].status_code==200
    after=client.get('/member/overview').json()
    assert after['insights']['total']==0 and after['insights']['entries']==[]
    # Guests remain booked but cannot become the member's own activity.
    assert after['summary']['guests']==2


def test_calendar_uses_historical_local_dates_and_excludes_future_and_old(hub):
    _, _, _, ws, client, _, clock, _ = hub
    assert booking(hub,login(hub))[0].status_code==200
    with connect(ws.db_path,True) as db:
        record=db.execute('SELECT id,session_id,session_snapshot FROM registrations WHERE user_id=?',('member1',)).fetchone()
        saved=json.loads(record['session_snapshot'])
        # Current timetable date/name moves; the recorded local date/name wins.
        db.execute('UPDATE sessions SET date=?,venue_name=? WHERE id=?',('2027-01-01','新的场地名称',record['session_id']))
        saved.update(date='2026-01-01',venue_name='原场地')
        db.execute('UPDATE registrations SET session_snapshot=? WHERE id=?',(json.dumps(saved),record['id']))
    data=client.get('/member/overview').json()['insights']
    assert data['entries']==[{'date':'2026-01-01','count':1}]
    assert data['venues']==[{'name':'原场地','count':1}]
    for day in ('2025-12-02','2026-12-03'):
        with connect(ws.db_path,True) as db:
            saved['date']=day
            db.execute('UPDATE registrations SET session_snapshot=? WHERE id=?',(json.dumps(saved),record['id']))
        assert client.get('/member/overview').json()['insights']['total']==0


def test_overview_is_rejected_when_member_approval_is_revoked(hub):
    _,_,_,ws,client,_,_,_=hub
    login(hub)
    with connect(ws.db_path,True) as db:
        db.execute("UPDATE member_records SET status='rejected' WHERE user_id='member1'")
    assert client.get('/member/overview').status_code==403
