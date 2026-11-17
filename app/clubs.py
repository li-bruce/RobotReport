"""Platform directory. Club business databases remain independent and private."""
from contextlib import contextmanager
from pathlib import Path
import json
import re
import threading
import uuid

from .db import connect, dumps, stamp

_bindings = {}
_guard = threading.RLock()


def binding(root):
    return _bindings.get(str(Path(root).resolve())) if root else None


def club_info(root):
    item = binding(root)
    return item[0].get(item[1]) if item else {'id': 'default', 'name': '聚场管理后台', 'sport_ids': ['badminton'], 'default_sport': 'badminton'}


@contextmanager
def owned(root, kind, resource):
    """Reserve physical identities across clubs before committing a local change.

    Claims survive disconnects and club archival: historical callbacks must never
    silently switch clubs. A failed mutation releases only its new reservation.
    """
    item = binding(root)
    if not item or not resource:
        yield
        return
    catalog, club_id = item
    with _guard:
        with connect(catalog.path, True) as db:
            row = db.execute('SELECT club_id FROM ownership WHERE kind=? AND resource=?', (kind, str(resource))).fetchone()
            if row and row['club_id'] != club_id:
                raise PermissionError('这个机器人或群已归属其他俱乐部，请联系平台管理员')
            fresh = row is None
            if fresh:
                db.execute('INSERT INTO ownership VALUES(?,?,?)', (kind, str(resource), club_id))
        try:
            yield
        except BaseException:
            if fresh:
                with connect(catalog.path, True) as db:
                    db.execute('DELETE FROM ownership WHERE kind=? AND resource=? AND club_id=?', (kind, str(resource), club_id))
            raise


class ClubDirectory:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.path = self.root / 'clubs.sqlite3'
        with connect(self.path) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS clubs(
                    id TEXT PRIMARY KEY,name TEXT NOT NULL,status TEXT NOT NULL,
                    sport_ids TEXT NOT NULL,default_sport TEXT NOT NULL,
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS ownership(
                    kind TEXT NOT NULL,resource TEXT NOT NULL,club_id TEXT NOT NULL REFERENCES clubs(id),
                    PRIMARY KEY(kind,resource));
                CREATE TABLE IF NOT EXISTS platform_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS platform_audit(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,action TEXT NOT NULL,club_id TEXT NOT NULL,
                    detail TEXT NOT NULL,created_at TEXT NOT NULL);
            ''')
        with connect(self.path, True) as db:
            at = stamp()
            db.execute("INSERT OR IGNORE INTO clubs VALUES('default','羽毛球俱乐部','active',?,'badminton',?,?,1)", (dumps(['badminton']), at, at))
        from .sport_rules import RuleCatalog
        self.rules = RuleCatalog(self.path)

    def bind(self, root, club_id):
        with _guard:
            _bindings[str(Path(root).resolve())] = (self, club_id)

    def root_for(self, club_id):
        self.get(club_id)
        return self.root if club_id == 'default' else self.root / 'clubs' / club_id

    @staticmethod
    def prefix(club_id):
        return '' if club_id == 'default' else '/c/' + club_id

    def owner(self, kind, resource):
        with connect(self.path) as db:
            row = db.execute('SELECT club_id FROM ownership WHERE kind=? AND resource=?', (kind, resource)).fetchone()
        return row['club_id'] if row else None

    @classmethod
    def public(cls, row):
        result = dict(row)
        result['sport_ids'] = json.loads(result['sport_ids'])
        result['admin_url'] = cls.prefix(result['id']) + '/admin'
        return result

    def get(self, club_id):
        if not isinstance(club_id, str) or not re.fullmatch(r'default|[a-f0-9]{32}', club_id):
            raise ValueError('俱乐部不存在')
        with connect(self.path) as db:
            row = db.execute('SELECT * FROM clubs WHERE id=?', (club_id,)).fetchone()
        if row is None:
            raise ValueError('俱乐部不存在')
        return self.public(row)

    def list(self, active_only=False):
        with connect(self.path) as db:
            return [self.public(r) for r in db.execute('SELECT * FROM clubs' + (" WHERE status='active'" if active_only else '') + ' ORDER BY created_at,id')]

    def _data(self, data, old=None):
        if not isinstance(data, dict) or set(data) - {'name', 'sport_ids', 'default_sport', 'password', 'expected_version'}:
            raise ValueError('俱乐部设置字段无效')
        name = data.get('name', (old or {}).get('name', ''))
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 for c in name):
            raise ValueError('俱乐部名称限1–80字')
        sports = data.get('sport_ids', (old or {}).get('sport_ids', ['badminton']))
        if not isinstance(sports, list) or not sports or len(sports) > 30 or any(not isinstance(s, str) for s in sports):
            raise ValueError('请选择俱乐部开展的运动')
        known = {s['id'] for s in self.rules.sports()}
        if not set(sports) <= known:
            raise ValueError('运动分类不存在')
        default = data.get('default_sport', (old or {}).get('default_sport', sports[0]))
        if default not in sports:
            raise ValueError('主要运动须属于已选运动')
        return name.strip(), list(dict.fromkeys(sports)), default

    def create(self, data):
        name, sports, default = self._data(data)
        club_id = uuid.uuid4().hex
        at = stamp()
        with connect(self.path, True) as db:
            db.execute('INSERT INTO clubs VALUES(?,?,?,?,?,?,?,1)', (club_id, name, 'provisioning', dumps(sports), default, at, at))
            self.audit(db, 'club.create', club_id, {'name': name})
        return self.get(club_id)

    def update(self, club_id, data):
        old = self.get(club_id)
        name, sports, default = self._data(data, old)
        with connect(self.path, True) as db:
            result = db.execute('UPDATE clubs SET name=?,sport_ids=?,default_sport=?,updated_at=?,version=version+1 WHERE id=? AND version=?',
                                (name, dumps(sports), default, stamp(), club_id, data.get('expected_version', -1)))
            if not result.rowcount:
                raise ValueError('俱乐部已被修改，请刷新后重试')
            self.audit(db, 'club.update', club_id, {'name': name})
        return self.get(club_id)

    def status(self, club_id, status):
        if status not in ('active', 'archived', 'failed'):
            raise ValueError('俱乐部状态无效')
        with connect(self.path, True) as db:
            db.execute('UPDATE clubs SET status=?,updated_at=?,version=version+1 WHERE id=?', (status, stamp(), club_id))
            self.audit(db, 'club.' + status, club_id, {})
        return self.get(club_id)

    @staticmethod
    def audit(db, action, club_id, detail):
        db.execute('INSERT INTO platform_audit(action,club_id,detail,created_at) VALUES(?,?,?,?)', (action, club_id, dumps(detail), stamp()))

    def seed_ownership(self, platform, club_id):
        self.bind(platform.root, club_id)
        with connect(platform.path) as db:
            bots = [r[0] for r in db.execute('SELECT id FROM bots')]
            webhooks = [r[0] for r in db.execute("SELECT DISTINCT webhook_url FROM bot_channels WHERE webhook_url<>''")]
            chats = [r[0] for r in db.execute("SELECT DISTINCT chat_id FROM bot_channels WHERE chat_id<>''")]
        from .security import digest
        for kind, values in (('bot', bots), ('group', chats), ('webhook', [digest(w) for w in webhooks])):
            for value in values:
                with owned(platform.root, kind, value):
                    pass
