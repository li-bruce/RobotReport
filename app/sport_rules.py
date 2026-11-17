"""Shared, versioned sport presets. Scheduling code is always allowlisted."""
import json
import re
import uuid
from .db import connect, dumps, stamp

SPORTS = [('badminton', '羽毛球'), ('air_volleyball', '气排球'),
          ('table_tennis', '乒乓球'), ('basketball', '篮球'), ('fitness', '健身'), ('other', '其他活动')]
BADMINTON = ['round_robin', 'five_rotation', 'five_team', 'single_elimination',
             'double_elimination', 'group_knockout', 'doubles_rotation', 'match_sequence']
TEAM_FORMATS = ['team_round_robin', 'team_knockout']


class RuleCatalog:
    def __init__(self, path):
        self.path = path
        with connect(path) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS sports(id TEXT PRIMARY KEY,name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sport_rules(
                    id TEXT NOT NULL,version INTEGER NOT NULL,sport_id TEXT NOT NULL REFERENCES sports(id),
                    name TEXT NOT NULL,settings TEXT NOT NULL,active INTEGER NOT NULL,created_at TEXT NOT NULL,
                    PRIMARY KEY(id,version));
            ''')
        with connect(path, True) as db:
            for key, name in SPORTS:
                db.execute('INSERT OR IGNORE INTO sports VALUES(?,?)', (key, name))
            presets = [
                ('badminton_standard', 'badminton', '羽毛球 · 常用赛制', {'formats': BADMINTON, 'discipline': 'doubles', 'team_size': 2, 'points': 21, 'cap': 30, 'win_by': 2, 'best_of': 1}),
                ('air_volleyball_club', 'air_volleyball', '气排球 · 五人队练习赛', {'formats': TEAM_FORMATS, 'discipline': 'teams', 'team_size': 5, 'points': 21, 'cap': 30, 'win_by': 2, 'best_of': 3, 'deciding_points': 15, 'deciding_cap': 30}),
                ('generic_teams', 'other', '通用组队 · 胜负记分', {'formats': TEAM_FORMATS, 'discipline': 'teams', 'team_size': 2, 'points': 21, 'cap': 30, 'win_by': 2, 'best_of': 1}),
            ]
            for key, sport, name, settings in presets:
                db.execute('INSERT OR IGNORE INTO sport_rules VALUES(?,1,?,?,?,1,?)', (key, sport, name, dumps(settings), stamp()))

    def sports(self):
        with connect(self.path) as db:
            return [dict(r) for r in db.execute('SELECT * FROM sports ORDER BY rowid')]

    def list(self, sport_ids=None, history=False):
        with connect(self.path) as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM sport_rules r WHERE ' +
                    ('1=1' if history else 'version=(SELECT MAX(version) FROM sport_rules WHERE id=r.id) AND active=1') + ' ORDER BY sport_id,name,version')]
        for row in rows:
            row['settings'] = json.loads(row['settings'])
        return [r for r in rows if sport_ids is None or r['sport_id'] in sport_ids or r['sport_id'] == 'other']

    def get(self, key, version=None):
        rows = [r for r in self.list(history=True) if r['id'] == key and (version is None or r['version'] == version)]
        if not rows:
            raise ValueError('赛事规则不存在')
        return max(rows, key=lambda r: r['version'])

    def save(self, data):
        if not isinstance(data, dict) or set(data) - {'id', 'expected_version', 'sport_id', 'name', 'settings', 'active'}:
            raise ValueError('赛事规则字段无效')
        key, name = data.get('id') or 'rule_' + uuid.uuid4().hex, data.get('name', '')
        if not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9_]{2,60}', key):
            raise ValueError('规则编号仅支持小写字母、数字和下划线')
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError('请填写规则名称（80字以内）')
        if data.get('sport_id') not in {s['id'] for s in self.sports()}:
            raise ValueError('运动分类不存在')
        settings = data.get('settings')
        allowed = {'formats', 'discipline', 'team_size', 'points', 'cap', 'win_by', 'best_of', 'deciding_points', 'deciding_cap'}
        if not isinstance(settings, dict) or set(settings) - allowed or not {'formats','discipline','team_size','points','cap','win_by','best_of'} <= set(settings) or not settings.get('formats'):
            raise ValueError('规则设置无效')
        team = settings.get('discipline') == 'teams'
        formats = settings['formats']
        if not isinstance(formats, list) or any(f not in (TEAM_FORMATS if team else BADMINTON) for f in formats):
            raise ValueError('规则引用了不支持的对战生成方法')
        if not team and data['sport_id'] != 'badminton':
            raise ValueError('其他运动请使用通用组队规则')
        from .competitions import TournamentService
        for f in formats:
            opts = {k: v for k, v in settings.items() if k != 'formats'}
            if f == 'five_team':
                opts.update(team_size=5, points=50, cap=50, win_by=1, best_of=1, relay_segment=10)
            TournamentService._options(f, opts)
        active = data.get('active', True)
        if type(active) is not bool:
            raise ValueError('启用状态无效')
        with connect(self.path, True) as db:
            old = db.execute('SELECT * FROM sport_rules WHERE id=? ORDER BY version DESC LIMIT 1', (key,)).fetchone()
            version = old['version'] if old else 0
            if data.get('expected_version', 0) != version:
                raise ValueError('赛事规则已更新，请刷新后重试')
            if old and old['sport_id'] != data['sport_id']:
                raise ValueError('已有规则不能变更运动分类，请另建规则')
            db.execute('INSERT INTO sport_rules VALUES(?,?,?,?,?,?,?)', (key, version + 1, data['sport_id'], name.strip(), dumps(settings), int(active), stamp()))
        return self.get(key)


def for_club(root):
    from .clubs import binding
    item = binding(root)
    if not item:
        return None, None
    catalog, club_id = item
    return catalog.rules, catalog.get(club_id)


def prepare(root, data):
    """Resolve trusted presets and freeze their full version into a new event."""
    catalog, club = for_club(root)
    data = dict(data)
    options = dict(data.get('options') or {})
    key = options.pop('rule_id', None)
    if 'rule_snapshot' in options:
        raise ValueError('赛事规则快照由系统生成')
    if not catalog:
        if key:
            raise ValueError('赛事规则目录尚未初始化')
        return data
    sport = options.pop('sport_id', club['default_sport'])
    if sport not in club['sport_ids']:
        raise ValueError('当前俱乐部未开展这项运动')
    choices = catalog.list([sport])
    rule = catalog.get(key) if key else next((r for r in choices if r['sport_id'] == sport), next((r for r in choices if r['sport_id'] == 'other'), None))
    if rule is None or not rule['active'] or rule['sport_id'] not in (sport, 'other'):
        raise ValueError('请选择这项运动可用的赛事规则')
    settings = rule['settings']
    format_id = data.get('format', 'round_robin')
    if format_id not in settings['formats']:
        raise ValueError('此规则不支持所选赛制，请选择相应运动的对战方法')
    # Existing badminton options remain customizable, including legacy five-team
    # rules. Other sports inherit their selected team's configuration.
    defaults = {k: v for k, v in settings.items() if k != 'formats' and (sport != 'badminton' or settings['discipline'] == 'teams' or k != 'team_size')} if sport != 'badminton' or key else {}
    options = defaults | options
    if format_id == 'five_team':
        options = {k: v for k, v in options.items() if k not in ('team_size', 'points', 'cap', 'win_by', 'best_of')} | {k: v for k, v in (data.get('options') or {}).items() if k in ('team_size', 'points', 'cap', 'win_by', 'best_of')}
    options['sport_id'] = sport
    options['rule_snapshot'] = {k: rule[k] for k in ('id', 'version', 'name', 'sport_id', 'settings')}
    data['options'] = options
    return data


def selection(root, discipline, options=None):
    catalog, club = for_club(root)
    options = dict(options or {})
    if not catalog:
        return discipline, options, None
    sport = options.get('sport_id', club['default_sport'])
    if sport not in club['sport_ids']:
        raise ValueError('当前俱乐部未开展这项运动')
    choices = catalog.list([sport])
    rule = catalog.get(options['rule_id']) if options.get('rule_id') else next((r for r in choices if r['sport_id'] == sport), next((r for r in choices if r['sport_id'] == 'other'), None))
    if not rule:
        return discipline, options, set()
    if not rule['active'] or rule['sport_id'] not in (sport, 'other'):
        raise ValueError('这项运动暂无可用赛事规则')
    if sport != 'badminton' or rule['settings']['discipline'] == 'teams':
        discipline = 'teams'
        options = {k: v for k, v in rule['settings'].items() if k != 'formats'} | options
        options['discipline'] = 'teams'
        options['doubles_category'] = 'open'
    return discipline, options, set(rule['settings']['formats'])
