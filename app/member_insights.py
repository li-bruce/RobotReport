"""Bounded personal activity aggregates for the member overview.

The caller supplies the approved member's context. Queries always use both the
club scope and that session's actor; no client-supplied identity is accepted.
Dates refer to the activity's saved local calendar day, not a UTC timestamp.
"""
from collections import Counter
from datetime import date, timedelta

from .db import connect


def activity_insights(ctx, clock) -> dict:
    """Return one year of own, non-cancelled bookings and compact distributions.

    A day count is a number of booked sessions, not attendance or occupied seats.
    Guest bookings, cancellations and future sessions do not fill the calendar.
    Historic session snapshots remain authoritative after timetable changes.
    """
    end = clock().date()
    start = end - timedelta(days=364)
    with connect(ctx.db_path) as db:
        records = db.execute('''
            WITH own AS (
                SELECT COALESCE(json_extract(NULLIF(r.session_snapshot,''),'$.date'),s.date) AS day,
                       COALESCE(json_extract(NULLIF(r.session_snapshot,''),'$.venue_name'),s.venue_name) AS venue
                FROM registrations r JOIN sessions s ON s.id=r.session_id
                WHERE r.chat_id=? AND r.user_id=? AND r.guest_index=0 AND r.status='active'
            )
            SELECT day,venue,COUNT(*) AS count FROM own
            WHERE day>=? AND day<=? GROUP BY day,venue ORDER BY day,venue
        ''', (ctx.scope_id, ctx.actor, start.isoformat(), end.isoformat())).fetchall()
    days, venues, weekdays = Counter(), Counter(), Counter()
    for row in records:
        day, count = row['day'], row['count']
        days[day] += count
        venues[row['venue'] or '未记录场地'] += count
        weekdays[date.fromisoformat(day).weekday()] += count
    by_venue = sorted(venues.items(), key=lambda item: (-item[1], item[0]))
    visible = [{'name': name, 'count': count} for name, count in by_venue[:4]]
    if len(by_venue) > 4:
        visible.append({'name': '其他场地', 'count': sum(count for _, count in by_venue[4:])})
    return {
        'date_from': start.isoformat(), 'date_to': end.isoformat(), 'days': 365,
        'total': sum(days.values()), 'active_days': len(days),
        'entries': [{'date': day, 'count': count} for day, count in sorted(days.items())],
        'venues': visible,
        'weekdays': [{'weekday': index, 'count': weekdays[index]} for index in range(7)],
    }
