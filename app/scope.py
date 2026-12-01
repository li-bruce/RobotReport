"""Stable activity identities and additive historical snapshots."""
import json
import hashlib
from dataclasses import replace
from .db import connect, dumps, stamp
from .bot_capabilities import normalize_capabilities


def intersect(left, right):
    """Intersect optional allowlists while retaining the order of ``left``.

    ``None`` means unrestricted; an empty iterable means no permitted values.
    Return a tuple, or ``None`` when both inputs are unrestricted.
    """
    if left is None:
        return None if right is None else tuple(right)
    if right is None:
        return tuple(left)
    return tuple(v for v in left if v in right)


def refresh_context(ctx):
    """Reload a trusted bot context's current business scope and channel binding.

    Args:
        ctx: Server-authenticated ``BotContext``; never construct it from request
            fields. Workspace contexts already represent backend authority.

    Returns:
        An immutable replacement with current venues, stable slot keys, command
        capabilities, feedback permissions and reserve policies.

    Raises:
        PermissionError: The bot/channel was disabled, archived or rebound.

    Reads registry and business data only. Membership and role authorization are
    checked separately by the domain operation at execution time.
    """
    if not ctx.platform_root or ctx.id == 'workspace':
        return ctx
    with connect(ctx.platform_root / 'registry.sqlite3') as db:
        bot = db.execute('SELECT * FROM bots WHERE id=?', (ctx.id,)).fetchone()
        if not bot or not bot['active']:
            raise PermissionError('机器人已停用')
        bot_venues = json.loads(bot['venue_ids']) if 'venue_ids' in bot.keys() else None
        bot_slots = json.loads(bot['slot_keys']) if 'slot_keys' in bot.keys() else None
        capabilities = normalize_capabilities(json.loads(bot['capabilities']) if 'capabilities' in bot.keys() else None)
        channel = db.execute('SELECT * FROM bot_channels WHERE id=?', (ctx.channel_id,)).fetchone() if ctx.channel_id else None
        if ctx.channel_id and (not channel or not channel['active'] or ('archived' in channel.keys() and channel['archived']) or channel['bot_id'] != ctx.id or channel['chat_id'] != ctx.chat_id):
            raise PermissionError('群通道已停用或绑定已变更')
        # Scope belongs to the robot. Old channel scope columns remain historical data.
        venues = None if bot_venues is None else tuple(bot_venues)
        slots = None if bot_slots is None else tuple(bot_slots)
        default = venues[0] if venues else 1
        if venues and default not in venues:
            default = venues[0]
        if slots:
            # A bot serving only a time slot at venue 2 should use that venue
            # for plain "报名", even if the group's old default was venue 1.
            with connect(ctx.db_path) as business:
                slot_venues = {r['venue_id'] for r in business.execute('SELECT id,venue_id FROM slots') if 'slot:'+str(r['id']) in slots}
                for row in business.execute('SELECT * FROM special_dates'):
                    if any(rule['slot_key'] in slots for rule in special_rules(row['venue_id'],row['date'],json.loads(row['slots']))):
                        slot_venues.add(row['venue_id'])
                from .holidays import all_slots as holiday_slots
                for venue in business.execute('SELECT id FROM venues'):
                    if any(rule['slot_key'] in slots for rule in holiday_slots(business,venue[0])):
                        slot_venues.add(venue[0])
            candidates = sorted(v for v in slot_venues if venues is None or v in venues)
            if candidates and default not in candidates:
                default = candidates[0]
        return replace(ctx, venue_ids=venues or (), venue_restricted=venues is not None, slot_keys=slots,
                       allow_external_substitute=bool(bot['allow_external_substitute']) if 'allow_external_substitute' in bot.keys() else False,
                       external_slot_keys=tuple(json.loads(bot['external_slot_keys'])) if 'external_slot_keys' in bot.keys() else (),
                       external_auto_promote=bool(bot['external_auto_promote']) if 'external_auto_promote' in bot.keys() else True,
                       external_promote_minutes=bot['external_promote_minutes'] if 'external_promote_minutes' in bot.keys() else 30,
                       default_venue_id=default, capabilities=capabilities, bot_name=bot['name'],
                       notification_types=(tuple(json.loads(bot['notification_types'])) if bot['notification_types']!='null' else None) if 'notification_types' in bot.keys() else None,
                       capability_rules=tuple(json.loads(bot['capability_rules'])) if 'capability_rules' in bot.keys() else (),
                       receive_commands=bool(channel['receive_commands']) if channel else ctx.receive_commands,
                       daily_notifications=bool(channel['daily_notifications']) if channel else ctx.daily_notifications)


def snapshot(session):
    """Copy available historical identity/time fields from a row or mapping.

    The returned plain dictionary is safe to serialize with a registration. Later
    venue or schedule edits must not overwrite that registration's frozen values.
    """
    return {k: session[k] for k in ('id','venue_id','venue_name','date','name','start','end','slot_key') if k in session.keys()}


