"""Anonymous monthly statistics keep the activity/tenant scope and guest semantics."""
from dataclasses import replace
import json

from app.activity_operations import ActivityOperations
from app.db import connect, stamp
from app.service import Service
from app.main import create_app
from fastapi.testclient import TestClient
from tests.test_core import CoreFixture, TOKEN


class ActivityInsightsTests(CoreFixture):
    def setUp(self):
        super().setUp()
        self.workspace = self.platform.workspace_context()
        self.service = Service(self.workspace, self.clock)
        self.ops = ActivityOperations(self.workspace, self.clock)

    def booking(self, user, day='2026-10-13', venue=1, guest=0, status='active', scope=None, session=None):
        session = session or self.service.sessions(day, venue)[0]
        with connect(self.service.path, True) as db:
            seq = db.execute('SELECT COALESCE(MAX(queue_seq),0)+1 FROM registrations').fetchone()[0]
            db.execute('INSERT INTO registrations(session_id,chat_id,user_id,name,guest_index,status,queue_seq,created_at,updated_at) '
                       'VALUES(?,?,?,?,?,?,?,?,?)', (session['id'], scope or self.workspace.scope_id, user,
                        'PRIVATE PERSON ' + user, guest, status, seq, stamp(self.now), stamp(self.now)))
        return session

    def test_monthly_totals_and_frequency_separate_primary_people_from_guests(self):
        self.booking('repeat')
        self.booking('repeat', '2026-10-14')
        self.booking('repeat', guest=1)
        self.booking('repeat', guest=2)
        self.booking('single')
        self.booking('cancelled', status='cancelled')
        self.booking('guest-only', status='cancelled')
        self.booking('guest-only', guest=1)
        self.booking('other-month', '2026-11-03')
        result = self.ops.insights('2026-10')
        self.assertEqual(result['summary'], {'registrations': 6, 'primary_people': 2,
                         'guest_registrations': 3, 'sessions': 2, 'active_days': 2,
                         'peak_count': 5, 'peak_date': '2026-10-13'})
        self.assertEqual([item['people'] for item in result['frequency']], [1, 1, 0, 0])
        self.assertEqual(sum(row['count'] for row in result['daily']), 6)
        self.assertEqual(sum(row['count'] for row in result['weekday_time']), 6)
        self.assertEqual(sum(row['count'] for row in result['venues']), 6)
        self.assertEqual(len(result['daily']), 31)
        self.assertEqual(result['daily'][12]['guest_count'], 3)
        encoded = json.dumps(result)
        for secret in ('PRIVATE PERSON', 'user_id', 'guest_index', 'repeat', 'guest-only', 'session_id'):
            self.assertNotIn(secret, encoded)

    def test_frequency_uses_distinct_sessions_and_all_bucket_boundaries(self):
        for user, count in [('one', 1), ('two', 2), ('three', 3), ('four', 4), ('seven', 7), ('eight', 8), ('nine', 9)]:
            for number in range(count):
                self.booking(user, f'2026-10-{13 + number:02d}')
        # Two activities on the same day are two bookings, not one active day.
        self.booking('twice-same-day', session=self.service.sessions('2026-10-13')[0])
        self.booking('twice-same-day', session=self.service.sessions('2026-10-13')[1])
        result = self.ops.insights('2026-10')
        self.assertEqual([item['people'] for item in result['frequency']], [1, 3, 2, 2])
        self.assertEqual(result['summary']['primary_people'], 8)
        self.assertEqual(result['summary']['registrations'], 36)

    def test_scope_refresh_includes_venue_slot_and_explicit_empty_permissions(self):
        second = self.service.save_venue({'name': 'Scoped second court'})['id']
        a = self.booking('a')
        self.booking('b', session=self.service.sessions('2026-10-13')[1])
        self.booking('c', venue=second)
        scoped = ActivityOperations(self.ctx, self.clock)
        self.assertEqual(scoped.insights('2026-10')['summary']['registrations'], 3)
        self.platform.update(self.admin, self.ctx.id, {'venue_ids': [1], 'slot_keys': [a['slot_key']]})
        self.assertEqual(scoped.insights('2026-10')['summary']['registrations'], 1)
        with self.assertRaises(PermissionError):
            scoped.insights('2026-10', second)
        self.platform.update(self.admin, self.ctx.id, {'slot_keys': []})
        self.assertEqual(scoped.insights('2026-10')['summary']['registrations'], 0)
        self.platform.update(self.admin, self.ctx.id, {'venue_ids': [], 'slot_keys': None})
        result = scoped.insights('2026-10')
        self.assertEqual(result['summary']['registrations'], 0)
        self.assertEqual(result['venues'], [])
        self.platform.update(self.admin, self.ctx.id, {'venue_ids': None, 'slot_keys': None})
        self.assertEqual(scoped.insights('2026-10')['summary']['registrations'], 3)

    def test_same_session_foreign_scope_cannot_inflate_any_distribution(self):
        self.booking('visible')
        self.booking('FOREIGN', scope='unrelated-club-scope')
        result = self.ops.insights('2026-10')
        self.assertEqual(result['summary']['registrations'], 1)
        self.assertEqual(sum(row['people'] for row in result['frequency']), 1)
        self.assertNotIn('FOREIGN', json.dumps(result))

    def test_removed_venue_has_only_authorized_historical_rows(self):
        second = self.service.save_venue({'name': 'Removed court'})['id']
        self.now = self.now.replace(day=10)
        self.booking('past', '2026-10-11', second)
        self.booking('future', '2026-10-13', second)
        self.now = self.now.replace(day=12)
        with connect(self.service.path, True) as db:
            db.execute('INSERT INTO venue_deletions VALUES(?,?,?)', (second, stamp(self.now), 'test'))
        result = self.ops.insights('2026-10', second)
        self.assertEqual(result['summary']['registrations'], 1)
        self.assertEqual(result['venues'], [{'venue_id': second, 'name': 'Removed court', 'deleted': True, 'count': 1}])
        self.platform.update(self.admin, self.ctx.id, {'venue_ids': [1]})
        result = ActivityOperations(self.ctx, self.clock).insights('2026-10')
        self.assertEqual(result['summary']['registrations'], 0)
        self.assertNotIn('Removed court', json.dumps(result))

    def test_empty_month_continuous_dates_validation_and_read_only_behavior(self):
        with connect(self.service.path) as db:
            before = db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
        result = self.ops.insights('2028-02')
        self.assertEqual(len(result['daily']), 29)
        self.assertEqual(result['daily'][0]['date'], '2028-02-01')
        self.assertEqual(result['daily'][-1]['date'], '2028-02-29')
        self.assertEqual([row['people'] for row in result['frequency']], [0, 0, 0, 0])
        self.assertEqual(result['summary']['registrations'], 0)
        self.assertIsNone(result['summary']['peak_date'])
        self.assertEqual(result['weekday_time'], [])
        with connect(self.service.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], before)
        for month in ('', '2026-1', '2026-13', '2026-02-01', '1900-01', None):
            with self.subTest(month=month), self.assertRaises(ValueError):
                self.ops.insights(month)

    def test_non_activity_admin_cannot_read_distribution(self):
        with self.assertRaises(PermissionError):
            ActivityOperations(self.member, self.clock).insights('2026-10')
        restricted = replace(self.workspace, is_admin=False, source='callback', actor='1001')
        with self.assertRaises(PermissionError):
            ActivityOperations(restricted, self.clock).insights('2026-10')

    def test_ended_time_uses_booking_snapshot_but_future_uses_current_schedule(self):
        self.now = self.now.replace(day=10)
        previous = self.service.sessions('2026-10-11')[0]
        future = self.service.sessions('2026-10-13')[0]
        self.service.enroll('1001', 'Snapshot member', day=previous['date'], session_id=previous['id'])
        self.service.enroll('1001', 'Snapshot member', day=future['date'], session_id=future['id'])
        self.now = self.now.replace(day=12)
        with connect(self.service.path, True) as db:
            # A legacy import/configuration update must not overwrite ended history.
            db.execute("UPDATE sessions SET start='12:00',end='13:00' WHERE id IN (?,?)", (previous['id'], future['id']))
        result = self.ops.insights('2026-10')
        heat = {(row['weekday'],row['start'],row['end']):row['count'] for row in result['weekday_time']}
        self.assertEqual(heat[(6, previous['start'], previous['end'])], 1)
        self.assertEqual(heat[(1, '12:00', '13:00')], 1)
        self.assertNotIn((6, '12:00', '13:00'), heat)
        self.assertEqual(result['summary']['registrations'], 2)

    def test_http_route_requires_platform_activity_authority_and_returns_anonymous_month(self):
        self.booking('HTTP-PRIVATE')
        app = create_app(self.temp.name, TOKEN, clock=self.clock, start_scheduler=False)
        grant = self.platform.grant(self.admin, [self.ctx.id])
        with TestClient(app) as client:
            path = '/api/activity/insights?month=2026-10'
            self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.get(path, headers={'Authorization': 'Bearer '+grant['token']}).status_code, 403)
            response = client.get(path, headers={'Authorization': 'Bearer '+TOKEN})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['summary']['registrations'], 1)
            self.assertNotIn('HTTP-PRIVATE', response.text)
            self.assertNotIn('user_id', response.text)
            self.assertEqual(client.get(path+'&venue_id=999999', headers={'Authorization': 'Bearer '+TOKEN}).status_code, 400)
