"""Venue removal preserves history and cannot bypass live-work or scope guards."""
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.activity_operations import ActivityOperations
from app.availability import Availability
from app.db import connect, initialize
from app.holidays import HolidaySchedule
from app.main import create_app
from app.member_routing import MemberRouting
from app.service import Service
from app.tournaments import Tournaments
from tests.test_core import CoreFixture, TOKEN
from tests.test_clubs import hub, new_club, login, OLD


class VenueDeletionTests(CoreFixture):
    def setUp(self):
        super().setUp()
        self.venue_id = self.s.save_venue({'name': '可删除球场', 'description': '二楼'})['id']

    def event(self):
        return Tournaments(self.ctx, self.clock).create({'title': '待办赛事', 'kind': 'large',
            'format': 'round_robin', 'keyword': '待办杯', 'venue_id': self.venue_id, 'date': '2026-10-13',
            'registration_open': '2026-10-12T08:00:00+08:00', 'registration_close': '2026-10-13T08:00:00+08:00',
            'creator': self.ctx.actor, 'options': {'discipline': 'singles'}, 'participants': []})

    def test_delete_hides_planning_preserves_id_and_is_idempotent(self):
        with connect(self.s.path) as db:
            before = [tuple(r) for r in db.execute('SELECT * FROM slots WHERE venue_id=?', (self.venue_id,))]
        self.assertEqual(self.s.delete_venue(self.venue_id), {'id': self.venue_id, 'deleted': True})
        self.s.delete_venue(self.venue_id)
        self.assertNotIn(self.venue_id, [v['id'] for v in self.s.venues()])
        self.assertFalse(self.s.venue(self.venue_id)['active'])
        initialize(self.s.path)
        self.assertNotIn(self.venue_id, [v['id'] for v in self.s.venues()])
        newer = self.s.save_venue({'name': '新场地'})
        self.assertGreater(newer['id'], self.venue_id)
        with connect(self.s.path) as db:
            self.assertEqual(before, [tuple(r) for r in db.execute('SELECT * FROM slots WHERE venue_id=?', (self.venue_id,))])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit WHERE action='venue.delete'").fetchone()[0], 1)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        day = ActivityOperations(self.ctx, self.clock).day('2026-10-13')
        self.assertNotIn(self.venue_id, [v['id'] for v in day['venues']])

    def test_historical_registration_and_snapshots_remain_readable(self):
        self.s.enroll('1001', '小李', venue_id=self.venue_id)
        day = self.now.date().isoformat()
        self.now += timedelta(days=1)
        before = self.s.registrations(day, self.venue_id)
        self.s.delete_venue(self.venue_id)
        after = self.s.registrations(day, self.venue_id)
        self.assertEqual(before['registrations'], after['registrations'])
        self.assertEqual(self.s.stats(self.venue_id)['summary']['registrations'], 1)
        operations = ActivityOperations(self.ctx, self.clock)
        historical = next(v for v in operations.day(day)['venues'] if v['id'] == self.venue_id)
        self.assertTrue(historical['deleted'])
        self.assertEqual(sum(session['count'] for session in historical['sessions']), 1)
        self.assertTrue(all(not session['can_enroll'] for session in historical['sessions']))
        calendar = next(row for row in operations.month(day[:7])['days'] if row['date'] == day)
        self.assertEqual(calendar['registration_count'], 1)
        self.assertNotIn(self.venue_id, [v['id'] for v in operations.plan()['venues']])
        from app.member_workspace import MemberWorkspace
        history = MemberWorkspace(self.member, self.clock).activities()
        self.assertEqual(history['count'], 1)
        self.assertEqual(history['rows'][0]['venue_id'], self.venue_id)
        self.assertNotIn(self.venue_id, [s['venue_id'] for s in MemberRouting(self.platform, '1001', self.clock).sessions(self.now.date().isoformat())])

    def test_current_and_future_bookings_block_without_changes(self):
        self.s.enroll('1001', '小李', venue_id=self.venue_id)
        before = self.s.registrations(venue_id=self.venue_id)
        with self.assertRaisesRegex(ValueError, '未结束的报名'):
            self.s.delete_venue(self.venue_id)
        self.assertTrue(self.s.venue(self.venue_id)['active'])
        self.assertEqual(before, self.s.registrations(venue_id=self.venue_id))
        self.s.cancel('1001', venue_id=self.venue_id)
        self.s.enroll('1001', '小李', venue_id=self.venue_id, day='2026-10-13')
        with self.assertRaisesRegex(ValueError, '未结束的报名'):
            self.s.delete_venue(self.venue_id)

    def test_cancelled_future_booking_keeps_history_after_delete(self):
        self.s.enroll('1001', '小李', venue_id=self.venue_id, day='2026-10-13')
        self.s.cancel('1001', venue_id=self.venue_id, day='2026-10-13')
        self.s.delete_venue(self.venue_id)
        rows = self.s.registrations('2026-10-13', self.venue_id)
        self.assertEqual(rows['registrations'][0]['status'], 'cancelled')
        self.assertFalse(any(s['can_enroll'] for s in rows['sessions']))

    def test_pending_event_blocks_cancelled_event_history_survives(self):
        tournament = Tournaments(self.ctx, self.clock)
        event = self.event()
        with self.assertRaisesRegex(ValueError, '未结束赛事'):
            self.s.delete_venue(self.venue_id)
        tournament.transition(event['id'], 'close')
        self.s.delete_venue(self.venue_id)
        self.assertEqual(tournament.get(event['id'])['title'], '待办赛事')
        self.assertIn(event['id'], [row['id'] for row in tournament.list()])
        with self.assertRaisesRegex(ValueError, '已删除'):
            self.event()

    def test_active_occupancy_blocks_until_released(self):
        occupancy = Availability(self.ctx, self.clock)
        record = occupancy.save({'venue_id':self.venue_id,'date':'2026-10-13', 'start':'12:00','end':'13:00','title':'训练占用'})
        with self.assertRaisesRegex(ValueError, '仍被.*占用'):
            self.s.delete_venue(self.venue_id)
        occupancy.release(record['id'], record['version'])
        self.s.delete_venue(self.venue_id)
        self.assertEqual(len(occupancy.list(self.venue_id, '2026-10-13', history=True)), 1)

    def test_explicit_venue_slot_and_reserve_bindings_block_even_disabled_bot(self):
        bot = self.bots[1]['id']
        slot = self.s.slots(self.venue_id)[0]['slot_key']
        cases = [
            {'venue_ids':[self.venue_id], 'slot_keys':None},
            {'venue_ids':None, 'slot_keys':[slot]},
            {'venue_ids':[1], 'slot_keys':None, 'allow_external_substitute':True, 'external_slot_keys':[slot]},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.platform.update(self.admin, bot, case)
                with self.assertRaisesRegex(ValueError, '机器人设置'):
                    self.s.delete_venue(self.venue_id)
                self.platform.update(self.admin, bot, {'allow_external_substitute':False,'external_slot_keys':[], 'slot_keys':None, 'venue_ids':None})
        self.platform.update(self.admin, bot, {'active':False,'venue_ids':[self.venue_id]})
        with self.assertRaisesRegex(ValueError, '机器人设置'):
            self.s.delete_venue(self.venue_id)
        self.platform.update(self.admin, bot, {'venue_ids':None})
        self.s.delete_venue(self.venue_id)

    def test_permission_default_and_scope_guards(self):
        with self.assertRaisesRegex(ValueError, '默认场地不能删除'):
            self.s.delete_venue(1)
        with self.assertRaises(PermissionError):
            Service(self.member,self.clock).delete_venue(self.venue_id)
        scoped=replace(self.platform.workspace_context(),venue_ids=(1,),venue_restricted=True)
        with self.assertRaises(PermissionError):
            Service(scoped,self.clock).delete_venue(self.venue_id)
        with self.assertRaisesRegex(ValueError, '场地不存在'):
            self.s.delete_venue(123456)

    def test_deleted_id_cannot_reenable_schedule_reserve_enroll_or_bind(self):
        bot=self.bots[1]['id'];slot=self.s.slots(self.venue_id)[0]['slot_key']
        self.s.sessions('2026-10-13',self.venue_id)
        self.s.delete_venue(self.venue_id)
        calls=[
            lambda:self.s.save_venue({'active':True},self.venue_id),
            lambda:self.s.save_venue({'name':'新名字'},self.venue_id),
            lambda:self.s.save_slots(self.venue_id,[]),
            lambda:HolidaySchedule(self.ctx,self.clock).save(self.venue_id,{'enabled':True}),
            lambda:Availability(self.ctx,self.clock).save({'venue_id':self.venue_id,'date':'2026-10-13','start':'12:00','end':'13:00','title':'不应创建'}),
            lambda:self.s.enroll('1001','小李',venue_id=self.venue_id,day='2026-10-13'),
            lambda:self.platform.update(self.admin,bot,{'venue_ids':[self.venue_id]}),
            lambda:self.platform.update(self.admin,bot,{'slot_keys':[slot]}),
            lambda:self.platform.update(self.admin,bot,{'allow_external_substitute':True,'external_slot_keys':[slot],'venue_ids':[1]}),
        ]
        for call in calls:
            with self.subTest(operation=call),self.assertRaises((ValueError,PermissionError)):
                call()
        self.assertFalse(self.s.venue(self.venue_id)['active'])

    def test_stale_registration_and_session_generation_cannot_race_deletion(self):
        day='2026-10-13'
        session=self.s.resolve_session(day,self.venue_id)
        venue=self.s.venue(self.venue_id)
        self.s.delete_venue(self.venue_id)
        with patch.object(self.s,'resolve_session',return_value=session):
            with self.assertRaisesRegex(ValueError,'已删除'):
                self.s.enroll('1001','小李',venue_id=self.venue_id,day=day)
        with connect(self.s.path,True) as db:
            self.assertEqual(self.s._sessions(db,'2026-10-14',venue),[])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM registrations WHERE session_id=?',(session['id'],)).fetchone()[0],0)

    def test_stale_occupancy_and_slot_write_cannot_race_deletion(self):
        availability=Availability(self.ctx,self.clock)
        old=availability._scope
        def stale_scope(*args,**kwargs):
            old(*args,**kwargs)
            self.s.delete_venue(self.venue_id)
        with patch.object(availability,'_scope',side_effect=stale_scope):
            with self.assertRaisesRegex(ValueError,'已删除'):
                availability.save({'venue_id':self.venue_id,'date':'2026-10-13','start':'12:00','end':'13:00','title':'不应创建'})
        with connect(self.s.path,True) as db:
            with self.assertRaisesRegex(ValueError,'已删除'):
                self.s._save_slots(db,self.venue_id,[])

    def test_api_delete_is_authenticated_and_counts_exclude_tombstone(self):
        app=create_app(self.platform.root,start_scheduler=False,live=False,clock=self.clock)
        with TestClient(app) as client:
            path=f'/api/venues/{self.venue_id}'
            self.assertEqual(client.delete(path).status_code,401)
            headers={'Authorization':'Bearer '+TOKEN}
            before=client.get('/api/workspace',headers=headers).json()['counts']['venues']
            response=client.delete(path,headers=headers)
            self.assertEqual(response.status_code,200,response.text)
            self.assertTrue(response.json()['deleted'])
            self.assertNotIn(self.venue_id,[v['id'] for v in client.get('/api/venues',headers=headers).json()])
            self.assertEqual(client.get('/api/workspace',headers=headers).json()['counts']['venues'],before-1)
            self.assertEqual(client.patch(path,headers=headers,json={'active':True}).status_code,400)
            self.assertEqual(client.delete('/api/venues/1',headers=headers).status_code,400)

    def test_registry_scope_is_rechecked_before_writing_new_or_existing_bot(self):
        for create in (False, True):
            with self.subTest(create=create):
                venue = self.s.save_venue({'name': '并发范围'})['id']
                old = self.platform._scope_value
                deleted = False
                def stale_scope(key, value):
                    nonlocal deleted
                    result = old(key, value)
                    if key == 'venue_ids' and value == [venue] and not deleted:
                        deleted = True
                        self.s.delete_venue(venue)
                    return result
                before = self.platform.list(self.admin)
                with patch.object(self.platform, '_scope_value', side_effect=stale_scope):
                    with self.assertRaisesRegex(ValueError, '不存在或停用'):
                        if create:
                            self.platform.create(self.admin, {'name': '不应保留', 'venue_ids': [venue]})
                        else:
                            self.platform.update(self.admin, self.bots[1]['id'], {'name': '不应覆盖', 'venue_ids': [venue]})
                self.assertEqual(before, self.platform.list(self.admin))

    def test_stale_external_reserve_and_channel_cannot_bind_deleted_venue(self):
        slot = self.s.slots(self.venue_id)[0]['slot_key']
        before = self.platform.bot(self.bots[1]['id'])
        old = self.platform._external_registration
        def stale_external(*args, **kwargs):
            result = old(*args, **kwargs)
            self.s.delete_venue(self.venue_id)
            return result
        with patch.object(self.platform, '_external_registration', side_effect=stale_external):
            with self.assertRaisesRegex(ValueError, '不存在的场次'):
                self.platform.update(self.admin, self.bots[1]['id'], {'venue_ids': [1],
                    'allow_external_substitute': True, 'external_slot_keys': [slot]})
        self.assertEqual(before, self.platform.bot(self.bots[1]['id']))
        channel = self.platform.list_channels(self.admin, self.bots[1]['id'])[0]
        with self.assertRaisesRegex(ValueError, '不存在或停用'):
            self.platform.save_channel(self.admin, self.bots[1]['id'], {'default_venue_id': self.venue_id}, channel['id'])

    def test_deleted_venue_cannot_gain_reservations_through_completed_event(self):
        event = self.event()
        with connect(self.s.path, True) as db:
            db.execute("UPDATE tour_events SET status='completed' WHERE id=?", (event['id'],))
        self.s.delete_venue(self.venue_id)
        with patch('app.competitions._now', self.clock):
            with self.assertRaisesRegex(ValueError, '已删除'):
                Tournaments(self.ctx, self.clock).update(event['id'], {'options': {
                    'reservations': [{'date': '2026-10-13', 'start': '12:00', 'end': '13:00'}]}})
        with connect(self.s.path) as db:
            self.assertFalse(db.execute('SELECT 1 FROM venue_reservations WHERE venue_id=?', (self.venue_id,)).fetchone())

    def test_parallel_enrollment_and_deletion_never_leave_live_orphan(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(2)
        def operation(remove):
            service = Service(self.ctx, self.clock)
            barrier.wait(timeout=5)
            try:
                return service.delete_venue(self.venue_id) if remove else service.enroll('1001', '小李', venue_id=self.venue_id)
            except ValueError as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(operation, (True, False)))
        with connect(self.s.path) as db:
            deleted = bool(db.execute('SELECT 1 FROM venue_deletions WHERE venue_id=?', (self.venue_id,)).fetchone())
            count = db.execute("SELECT COUNT(*) FROM registrations r JOIN sessions s ON s.id=r.session_id WHERE s.venue_id=? AND r.status='active'", (self.venue_id,)).fetchone()[0]
        self.assertEqual(count, 0 if deleted else 1)
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)


    def test_future_cached_sessions_do_not_keep_deleted_venue_in_calendar(self):
        session = self.s.sessions('2026-10-20', self.venue_id)[0]
        self.s.sessions('2026-11-03', self.venue_id)
        self.s.delete_venue(self.venue_id)
        operations = ActivityOperations(self.ctx, self.clock)
        self.assertTrue(all(not row['can_manage'] for row in self.s.sessions('2026-10-20', self.venue_id)))
        with self.assertRaisesRegex(ValueError, '已删除'):
            self.s.save_session_constraints(session['id'], {'capacity': 16, 'min_level': 2})
        self.assertNotIn(self.venue_id, [v['id'] for v in operations.day('2026-10-20')['venues']])
        for month in ('2026-10', '2026-11'):
            result = operations.month(month)
            self.assertNotIn(self.venue_id, [v['id'] for v in result['venues']])
            self.assertTrue(all(self.venue_id not in [v['venue_id'] for v in day['venues']] for day in result['days']))


# The same numeric venue ID in another club belongs to a separate business DB.
def test_delete_isolated_to_authenticated_club(hub):
    root, client, _ = hub
    club, prefix, child = new_club(hub)
    main = Service(root.state.platform.workspace_context())
    secondary = Service(child.state.platform.workspace_context())
    own = main.save_venue({'name': '原俱乐部场地'})['id']
    other = secondary.save_venue({'name': '另一个俱乐部场地'})['id']
    assert own == other
    headers = login(client, prefix)
    assert client.delete(f'/api/venues/{own}', headers=headers).status_code == 401
    assert client.delete(f'{prefix}/api/venues/{other}', headers=headers).status_code == 200
    assert main.venue(own)['active']
    assert any(v['id'] == own for v in main.venues())
    assert not any(v['id'] == other for v in secondary.venues())
    login(client, password=OLD)
    assert any(v['id'] == own for v in client.get('/api/venues').json())