def slot_locations(path):
    """Resolve stable weekly, special-date and holiday slot keys to venues."""
    return {key:item['venue_id'] for key,item in slot_catalog(path).items()}


def slot_catalog(path):
    """Return stable slot-key metadata from weekly, date-specific and holiday rules.

    ``path`` is one club's business database. Historical session metadata fills
    missing keys only, so discontinued slots remain understandable in old records.
    This catalog is descriptive; it does not authorize booking a slot.
    """
    with connect(path) as db:
        result = {'slot:'+str(r['id']): json.loads(r['definition']) | {'venue_id':r['venue_id']} for r in db.execute('SELECT * FROM slots')}
        for row in db.execute('SELECT * FROM special_dates'):
            result.update({s['slot_key']: s | {'venue_id':row['venue_id'],'date':row['date']} for s in special_rules(row['venue_id'],row['date'],json.loads(row['slots']))})
        from .holidays import all_slots
        for venue in db.execute('SELECT id FROM venues'):
            result.update({s['slot_key']: s | {'venue_id':venue[0]} for s in all_slots(db,venue[0])})
        if 'slot_key' in {r['name'] for r in db.execute('PRAGMA table_info(sessions)')}:
            for row in db.execute('SELECT s.* FROM sessions s JOIN (SELECT MAX(id) AS id FROM sessions GROUP BY slot_key) latest ON latest.id=s.id'):
                if row['slot_key']:
                    result.setdefault(row['slot_key'],dict(row))
        return result


def special_rules(venue_id, day, rules):
    """Copy special-date rules, retaining or deterministically deriving slot keys.

    ``venue_id`` and ISO ``day`` identify the schedule; ``rules`` is a sequence of
    rule mappings. The hash is an identity key, not a credential or security hash.
    Inputs are not mutated.
    """
    return [dict(rule, slot_key=rule.get('slot_key') or 'special:' + hashlib.md5(
        dumps([venue_id, day, rule.get('name'), rule.get('start'), rule.get('end')]).encode()).hexdigest()) for rule in rules]


def initialize_scope(path):
    """Add stable slot identities and frozen registration snapshots to legacy data.

    ``path`` is the trusted club business database. The migration owns its write
    transaction, is safe to call again, and uses a distinct legacy key when an old
    session cannot be matched to exactly one rule. It never guesses across venues.
    """
    with connect(path) as check:
        if check.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_changes'").fetchone():
            return
    with connect(path, True) as db:
        session_columns = {r['name'] for r in db.execute('PRAGMA table_info(sessions)')}
        for name, definition in (('slot_key', "TEXT NOT NULL DEFAULT ''"), ('venue_name', "TEXT NOT NULL DEFAULT ''")):
            if name not in session_columns:
                db.execute(f'ALTER TABLE sessions ADD COLUMN {name} {definition}')
        reg_columns = {r['name'] for r in db.execute('PRAGMA table_info(registrations)')}
        if 'session_snapshot' not in reg_columns:
            db.execute("ALTER TABLE registrations ADD COLUMN session_snapshot TEXT NOT NULL DEFAULT '{}'")
        db.execute('''CREATE TABLE IF NOT EXISTS session_changes(
            id INTEGER PRIMARY KEY AUTOINCREMENT,session_id INTEGER NOT NULL,
            before_json TEXT NOT NULL,after_json TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL)''')
        # Recover a stable legacy key only from an unambiguous matching rule.
        rules = [(r['venue_id'], 'slot:' + str(r['id']), json.loads(r['definition'])) for r in db.execute('SELECT * FROM slots')]
        specials = {(r['venue_id'], r['date']):special_rules(r['venue_id'],r['date'],json.loads(r['slots'])) for r in db.execute('SELECT * FROM special_dates')}
        for row in list(db.execute("SELECT * FROM sessions WHERE slot_key='' OR venue_name=''")):
            key = row['slot_key']
            candidates = [(row['venue_id'],r['slot_key'],r) for r in specials[(row['venue_id'],row['date'])]] if (row['venue_id'],row['date']) in specials else rules
            matches = [item[1] for item in candidates if item[0] == row['venue_id'] and all(item[2].get(k) == row[k] for k in ('name','start','end'))]
            if not key:
                key = matches[0] if len(matches) == 1 else 'legacy:' + str(row['id'])
            venue = db.execute('SELECT name FROM venues WHERE id=?', (row['venue_id'],)).fetchone()
            db.execute('UPDATE sessions SET slot_key=?,venue_name=? WHERE id=?', (key, row['venue_name'] or (venue[0] if venue else ''),row['id']))
        for row in list(db.execute("SELECT r.id,s.* FROM registrations r JOIN sessions s ON s.id=r.session_id WHERE r.session_snapshot='{}'")):
            # r.id aliases the registration row; s.id is intentionally read separately.
            session = db.execute('SELECT s.* FROM sessions s JOIN registrations r ON r.session_id=s.id WHERE r.id=?', (row['id'],)).fetchone()
            db.execute('UPDATE registrations SET session_snapshot=? WHERE id=?', (dumps(snapshot(session)),row['id']))
