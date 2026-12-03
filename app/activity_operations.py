"""Multi-venue calendar summaries and atomic weekly schedule planning."""
import calendar
import hashlib
import json
import re
from datetime import date

from .db import connect, dumps, audit
from .service import Service, day_value, integer
from .availability import Availability


class ActivityOperations:
    def __init__(self, ctx, clock):
        self.service = Service(ctx, clock)
        self.clock = clock

    def _venues(self, history_start=None, history_end=None):
        """Keep removed venues in historical calendars, never in planning lists."""
        self.service.require_admin('activity.manage')
        venues = self.service.venues()
        if history_start is None:
            return venues
        end = min(history_end or history_start, self.clock().date().isoformat())
        if history_start > end:
            return venues
        with connect(self.service.path) as db:
            ids = {r[0] for r in db.execute(
                'SELECT DISTINCT venue_id FROM sessions WHERE date BETWEEN ? AND ?', (history_start, end))}
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'tour_events' in tables:
                ids.update(r[0] for r in db.execute(
                    "SELECT venue_id FROM tour_events WHERE date BETWEEN ? AND ? AND status NOT IN ('deleted','draft')", (history_start, end)))
            if 'venue_reservations' in tables:
                ids.update(r[0] for r in db.execute(
                    'SELECT venue_id FROM venue_reservations WHERE date BETWEEN ? AND ?', (history_start, end)))
            removed = {r[0] for r in db.execute('SELECT venue_id FROM venue_deletions')}
        for venue_id in sorted(ids & removed):
            try:
                venues.append(self.service.venue(venue_id) | {'deleted': True})
            except PermissionError:
                continue
        return sorted(venues, key=lambda venue: venue['id'])

    def day(self, day):
        day_value(day)
        venues = self._venues(day)
        result = []
        with connect(self.service.path, True) as db:
            for venue in venues:
                sessions = self.service._sessions(db, day, venue)
                result.append(venue | {'sessions': sessions})
        return {'date': day, 'venues': result, 'session_count': sum(len(v['sessions']) for v in result)}

    def month(self, month):
        if not re.fullmatch(r'\d{4}-\d{2}', month):
            raise ValueError('月份格式为 YYYY-MM')
        first = day_value(month + '-01')
        if abs((first - self.clock().date()).days) > 3660:
            raise ValueError('日历查询范围为前后10年')
        end = f'{month}-{calendar.monthrange(first.year, first.month)[1]:02d}'
        venues = self._venues(first.isoformat(), end)
        days = []
        # One transaction for the whole month; never load member/roster records here.
        occupancies = [r for v in venues for r in Availability(self.service.ctx, self.clock).list(v['id'], first.isoformat(), end)]
        with connect(self.service.path, True) as db:
            from .holidays import date_info
            events = self._event_days(db, first.isoformat(), end, venues)
            for number in range(1, calendar.monthrange(first.year, first.month)[1] + 1):
                day = f'{month}-{number:02d}'
                rows = [s for venue in venues if not venue.get('deleted') or day <= self.clock().date().isoformat()
                        for s in self.service._sessions(db, day, venue)]
                labels = [date_info(db, v['id'], day) for v in venues]
                # Group the already scoped sessions once; each venue's matrix uses
                # the same queue categories and combined capacity as the day totals.
                venue_rows = {}
                for session in rows:
                    venue_rows.setdefault(session['venue_id'], []).append(session)
                metrics = []
                for venue in venues:
                    sessions = venue_rows.get(venue['id'], [])
                    if not sessions:
                        continue
                    metrics.append({'venue_id': venue['id'], 'name': venue['name'],
                                    'session_count': len(sessions),
                                    'registration_count': sum(s['count'] for s in sessions),
                                    'capacity': sum(s['capacity'] + s['substitute_capacity'] for s in sessions),
                                    'formal_capacity': sum(s['capacity'] for s in sessions),
                                    'substitute_capacity': sum(s['substitute_capacity'] for s in sessions),
                                    'formal_count': sum(s['formal_count'] for s in sessions),
                                    'substitute_count': sum(s['substitute_count'] for s in sessions),
                                    'waiting_count': sum(s['waitlist_count'] for s in sessions)})
                # Keep each session's seat totals separate: an empty later session
                # must not hide a full session or its waitlist. This allowlist is
                # intentionally anonymous and reuses the scoped session rows.
                venue_names = {venue['id']: venue['name'] for venue in venues}
                seat_blocks = [{'venue_id': s['venue_id'],
                                'venue_name': s.get('venue_name') or venue_names[s['venue_id']],
                                'session_id': s['id'], 'name': s['name'],
                                'start': s['start'], 'end': s['end'],
                                'formal_capacity': s['capacity'],
                                'substitute_capacity': s['substitute_capacity'],
                                'formal_count': s['formal_count'],
                                'substitute_count': s['substitute_count'],
                                'waiting_count': s['waitlist_count']} for s in rows]
                days.append({'date': day, 'session_count': len(rows),
                             'seat_blocks': seat_blocks,
                             'venue_count': len({s['venue_id'] for s in rows}),
                             'registration_count': sum(s['count'] for s in rows),
                             'occupied_count': sum(bool(s.get('occupancies')) for s in rows),
                             'occupancy_count': sum(r['date'] == day for r in occupancies),
                             'day_label': ' / '.join(dict.fromkeys(label for _, label, _, _ in labels if label)),
                             'is_weekend': date.fromisoformat(day).weekday() >= 5,
                             'is_holiday': any(kind == 'holiday' for kind, *_ in labels),
                             'is_workday': any(kind == 'workday' for kind, *_ in labels),
                             'calendar_known': all(known for _, _, known, _ in labels),
                             'capacity': sum(s['capacity'] + s['substitute_capacity'] for s in rows),
                             'formal_count': sum(s['formal_count'] for s in rows),
                             'substitute_count': sum(s['substitute_count'] for s in rows),
                             'waiting_count': sum(s['waitlist_count'] for s in rows),
                             'venues': metrics, 'events': events.get(day, []), 'event_count': len(events.get(day, []))})
        return {'month': month, 'venues': venues, 'days': days}

    def insights(self, month, venue_id=None):
        """Anonymous active bookings by activity date, within current admin scope.

        People are primary bookers with an active guest_index=0 row, counted once
        per session. Guests remain separate seat bookings, never inferred members.
        This is a read-only summary; planned empty sessions are not materialized.
        """
        self.service.scope_context()
        self.service.require_admin('activity.manage')
        if not isinstance(month, str) or not re.fullmatch(r'\d{4}-\d{2}', month):
            raise ValueError('月份格式为 YYYY-MM')
        first = day_value(month + '-01')
        if abs((first - self.clock().date()).days) > 3660:
            raise ValueError('日历查询范围为前后10年')
        day_count = calendar.monthrange(first.year, first.month)[1]
        end = f'{month}-{day_count:02d}'
        venues = self._venues(first.isoformat(), end)
        if venue_id is not None:
            self.service.venue(venue_id)
            venues = [v for v in venues if v['id'] == venue_id]
        allowed = {v['id']: v for v in venues}
        current_day = self.clock().date().isoformat()
        with connect(self.service.path) as db:
            rows = [dict(r) for r in db.execute(
                "SELECT r.user_id,r.guest_index,r.session_id,r.session_snapshot,s.date,s.venue_id,s.slot_key,s.start,s.end "
                "FROM registrations r JOIN sessions s ON s.id=r.session_id "
                "WHERE r.chat_id=? AND r.status='active' AND s.date BETWEEN ? AND ?",
                (self.service.ctx.scope_id, first.isoformat(), end))
                if r['venue_id'] in allowed
                and (not allowed[r['venue_id']].get('deleted') or r['date'] <= current_day)
                and self.service.allows_session(dict(r))]
        # Ended activities retain booking-time history. Future bookings follow
        # their current schedule, since a confirmed schedule edit moves them too.
        for row in rows:
            saved = row.pop('session_snapshot', '{}')
            if row['date'] < current_day or (row['date'] == current_day and row['end'] <= self.clock().strftime('%H:%M')):
                try:
                    snapshot = json.loads(saved)
                except (ValueError, TypeError):
                    snapshot = {}
                if isinstance(snapshot, dict):
                    for field in ('start', 'end'):
                        if re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(snapshot.get(field, ''))):
                            row[field] = snapshot[field]
        daily = {f'{month}-{number:02d}': {'date': f'{month}-{number:02d}', 'count': 0,
                 'guest_count': 0, 'session_count': 0} for number in range(1, day_count + 1)}
        people, sessions, time_groups, venue_counts = {}, {}, {}, {}
        for row in rows:
            daily[row['date']]['count'] += 1
            daily[row['date']]['guest_count'] += row['guest_index'] > 0
            sessions[row['session_id']] = row['date']
            if row['guest_index'] == 0:
                people.setdefault(row['user_id'], set()).add(row['session_id'])
            key = (date.fromisoformat(row['date']).weekday(), row['start'], row['end'])
            time_groups[key] = time_groups.get(key, 0) + 1
            venue_counts[row['venue_id']] = venue_counts.get(row['venue_id'], 0) + 1
        for day in sessions.values():
            daily[day]['session_count'] += 1
        frequency = [{'key': key, 'label': label, 'people': 0} for key, label in
                     [('1', '1 场'), ('2-3', '2–3 场'), ('4-7', '4–7 场'), ('8+', '8 场及以上')]]
        for session_ids in people.values():
            count = len(session_ids)
            frequency[0 if count == 1 else 1 if count <= 3 else 2 if count <= 7 else 3]['people'] += 1
        peak = max(daily.values(), key=lambda row: row['count'])
        return {'month': month, 'today': current_day, 'venue_id': venue_id,
                'summary': {'registrations': len(rows), 'primary_people': len(people),
                            'guest_registrations': sum(row['guest_index'] > 0 for row in rows),
                            'sessions': len(sessions), 'active_days': sum(row['count'] > 0 for row in daily.values()),
                            'peak_count': peak['count'], 'peak_date': peak['date'] if peak['count'] else None},
                'daily': list(daily.values()), 'frequency': frequency,
                'weekday_time': [{'weekday': key[0], 'start': key[1], 'end': key[2], 'count': value}
                                 for key, value in sorted(time_groups.items(), key=lambda item: (item[0][1], item[0][2], item[0][0]))],
                'venues': [{'venue_id': venue['id'], 'name': venue['name'],
                            'deleted': bool(venue.get('deleted')), 'count': venue_counts.get(venue['id'], 0)}
                           for venue in venues]}

    def _event_days(self, db, start, end, venues):
        result = {}
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='tour_events'").fetchone():
            return result
        visible = {v['id'] for v in venues}
        for event in db.execute("SELECT id,title,kind,venue_id,date,options FROM tour_events WHERE chat_id=? AND status NOT IN ('cancelled','draft')", (self.service.ctx.scope_id,)):
            if event['venue_id'] not in visible:
                continue
            options = json.loads(event['options'])
            if self.service.ctx.slot_keys is not None:
                session = db.execute('SELECT slot_key FROM sessions WHERE id=?', (options.get('session_id'),)).fetchone()
                if event['kind'] == 'daily' and (not session or session[0] not in self.service.ctx.slot_keys):
                    continue
            dates = {event['date']} | {r['date'] for r in options.get('reservations', [])}
            dates.update(r[0][:10] for r in db.execute('SELECT scheduled_at FROM tour_matches WHERE tournament_id=? AND scheduled_at IS NOT NULL', (event['id'],)))
            for day in dates:
                if start <= day <= end:
                    result.setdefault(day, []).append({k: event[k] for k in ('id','title','kind','venue_id')})
        return result

    @staticmethod
    def _date_revision(row):
        return hashlib.sha256(row['slots'].encode()).hexdigest() if row else ''

    def date_plans(self, year):
        integer(year, 2000, 2100, '年份')
        venues = self._venues()
        from .scope import special_rules
        with connect(self.service.path) as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM special_dates WHERE date>=? AND date<=? ORDER BY date,venue_id',
                                                (f'{year}-01-01', f'{year}-12-31')) if r['venue_id'] in {v['id'] for v in venues}]
        result = []
        for row in rows:
            rules = special_rules(row['venue_id'], row['date'], json.loads(row['slots']))
            if self.service.ctx.slot_keys is not None:
                rules = [s for s in rules if s['slot_key'] in self.service.ctx.slot_keys]
                if not rules:
                    continue
            result.append(row | {'slots': rules, 'revision': self._date_revision(row),
                                 'can_edit': row['date'] >= self.clock().date().isoformat()})
        return {'year': year, 'venues': venues, 'plans': result}

    def save_date_plan(self, venue_id, day, data, remove=False):
        self._venues()
        self.service.venue(venue_id, True)
        if self.service.scope_context().slot_keys is not None:
            raise PermissionError('请在后台全局活动管理中调整指定日期')
        if day_value(day) < self.clock().date():
            raise ValueError('过去的非周期性安排只读')
        if not isinstance(data, dict) or set(data) != ({'revision'} if remove else {'revision','slots'}):
            raise ValueError('请提交指定日期安排及版本')
        with connect(self.service.path, True) as db:
            from .venue_lifecycle import require_not_deleted
            require_not_deleted(db, venue_id)
            old = db.execute('SELECT * FROM special_dates WHERE venue_id=? AND date=?', (venue_id, day)).fetchone()
            if data['revision'] != self._date_revision(old):
                raise ValueError('指定日期安排已变化，请刷新后重试')
            if remove:
                db.execute('DELETE FROM special_dates WHERE venue_id=? AND date=?', (venue_id, day))
                from .holidays import rules_for_day
                self.service._sync_future_sessions(db, venue_id, rules_for_day(db, venue_id, day)[0], day)
                audit(db, self.service.ctx.actor, 'date_plan.remove', {'venue_id': venue_id, 'date': day})
            else:
                normalized = self.service.validate_slots(data['slots'])
                for row in normalized:
                    row['weekdays'] = list(range(7))
                    row.pop('skip_holidays', None)
                self.service.validate_slots(normalized)
                self.service._save_slots(db, venue_id, normalized, day)
        return self.date_plans(date.fromisoformat(day).year)

    def _plan(self, db, venues):
        records = [dict(r) for r in db.execute('SELECT * FROM slots ORDER BY id') if r['venue_id'] in {v['id'] for v in venues}]
        revision = hashlib.sha256(dumps([venues, records]).encode()).hexdigest()
        grouped = {}
        for record in records:
            rule = json.loads(record['definition'])
            if rule.get('retired'):
                continue
            key = 'slot:' + str(record['id'])
            if self.service.ctx.slot_keys is not None and key not in self.service.ctx.slot_keys:
                continue
            definition = {k: rule[k] for k in ('name', 'weekdays', 'start', 'end', 'capacity', 'substitute_capacity')}
            definition['skip_holidays'] = rule.get('skip_holidays', False)
            signature = json.dumps(definition, sort_keys=True)
            group = grouped.setdefault(signature, definition | {'venue_ids': [], 'bindings': {}})
            group['venue_ids'].append(record['venue_id'])
            group['bindings'][str(record['venue_id'])] = key
        return {'revision': revision, 'venues': venues, 'rules': list(grouped.values())}

    def plan(self):
        venues = self._venues()
        with connect(self.service.path) as db:
            return self._plan(db, venues)

    def save_plan(self, data):
        venues = self._venues()
        if self.service.scope_context().slot_keys is not None:
            raise PermissionError('请在后台全局活动管理中调整时段规则')
        if not isinstance(data, dict) or set(data) != {'revision', 'rules'}:
            raise ValueError('请提交完整时段计划并携带当前版本')
        if not isinstance(data['rules'], list) or len(data['rules']) > 1000:
            raise ValueError('时段规则须为列表，最多1000条')
        with connect(self.service.path, True) as db:
            current = self._plan(db, venues)
            if data['revision'] != current['revision']:
                raise ValueError('时段或场地已变化，请刷新后重试')
            by_venue = {v['id']: [] for v in venues}
            known = {str(v): {r['bindings'][str(v)] for r in current['rules'] if v in r['venue_ids']} for v in by_venue}
            for rule in data['rules']:
                if not isinstance(rule, dict) or set(rule) - {'name', 'weekdays', 'start', 'end', 'capacity', 'substitute_capacity', 'skip_holidays', 'venue_ids', 'bindings'}:
                    raise ValueError('时段计划字段无效')
                ids, bindings = rule.get('venue_ids'), rule.get('bindings', {})
                if not isinstance(ids, list) or not ids or len(ids) != len(set(map(str, ids))):
                    raise ValueError('每条规则须选择适用场地，且不能重复')
                if not isinstance(bindings, dict) or any(not isinstance(k, str) or not isinstance(v, str) or v not in known.get(k, set()) for k, v in bindings.items()):
                    raise ValueError('时段标识不属于当前场地，请刷新后重试')
                for venue_id in ids:
                    integer(venue_id, 1, 2**63-1, '场地编号')
                    if venue_id not in by_venue:
                        raise PermissionError('不能管理范围之外的场地')
                    definition = {k: v for k, v in rule.items() if k not in ('venue_ids', 'bindings')}
                    definition.setdefault('skip_holidays', False)
                    if str(venue_id) in bindings:
                        definition['slot_key'] = bindings[str(venue_id)]
                    by_venue[venue_id].append(definition)
            # Validate every venue before any changes; synchronization uses this same transaction.
            plans = {v: self.service.validate_slots(rows) for v, rows in by_venue.items()}
            changed = []
            for venue in venues:
                vid = venue['id']
                before = [dict({k: x for k, x in r.items() if k not in ('venue_ids', 'bindings')}, slot_key=r['bindings'][str(vid)])
                          for r in current['rules'] if vid in r['venue_ids']]
                if sorted(map(dumps, plans[vid])) == sorted(map(dumps, before)):
                    continue
                if not venue['active']:
                    raise ValueError(f"请先启用场地「{venue['name']}」后调整时段")
                try:
                    self.service._save_slots(db, vid, plans[vid])
                except ValueError as error:
                    raise ValueError(f"{venue['name']}：{error}") from None
                changed.append(vid)
            result = self._plan(db, venues)
            return result | {'changed_venue_ids': changed}
