import copy
import json
from dataclasses import replace
from datetime import timedelta

from fastapi.testclient import TestClient
from app.activity_operations import ActivityOperations
from app.db import connect
from app.main import create_app
from app.service import Service
from app.availability import Availability
from tests.test_core import CoreFixture, TOKEN


# Only schedule labels and anonymous counts belong in the monthly seat overview.
SEAT_BLOCK_FIELDS = {'venue_id', 'venue_name', 'session_id', 'name', 'start', 'end',
                     'formal_capacity', 'substitute_capacity', 'formal_count',
                     'substitute_count', 'waiting_count'}


class ActivityOperationsTests(CoreFixture):
    def setUp(self):
        super().setUp()
        self.workspace = self.platform.workspace_context()
        self.service = Service(self.workspace, self.clock)
        self.ops = ActivityOperations(self.workspace, self.clock)

    def payload(self):
        plan = self.ops.plan()
        return {k: plan[k] for k in ('revision', 'rules')}

    def test_same_rule_can_apply_to_multiple_venues_with_independent_stable_keys(self):
        second = self.service.save_venue({'name': '二号场'})['id']
        data = self.payload()
        self.assertEqual(len(data['rules']), 4)
        self.assertEqual(data['rules'][0]['venue_ids'], [1, second])
        keys = data['rules'][0]['bindings'].copy()
        data['rules'][0].update(name='午间场', start='12:00', end='13:00')
        self.ops.save_plan(data)
        for venue in (1, second):
            result = self.service.sessions('2026-10-13', venue)
            self.assertEqual(result[0]['name'], '午间场')
            self.assertEqual(result[0]['slot_key'], keys[str(venue)])
        self.assertEqual(self.ops.save_plan(self.payload())['changed_venue_ids'], [])

    def test_save_refreshes_previously_read_calendar_and_keeps_booking_snapshot(self):
        self.ops.month('2026-10')
        old = self.s.sessions('2026-10-13')[0]
        self.s.enroll('1001', '小李', day=old['date'], session_id=old['id'])
        data = self.payload(); data['rules'][0].update(name='新场', start='18:00')
        self.ops.save_plan(data)
        changed = self.ops.day(old['date'])['venues'][0]['sessions'][0]
        self.assertEqual((changed['id'], changed['start'], changed['count']), (old['id'], '18:00', 1))
        reg = self.s.registrations(old['date'])['registrations'][0]
        self.assertEqual(reg['session_snapshot']['start'], '17:30')
        new = {'name': '午场', 'weekdays': [0,1,2,3,4], 'start': '12:00', 'end': '13:00',
               'capacity': 8, 'substitute_capacity': 4, 'venue_ids': [1], 'bindings': {}}
        data = self.payload(); data['rules'].append(new); self.ops.save_plan(data)
        day = next(d for d in self.ops.month('2026-10')['days'] if d['date']==old['date'])
        self.assertEqual(day['session_count'], 3)
        self.assertEqual(day['registration_count'], 1)

    def test_atomic_rollback_when_second_venue_has_booked_slot_removal(self):
        second = self.service.save_venue({'name': '二号场'})['id']
        self.service.enroll('1001', '小李', day='2026-10-13', venue_id=second)
        before = self.payload()
        data = copy.deepcopy(before); data['rules'][1]['capacity']=24
        data['rules'][0]['venue_ids']=[1]
        with self.assertRaisesRegex(ValueError, '二号场.*报名历史'):
            self.ops.save_plan(data)
        self.assertEqual(self.payload(), before)

    def test_overlap_and_stale_revisions_leave_every_venue_unchanged(self):
        self.service.save_venue({'name':'二号'})
        before = self.payload(); data=copy.deepcopy(before); data['rules'][1]['start']='20:00'
        with self.assertRaisesRegex(ValueError, '重叠'): self.ops.save_plan(data)
        self.assertEqual(self.payload(), before)
        data=copy.deepcopy(before); data['rules'][0]['capacity']=20; self.ops.save_plan(data)
        with self.assertRaisesRegex(ValueError, '已变化'): self.ops.save_plan(before)

    def test_cannot_cancel_ended_registration_even_through_admin_api(self):
        self.s.enroll('1001','小李',1)
        record=self.s.registrations()['registrations'][0]
        self.assertTrue(record['can_cancel'])
        self.now=self.now.replace(hour=20, minute=30)
        with self.assertRaisesRegex(ValueError,'已结束'): self.s.cancel_person(record['id'])
        rows=self.s.registrations()['registrations']
        self.assertTrue(all(r['status']=='active' and not r['can_cancel'] for r in rows))
        self.now+=timedelta(days=1)
        with self.assertRaisesRegex(ValueError,'已结束'): self.s.cancel_person(record['id'])
        self.assertEqual(len(self.s.registrations('2026-10-12')['registrations']),2)

    def test_cancellation_rechecks_current_time_not_browser_flag(self):
        self.s.enroll('1001','小李')
        record=self.s.registrations()['registrations'][0]
        self.now=self.now.replace(hour=18)
        self.s.cancel_person(record['id'])
        result=self.s.registrations()['registrations'][0]
        self.assertEqual(result['status'],'cancelled'); self.assertFalse(result['can_cancel'])

    def test_day_groups_venues_and_excludes_roster_details_until_requested(self):
        self.service.save_venue({'name':'二号场'})
        self.s.enroll('1001','小李')
        result=self.ops.day('2026-10-12')
        self.assertEqual(len(result['venues']),2)
        self.assertEqual(result['session_count'],4)
        self.assertNotIn('user_id',str(result)); self.assertNotIn('小李',str(result))
        month=self.ops.month('2026-10'); day=month['days'][11]
        self.assertEqual((day['venue_count'],day['session_count'],day['registration_count']),(2,4,1))
        self.assertNotIn('sessions',day)

    def test_http_calendar_partitions_queue_counts_and_capacity_by_venue(self):
        day = '2026-10-13'
        second = self.service.save_venue({'name': '二号场'})['id']
        empty = self.service.save_venue({'name': '空场'})['id']
        self.service.save_slots(1, [
            {'name': '第一场', 'weekdays': [1], 'start': '17:00', 'end': '18:00',
             'capacity': 1, 'substitute_capacity': 1},
            {'name': '第二场', 'weekdays': [1], 'start': '18:00', 'end': '19:00',
             'capacity': 2, 'substitute_capacity': 0}])
        for venue_id, capacity, reserve in ((second, 2, 1), (empty, 3, 2)):
            self.service.save_slots(venue_id, [
                {'name': '第一场', 'weekdays': [1], 'start': '17:00', 'end': '18:00',
                 'capacity': capacity, 'substitute_capacity': reserve}])
        first, later = self.service.sessions(day)
        for user in ('1', '2', '3'):
            self.service.enroll(user, '球友' + user, day=day, session_id=first['id'])
        self.service.enroll('4', '球友4', day=day, session_id=later['id'])
        for user in ('5', '6', '9'):
            self.service.enroll(user, '球友' + user, day=day, venue_id=second)
        self.service.cancel('9', day=day, venue_id=second)

        app = create_app(self.temp.name, TOKEN, clock=self.clock, start_scheduler=False)
        with TestClient(app) as client:
            client.headers['Authorization'] = 'Bearer ' + TOKEN
            response = client.get('/api/activity/calendar?month=2026-10')
            self.assertEqual(response.status_code, 200)
            result = next(row for row in response.json()['days'] if row['date'] == day)
        metrics = {venue['venue_id']: venue for venue in result['venues']}
        fields = ('session_count', 'registration_count', 'capacity', 'formal_count',
                  'substitute_count', 'waiting_count')
        expected = {1: (2, 4, 4, 2, 1, 1), second: (1, 2, 3, 2, 0, 0),
                    empty: (1, 0, 5, 0, 0, 0)}
        self.assertEqual(set(metrics), set(expected))
        for venue_id, values in expected.items():
            with self.subTest(venue_id=venue_id):
                self.assertEqual(tuple(metrics[venue_id][key] for key in fields), values)
                self.assertNotIn('sessions', metrics[venue_id])
        for field in fields:
            with self.subTest(field=field):
                self.assertEqual(result[field], sum(row[field] for row in metrics.values()))
        # Venue capacity separates formal and substitute seats, including an empty
        # venue and a session that has no substitute seats at all.
        self.assertEqual({key: (row['formal_capacity'], row['substitute_capacity'])
                          for key, row in metrics.items()}, {1: (3, 1), second: (2, 1), empty: (3, 2)})
        blocks = result['seat_blocks']
        self.assertEqual(len(blocks), 4)
        for block in blocks:
            self.assertEqual(set(block), SEAT_BLOCK_FIELDS)
        first_block = next(block for block in blocks if block['session_id'] == first['id'])
        later_block = next(block for block in blocks if block['session_id'] == later['id'])
        self.assertEqual((first_block['name'], first_block['start'], first_block['end']),
                         ('第一场', '17:00', '18:00'))
        # The first session is full with a waiting member; the later session still
        # has a formal vacancy. Aggregating them must not erase that distinction.
        queue_fields = ('formal_capacity', 'substitute_capacity', 'formal_count',
                        'substitute_count', 'waiting_count')
        self.assertEqual(tuple(first_block[key] for key in queue_fields), (1, 1, 1, 1, 1))
        self.assertEqual(tuple(later_block[key] for key in queue_fields), (2, 0, 1, 0, 0))
        for venue_id, metric in metrics.items():
            venue_blocks = [block for block in blocks if block['venue_id'] == venue_id]
            for key in queue_fields:
                with self.subTest(venue_id=venue_id, field=key):
                    self.assertEqual(metric[key], sum(block[key] for block in venue_blocks))
        self.assertEqual(result['capacity'], sum(block['formal_capacity'] + block['substitute_capacity']
                                                for block in blocks))
        self.assertNotIn('user_id', str(result))
        self.assertNotIn('球友', str(result))
        self.assertNotIn('registrations', str(blocks))

    def test_large_day_has_all_sessions_but_month_payload_stays_compact(self):
        rules=[]
        for i in range(40):
            rules.append({'name':f'半小时场{i+1}','start':f'{i//2:02d}:{i%2*30:02d}',
                          'end':f'{(i+1)//2:02d}:{(i+1)%2*30:02d}','weekdays':list(range(7))})
        self.service.save_slots(1,rules)
        day=self.ops.day('2026-10-13'); self.assertEqual(day['session_count'],40)
        month=self.ops.month('2026-11')
        self.assertEqual(month['days'][0]['session_count'],40)
        # Exact-seat rendering needs one anonymous summary per session, not a
        # roster. A 30-day month with 40 daily sessions is bounded at 384 KiB of
        # compact UTF-8 JSON; payload size does not scale with membership records.
        self.assertEqual(sum(len(row['seat_blocks']) for row in month['days']), 1200)
        for row in month['days']:
            self.assertEqual(len(row['seat_blocks']), 40)
            self.assertNotIn('sessions', row)
            self.assertTrue(all(set(block) == SEAT_BLOCK_FIELDS for block in row['seat_blocks']))
        self.assertLess(len(json.dumps(month, ensure_ascii=False, separators=(',', ':')).encode('utf-8')),
                        384 * 1024)

    def test_occupancy_and_inactive_venue_are_visible_but_not_bookable(self):
        Availability(self.workspace,self.clock).save({'venue_id':1,'date':'2026-10-13','start':'17:30','end':'19:00','title':'训练'})
        first=self.ops.day('2026-10-13')['venues'][0]['sessions'][0]
        self.assertFalse(first['can_enroll']);self.assertTrue(first['can_manage'])
        self.service.save_venue({'active':False},1)
        first=self.ops.day('2026-10-13')['venues'][0]['sessions'][0]
        self.assertFalse(first['can_enroll'])
        self.assertEqual(self.ops.day('2026-10-14')['session_count'],0)

    def test_started_sessions_and_past_days_remain_original(self):
        old=self.s.sessions()[0];self.now=self.now.replace(hour=18)
        data=self.payload();data['rules'][0]['start']='18:30';self.ops.save_plan(data)
        self.assertEqual(self.ops.day(old['date'])['venues'][0]['sessions'][0]['start'],'17:30')
        self.now+=timedelta(days=1)
        self.assertEqual(self.ops.day(old['date'])['venues'][0]['sessions'][0]['start'],'17:30')

    def test_scope_and_invalid_bindings_cannot_modify_other_venues(self):
        second=self.service.save_venue({'name':'二号'})['id']
        self.platform.update(self.admin,self.ctx.id,{'venue_ids':[1]})
        scoped=ActivityOperations(self.ctx,self.clock)
        self.assertEqual(len(scoped.day('2026-10-13')['venues']),1)
        month = scoped.month('2026-10')
        self.assertEqual({block['venue_id'] for day in month['days'] for block in day['seat_blocks']}, {1})
        data={k:scoped.plan()[k] for k in ('revision','rules')};data['rules'][0]['venue_ids'].append(second)
        with self.assertRaises(PermissionError):scoped.save_plan(data)
        data=self.payload();data['rules'][0]['bindings']['1']='slot:999999'
        with self.assertRaisesRegex(ValueError,'标识'):self.ops.save_plan(data)
        with self.assertRaises(PermissionError):ActivityOperations(self.member,self.clock).plan()

    def test_http_calendar_plan_and_history_delete(self):
        self.s.enroll('1001','小李');record=self.s.registrations()['registrations'][0]
        app=create_app(self.temp.name,TOKEN,clock=self.clock,start_scheduler=False)
        with TestClient(app) as client:
            client.headers['Authorization']='Bearer '+TOKEN
            self.assertEqual(client.get('/api/activity/calendar?month=2026-10').status_code,200)
            self.assertEqual(client.get('/api/activity/day?date=2026-10-13').json()['session_count'],2)
            plan=client.get('/api/activity/slot-plan').json()
            self.assertEqual(client.put('/api/activity/slot-plan',json={k:plan[k] for k in ('revision','rules')}).status_code,200)
            self.now+=timedelta(days=1)
            response=client.delete(f"/api/registrations/{record['id']}")
            self.assertEqual(response.status_code,400);self.assertIn('已结束',response.text)
