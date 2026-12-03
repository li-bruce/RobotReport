"""Remove venues from future planning without discarding their historical identity."""
import json
from contextlib import nullcontext

from .db import audit, connect, stamp


def require_not_deleted(db, venue_id):
    """Reject a removed venue inside the caller's business write transaction."""
    if db.execute('SELECT 1 FROM venue_deletions WHERE venue_id=?', (venue_id,)).fetchone():
        raise ValueError('场地已删除，不能继续修改或安排活动')


def require_active(db, venue_id):
    """Recheck liveness after acquiring the write lock, including stale requests."""
    require_not_deleted(db, venue_id)
    row = db.execute('SELECT active FROM venues WHERE id=?', (venue_id,)).fetchone()
    if not row or not row['active']:
        raise ValueError('场地已停用，请重新选择')


def _bound_bots(service, venue_id):
    """Find explicit robot assignments; unrestricted bots need no reassignment."""
    if not service.ctx.platform_root:
        return []
    from .scope import slot_locations
    locations = slot_locations(service.path)
    names = []
    with connect(service.ctx.platform_root / 'registry.sqlite3') as db:
        for row in db.execute("SELECT name,venue_ids,slot_keys,external_slot_keys FROM bots WHERE deleted_at='' ORDER BY name"):
            venues = json.loads(row['venue_ids'])
            keys = (json.loads(row['slot_keys']) or []) + (json.loads(row['external_slot_keys']) or [])
            if (venues is not None and venue_id in venues) or any(locations.get(key) == venue_id for key in keys):
                names.append(row['name'])
    return names


def delete(service, venue_id):
    """Soft-delete one venue after checking scope, live work and bot bindings.

    The business write lock makes booking/event/occupancy checks atomic with the
    tombstone. Venue, slot, session and result rows remain available to history.
    Explicit robot bindings must be removed by an administrator rather than
    silently redirecting their registration traffic to another venue.
    """
    service.require_admin('activity.manage')
    venue = service.venue(venue_id)
    if venue['id'] == 1:
        raise ValueError('默认场地不能删除，可编辑或停用')
    at = service.clock()
    # Registry-first lock order also serializes robot assignment writes. Their
    # scope validation runs under the same registry lock before committing.
    registry = connect(service.ctx.platform_root / 'registry.sqlite3', True) if service.ctx.platform_root else nullcontext()
    with registry, connect(service.path, True) as db:
        service.ctx.require('activity.manage', db=db)
        if db.execute('SELECT 1 FROM venue_deletions WHERE venue_id=?', (venue_id,)).fetchone():
            return {'id': venue_id, 'deleted': True}
        bookings = db.execute("""SELECT COUNT(*) FROM registrations r JOIN sessions s ON s.id=r.session_id
            WHERE s.venue_id=? AND r.status='active' AND
            (s.date>? OR (s.date=? AND s.end>?))""",
            (venue_id, at.date().isoformat(), at.date().isoformat(), at.strftime('%H:%M'))).fetchone()[0]
        if bookings:
            raise ValueError(f'场地还有 {bookings} 条未结束的报名，请先处理报名后再删除')
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='tour_events'").fetchone():
            event = db.execute("""SELECT title FROM tour_events WHERE venue_id=?
                AND status NOT IN ('completed','archived','cancelled','deleted') ORDER BY id LIMIT 1""", (venue_id,)).fetchone()
            if event:
                raise ValueError(f'场地还有未结束赛事「{event["title"]}」，请先结束或取消赛事')
        occupied = db.execute("""SELECT title FROM venue_reservations WHERE venue_id=? AND status='active'
            AND (date>? OR (date=? AND end>?)) ORDER BY date,start LIMIT 1""",
            (venue_id, at.date().isoformat(), at.date().isoformat(), at.strftime('%H:%M'))).fetchone()
        if occupied:
            raise ValueError(f'场地仍被「{occupied["title"]}」占用，请先释放占用')
        names = _bound_bots(service, venue_id)
        if names:
            listed = '、'.join(names[:3]) + ('等' if len(names) > 3 else '')
            raise ValueError(f'请先在机器人设置中移除此场地或相关场次：{listed}')
        db.execute('INSERT INTO venue_deletions(venue_id,deleted_at,deleted_by) VALUES(?,?,?)',
                   (venue_id, stamp(at), service.ctx.actor))
        db.execute('UPDATE venues SET active=0 WHERE id=?', (venue_id,))
        audit(db, service.ctx.actor, 'venue.delete', {'venue_id': venue_id, 'name': venue['name']})
    return {'id': venue_id, 'deleted': True}
