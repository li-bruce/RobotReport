"""Club boundaries are exercised through real ASGI responses and persisted data."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.clubs import owned
from app.db import TZ, connect
from app.env_settings import LocalEnv
from app.main import create_app
from app.members import Members
from app.password_auth import PasswordAuth
from app.security import Platform
from app.service import Service
from app.tournaments import Tournaments

OLD = 'synthetic-default-password-123'
PLATFORM = 'synthetic-platform-password-456'
CLUB = 'synthetic-club-password-789'
TOKEN = 'synthetic-club-bootstrap-token-32-characters'


@pytest.fixture
def hub(tmp_path, monkeypatch):
    # Existing PasswordAuth tests retain production iterations. This fixture
    # tests isolation/lifecycle rather than repeating the password work factor.
    monkeypatch.setattr(PasswordAuth, 'ITERATIONS', 1000)
    clock = lambda: datetime(2026, 11, 17, 12, tzinfo=TZ)
    settings = LocalEnv(process={'ROBORT_PUBLIC_BASE_URL': 'https://example.test', 'ROBORT_LIVE_SEND': '0'})
    app = create_app(tmp_path, TOKEN, start_scheduler=False, live=False, clock=clock, _settings=settings)
    app.state.passwords.set_initial(OLD)
    with TestClient(app) as client:
        r = client.post('/platform/auth/login', json={'password': OLD})
        assert r.status_code == 200 and r.json()['password_setup']
        h = {'X-CSRF-Token': r.json()['csrf_token']}
        assert client.post('/platform/auth/password', json={'current_password': OLD, 'new_password': PLATFORM}, headers=h).status_code == 200
        r = client.post('/platform/auth/login', json={'password': PLATFORM})
        h = {'X-CSRF-Token': r.json()['csrf_token']}
        yield app, client, h


def new_club(hub, **extra):
    app, client, headers = hub
    r = client.post('/platform/api/clubs', json={'name': '测试俱乐部', 'password': CLUB, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    club = r.json()
    return club, club['admin_url'][:-6], app.state.club_hub.app_for(club['id'])


def login(client, prefix='', password=CLUB):
    r = client.post(prefix + '/auth/login', json={'password': password}, headers={'Origin': 'http://testserver'})
    assert r.status_code == 200, r.text
    return {'X-CSRF-Token': r.json()['csrf_token']}


def seed(app, name='小林', user='member-one'):
    ctx = app.state.platform.workspace_context(actor='test-admin', is_admin=True, source='system')
    people = Members(ctx)
    people.touch(name, user, source='admin')
    people.review(user, 'approved')
    return ctx


def test_default_migration_preserves_ids_password_and_old_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(PasswordAuth, 'ITERATIONS', 1000)
    platform = Platform(tmp_path, TOKEN)
    admin = platform.authenticate(TOKEN)
    bot = platform.create(admin, {'name': '原机器人', 'chat_id': 'old-group'})
    auth = PasswordAuth(platform); auth.set_initial(OLD)
    ctx = platform.workspace_context(is_admin=True)
    people = Members(ctx); people.touch('历史会员', 'old-member', source='admin'); people.review('old-member', 'approved')
    with connect(ctx.db_path) as db:
        before = [tuple(r) for r in db.execute('SELECT * FROM member_records')]
    app = create_app(tmp_path, start_scheduler=False, live=False)
    with TestClient(app) as client:
        login(client, password=OLD)
        assert client.get('/api/bots').json()['bots'][0]['id'] == bot['id']
        assert client.get('/api/members').json()[0]['name'] == '历史会员'
    with connect(ctx.db_path) as db:
        assert before == [tuple(r) for r in db.execute('SELECT * FROM member_records')]
    assert app.state.club_hub.directory.get('default')['sport_ids'] == ['badminton']


def test_platform_bootstrap_requires_separate_password(tmp_path, monkeypatch):
    monkeypatch.setattr(PasswordAuth, 'ITERATIONS', 1000)
    app = create_app(tmp_path, start_scheduler=False, live=False)
    app.state.passwords.set_initial(OLD)
    with TestClient(app) as client:
        r = client.post('/platform/auth/login', json={'password': OLD})
        assert r.json()['password_setup'] is True
        headers = {'X-CSRF-Token': r.json()['csrf_token']}
        assert client.get('/platform/api/clubs').status_code == 403
        assert client.post('/platform/auth/password', json={'current_password': OLD, 'new_password': OLD}, headers=headers).status_code == 400
        assert client.post('/platform/auth/password', json={'current_password': OLD, 'new_password': PLATFORM}, headers=headers).status_code == 200
        assert client.get('/platform/auth/session').status_code == 403
        login(client, password=OLD)
        assert client.get('/api/workspace').status_code == 200


def test_initial_platform_env_password_does_not_copy_club_password(tmp_path, monkeypatch):
    monkeypatch.setattr(PasswordAuth, 'ITERATIONS', 1000)
    settings = LocalEnv(process={'ROBORT_PLATFORM_ADMIN_PASSWORD': PLATFORM})
    app = create_app(tmp_path, start_scheduler=False, live=False, _settings=settings)
    app.state.passwords.set_initial(OLD)
    with TestClient(app) as client:
        assert not client.post('/platform/auth/login', json={'password': PLATFORM}).json()['password_setup']
        assert client.post('/platform/auth/login', json={'password': OLD}).status_code == 403


def test_club_login_and_data_are_independent(hub):
    root, client, _ = hub
    club, prefix, child = new_club(hub)
    seed(root, '甲俱乐部会员')
    seed(child, '乙俱乐部会员')
    assert child.state.platform.root != root.state.platform.root
    assert child.state.passwords.path != root.state.passwords.path
    assert client.get(prefix + '/api/members').status_code == 401
    h = login(client, prefix)
    assert client.get('/api/members').status_code == 401
    assert [m['name'] for m in client.get(prefix + '/api/members').json()] == ['乙俱乐部会员']
    login(client, password=OLD)
    assert [m['name'] for m in client.get('/api/members').json()] == ['甲俱乐部会员']
    assert client.get(prefix + '/api/workspace').json()['name'] == club['name']
    r = client.patch(prefix + '/api/config', json={'theme': {'accent': '#123456'}}, headers=h)
    assert r.status_code == 200, r.text
    assert client.get('/api/config').json()['theme']['accent'] != '#123456'


@pytest.mark.parametrize('route', ['/api/members', '/api/tournaments', '/api/venues', '/api/roles', '/api/config', '/api/media', '/api/member-groups', '/api/audit'])
def test_default_password_cookie_does_not_authorize_other_club(hub, route):
    _, client, _ = hub
    _, prefix, _ = new_club(hub)
    login(client, password=OLD)
    assert client.get(prefix + route).status_code == 401


def test_club_credentials_cannot_manage_platform_or_other_club(hub):
    root, client, _ = hub
    _, prefix, _ = new_club(hub)
    other = TestClient(root)
    h = login(other, prefix)
    assert other.get('/platform/api/clubs').status_code == 403
    assert other.get('/api/workspace').status_code == 401
    assert other.post('/platform/api/clubs', json={'name': '非法俱乐部', 'password': CLUB}, headers=h).status_code == 403
    other.close()


def test_platform_reset_enter_and_restore(hub):
    root, client, h = hub
    club, prefix, child = new_club(hub)
    seed(child)
    assert client.post('/platform/api/clubs/' + club['id'] + '/enter', json={}, headers=h).status_code == 200
    assert client.get(prefix + '/api/members').status_code == 200
    assert client.post('/platform/api/clubs/' + club['id'] + '/password', json={'password': 'synthetic-reset-password'}, headers=h).status_code == 200
    assert client.get(prefix + '/api/members').status_code == 403
    assert client.delete('/platform/api/clubs/' + club['id'], headers=h).status_code == 200
    assert client.get(prefix + '/admin').status_code == 410
    assert club['id'] not in {c['id'] for c in client.get('/clubs/public').json()['clubs']}
    assert client.post('/platform/api/clubs/' + club['id'] + '/restore', json={}, headers=h).status_code == 200
    login(client, prefix, 'synthetic-reset-password')
    assert client.get(prefix + '/api/members').json()[0]['name'] == '小林'


def test_disabling_default_still_allows_platform_and_club_selection(hub):
    root, client, h = hub
    assert client.delete('/platform/api/clubs/default', headers=h).status_code == 200
    assert client.get('/admin').status_code == client.get('/platform').status_code == 200
    assert client.get('/api/workspace').status_code == 410
    assert client.post('/auth/login', json={'password': OLD}).status_code == 410
    assert client.get('/healthz').status_code == 200
    assert client.post('/platform/api/clubs/default/restore', json={}, headers=h).status_code == 200
    login(client, password=OLD)


def test_club_update_requires_version_and_valid_sports(hub):
    _, client, h = hub
    club, _, _ = new_club(hub)
    path = '/platform/api/clubs/' + club['id']
    assert client.patch(path, json={'name': '改名'}, headers=h).status_code == 400
    assert client.patch(path, json={'name': '改名', 'expected_version': club['version'], 'sport_ids': ['unknown']}, headers=h).status_code == 400
    r = client.patch(path, json={'name': '改名', 'expected_version': club['version']}, headers=h)
    assert r.status_code == 200 and r.json()['name'] == '改名'
    assert client.patch(path, json={'name': '重复保存', 'expected_version': club['version']}, headers=h).status_code == 400


@pytest.mark.parametrize('route', ['/platform/api/clubs', '/platform/api/rules', '/platform/api/clubs/default/password'])
def test_platform_csrf_and_origin_are_enforced(hub, route):
    _, client, h = hub
    assert client.post(route, json={}).status_code == 403
    assert client.post(route, json={}, headers=h | {'Origin': 'https://untrusted.test'}).status_code == 403


def test_child_csrf_and_origin_include_path_scope(hub):
    _, client, _ = hub
    _, prefix, _ = new_club(hub)
    h = login(client, prefix)
    assert client.patch(prefix + '/api/config', json={}, headers={'Origin': 'http://testserver'}).status_code == 403
    assert client.patch(prefix + '/api/config', json={}, headers=h | {'Origin': 'https://untrusted.test'}).status_code == 403
    assert client.post(prefix + '/auth/logout', json={}, headers=h | {'Origin': 'http://testserver'}).status_code == 200


def test_same_group_multiple_bots_in_one_club_but_not_other_clubs(hub):
    root, _, _ = hub
    _, _, child = new_club(hub)
    admin = root.state.platform.authenticate(TOKEN)
    root.state.platform.create(admin, {'name': '甲助手', 'chat_id': 'physical-group'})
    root.state.platform.create(admin, {'name': '乙助手', 'chat_id': 'physical-group'})
    from app.security import Principal
    with pytest.raises(PermissionError, match='其他俱乐部'):
        child.state.platform.create(Principal('admin', 'platform_admin', ()), {'name': '越界助手', 'chat_id': 'physical-group'})
    assert child.state.platform.list(Principal('admin', 'platform_admin', ())) == []


def test_group_claim_is_concurrent_and_failed_change_releases_only_its_claim(hub):
    root, _, _ = hub
    _, _, child = new_club(hub)
    roots = [root.state.platform.root, child.state.platform.root]
    def claim(i):
        try:
            with owned(roots[i], 'group', 'race-group'):
                return i
        except PermissionError:
            return None
    with ThreadPoolExecutor(2) as executor:
        assert len([r for r in executor.map(claim, (0, 1)) if r is not None]) == 1
    with pytest.raises(ValueError):
        with owned(roots[0], 'group', 'rolled-back'):
            raise ValueError('invalid connection')
    with owned(roots[1], 'group', 'rolled-back'):
        pass


def test_callback_and_registration_tokens_cannot_cross_club_paths(hub):
    root, client, _ = hub
    _, prefix, child = new_club(hub)
    from app.security import Principal
    from app.registration import create_form
    bot = child.state.platform.create(Principal('admin', 'platform_admin', ()), {'name': '乙助手', 'chat_id': 'child-group'})
    private = json.loads((child.state.platform.root_for(bot['id']) / 'callback.local.json').read_text(encoding='utf-8'))
    path = '/kingsoft/callback/' + bot['id'] + '/' + private['callback_token']
    assert client.get(path).status_code == 200
    assert client.get(prefix + path).status_code == 200
    ctx = child.state.platform.context_for_channel(bot['channels'][0]['id'], 'new-member', False, 'callback')
    link = create_form(ctx)
    assert link.startswith('https://example.test' + prefix + '/register#')
    reference = link.split('#')[1]
    assert client.get('/public/registration/' + reference).status_code in (400, 403)
    assert client.get(prefix + '/public/registration/' + reference).status_code == 200
    login(client, prefix)
    url = client.get(prefix + '/api/bots/' + bot['id'] + '/callback').json()['callback_url']
    assert url == 'https://example.test' + path


def test_platform_assigns_only_local_approved_members(hub):
    root, client, h = hub
    club, _, child = new_club(hub)
    seed(root, '另一俱乐部会员', 'foreign')
    ctx = seed(child, '本地会员', 'local')
    base = '/platform/api/clubs/' + club['id']
    assert client.put(base + '/admins', json={'user_ids': ['local', 'foreign']}, headers=h).status_code == 400
    assert Members(ctx).get('local')['roles'] == []
    assert client.put(base + '/admins', json={'user_ids': ['local']}, headers=h).status_code == 200
    assert Members(ctx).get('local')['roles'] == ['club_admin']
    assert client.put(base + '/admins', json={'user_ids': []}, headers=h).status_code == 200
    assert Members(ctx).get('local')['roles'] == []


def test_recreate_app_keeps_clubs_credentials_and_ownership(tmp_path, monkeypatch):
    monkeypatch.setattr(PasswordAuth, 'ITERATIONS', 1000)
    settings = LocalEnv(process={'ROBORT_PLATFORM_ADMIN_PASSWORD': PLATFORM, 'ROBORT_LIVE_SEND': '0'})
    root = create_app(tmp_path, TOKEN, start_scheduler=False, live=False, _settings=settings)
    root.state.passwords.set_initial(OLD)
    with TestClient(root) as client:
        response = client.post('/platform/auth/login', json={'password': PLATFORM})
        assert response.status_code == 200
        headers = {'X-CSRF-Token': response.json()['csrf_token']}
        club, prefix, child = new_club((root, client, headers))
        seed(child)
    # A restart ends the old lifespan first. Two simultaneously running roots
    # correctly fail the installation lease instead of sharing job queues.
    rebuilt = create_app(root.state.platform.root, start_scheduler=False, live=False)
    with TestClient(rebuilt) as another:
        assert another.post('/platform/auth/login', json={'password': PLATFORM}).status_code == 200
        login(another, prefix)
        assert another.get(prefix + '/api/members').json()[0]['name'] == '小林'
        assert rebuilt.state.club_hub.directory.get(club['id'])['status'] == 'active'


def test_club_directory_and_private_env_are_not_static(hub):
    _, client, _ = hub
    club, prefix, child = new_club(hub)
    login(client, prefix)
    for path in ('/clubs.sqlite3', '/.env.local', '/registry.sqlite3', '/clubs/' + club['id'] + '/.env.local'):
        assert client.get(prefix + path).status_code == 404
    assert child.state.platform.root.joinpath('.env.local').exists()
    assert child.state.live is False
    assert not child.state.platform.workspace_root.samefile(hub[0].state.platform.workspace_root)


@pytest.mark.parametrize('path', ['/c/%2e%2e/api/members', '/c/not-a-club/api/members', '/c/' + 'a' * 32 + '/api/members'])
def test_unknown_clubs_do_not_fall_back_to_default(hub, path):
    _, client, _ = hub
    login(client, password=OLD)
    assert client.get(path).status_code == 404


def test_sport_rules_are_shared_and_history_is_versioned(hub):
    root, client, h = hub
    _, p1, a1 = new_club(hub, sport_ids=['air_volleyball'], default_sport='air_volleyball')
    _, p2, a2 = new_club(hub, sport_ids=['air_volleyball'], default_sport='air_volleyball')
    login(client, p1); login(client, p2)
    rules = client.get(p1 + '/api/sport-rules').json()['rules']
    rule = next(r for r in rules if r['sport_id'] == 'air_volleyball')
    changed = {k: rule[k] for k in ('id', 'name', 'sport_id', 'settings')}
    changed['settings'] = changed['settings'] | {'points': 19}
    changed['expected_version'] = rule['version']
    assert client.post('/platform/api/rules', json=changed, headers=h).status_code == 200
    for prefix in (p1, p2):
        item = next(r for r in client.get(prefix + '/api/sport-rules').json()['rules'] if r['id'] == rule['id'])
        assert item['version'] == 2 and item['settings']['points'] == 19
    assert root.state.club_hub.directory.rules.get(rule['id'], 1)['settings']['points'] == 21
    assert client.post(p1 + '/platform/api/rules', json=changed, headers=h).status_code == 404


def test_team_daily_planning_draw_scores_and_rule_snapshot(hub):
    root, client, h = hub
    club, prefix, child = new_club(hub, sport_ids=['air_volleyball'], default_sport='air_volleyball')
    ctx = seed(child)
    for i in range(1, 10):
        seed(child, f'队员{i}', f'player-{i}')
    service = Service(ctx, child.state.club_hub.clock if hasattr(child.state, 'club_hub') else root.state.club_hub.clock)
    service.update_config({'capacity': 20})
    session = service.sessions('2026-11-17')[0]
    for user in ['member-one'] + [f'player-{i}' for i in range(1, 10)]:
        service.enroll(user, Members(ctx).get(user)['name'], session_id=session['id'], day='2026-11-17')
    events = Tournaments(ctx, root.state.club_hub.clock)
    options = {'discipline': 'teams', 'sport_id': 'air_volleyball', 'rule_id': 'air_volleyball_club', 'team_size': 5}
    event = events.create({'kind': 'daily', 'format': 'team_round_robin', 'title': '气排球练习赛', 'date': '2026-11-17', 'venue_id': 1, 'session_id': session['id'], 'options': options})
    assert len(event['matches']) == 1
    assert len(event['matches'][0]['side_a']['members']) == 5
    snapshot = event['options']['rule_snapshot']
    assert snapshot['sport_id'] == 'air_volleyball' and snapshot['version'] == 1
    from app.competitions import TournamentService
    assert TournamentService._validate_scores([[21, 15], [16, 21], [15, 12]], event['options']) == 0
    with pytest.raises(ValueError):
        TournamentService._validate_scores([[21, 15], [16, 21], [14, 12]], event['options'])
    from app.sport_rules import prepare
    with pytest.raises(ValueError):
        prepare(child.state.platform.root, {'format': 'five_team', 'options': options})
    login(client, prefix)
    formats = client.get(prefix + '/api/formats?participant_count=10').json()
    assert {f['id'] for f in formats} == {'team_round_robin', 'team_knockout'}
    assert all(f['available'] for f in formats)
    with pytest.raises(ValueError, match='快照'):
        prepare(child.state.platform.root, {'options': {'rule_snapshot': snapshot}})


@pytest.mark.parametrize('team_size,count,available', [(5, 9, False), (5, 10, True), (5, 11, False), (3, 12, True), (1, 2, True)])
def test_team_formats_respect_whole_teams(team_size, count, available):
    from app.formats import metadata
    rows = metadata('teams', count, {'team_size': team_size})
    assert all(r['available'] == available for r in rows)


@pytest.mark.parametrize('format_id', ['team_round_robin', 'team_knockout'])
@pytest.mark.parametrize('team_size', [1, 3, 5])
def test_generic_tournaments_finish_with_a_champion(tmp_path, format_id, team_size):
    from app.competitions import TournamentService
    engine = TournamentService(tmp_path / 'event.sqlite3')
    players = [{'id': str(i), 'user_id': str(i), 'name': f'队员{i}', 'gender': 'unknown', 'level': i % 9 + 1} for i in range(team_size * 3)]
    event = engine.create({'kind': 'daily', 'format': format_id, 'participants': players, 'chat_id': 'test-club', 'venue_id': 1,
                          'options': {'discipline': 'teams', 'team_size': team_size}}, 'organizer', True)
    event = engine.transition(event['id'], 'start', 'organizer', True)
    for _ in range(30):
        ready = next((m for m in event['matches'] if m['status'] == 'ready'), None)
        if ready is None:
            break
        event = engine.score(event['id'], ready['id'], [[21, 15]], 'organizer', True)
    assert event['status'] == 'completed' and event['champion']
    assert len(event['champion'][0]['members']) == team_size


def test_member_web_session_cookie_is_club_scoped(hub):
    root, client, _ = hub
    _, prefix, child = new_club(hub)
    seed(child)
    from app.security import Principal
    from app.enrollment_portal import EnrollmentPortal
    bot = child.state.platform.create(Principal('admin', 'platform_admin', ()), {'name': '报名助手', 'chat_id': 'portal-group'})
    ctx = child.state.platform.context_for_channel(bot['channels'][0]['id'], 'member-one', False, 'callback')
    link = EnrollmentPortal(child.state.platform, root.state.club_hub.clock).link(ctx)
    token = link.split('#', 1)[1]
    assert prefix + '/enroll#' in link
    assert client.post('/member/exchange', json={'token': token}).status_code == 403
    response = client.post(prefix + '/member/exchange', json={'token': token}, headers={'Origin': 'http://testserver'})
    assert response.status_code == 200, response.text
    assert 'Path=' + prefix + '/member' in response.headers['set-cookie']
    assert client.get(prefix + '/member/session').status_code == 200
    assert client.get('/member/session').status_code == 403


def test_schedulers_follow_club_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(PasswordAuth, 'ITERATIONS', 1000)
    from app.scheduler import Scheduler
    started, stopped = set(), set()
    async def run(self):
        key = str(self.platform.root)
        started.add(key)
        try:
            await asyncio.Event().wait()
        finally:
            stopped.add(key)
    monkeypatch.setattr(Scheduler, 'run', run)
    app = create_app(tmp_path, start_scheduler=True, live=False,
                     _settings=LocalEnv(process={'ROBORT_PLATFORM_ADMIN_PASSWORD': PLATFORM}))
    with TestClient(app) as client:
        r = client.post('/platform/auth/login', json={'password': PLATFORM})
        h = {'X-CSRF-Token': r.json()['csrf_token']}
        club = client.post('/platform/api/clubs', json={'name': '定时任务俱乐部', 'password': CLUB}, headers=h).json()
        child_root = str(app.state.club_hub.directory.root_for(club['id']))
        assert {str(tmp_path), child_root} <= started
        assert client.delete('/platform/api/clubs/' + club['id'], headers=h).status_code == 200
        assert child_root in stopped
        assert str(tmp_path) not in stopped
    assert str(tmp_path) in stopped


def test_ai_catalog_uses_club_sport_instead_of_all_global_formats(hub):
    root, client, _ = hub
    _, _, child = new_club(hub, sport_ids=['air_volleyball'], default_sport='air_volleyball')
    seed(child)
    from app.security import Principal
    from app.commands import Commands
    from app import ai
    bot = child.state.platform.create(Principal('admin', 'platform_admin', ()), {'name': '组队助手', 'chat_id': 'ai-teams-group', 'capabilities': ['daily_events', 'ai', 'enrollment']})
    ctx = child.state.platform.context_for_channel(bot['channels'][0]['id'], 'member-one', False, 'callback')
    context = Commands(ctx, root.state.club_hub.clock).ai_context(1)
    trusted = ai._trusted_context(context)
    assert set(trusted['formats']) == {'team_round_robin', 'team_knockout'}
    assert 'five_team' not in trusted['formats']


def test_administrator_batch_rolls_back_roles_and_notifications(hub, monkeypatch):
    _, _, _ = hub
    _, _, child = new_club(hub)
    ctx = seed(child, user='one')
    seed(child, user='two')
    from app.people import People
    import app.identity_notifications as notices
    original = notices.record_identity_change
    calls = []
    def fail_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError('simulated transaction failure')
        return original(*args, **kwargs)
    monkeypatch.setattr(notices, 'record_identity_change', fail_second)
    with pytest.raises(ValueError):
        People(ctx).set_administrators(['one', 'two'])
    assert Members(ctx).get('one')['roles'] == Members(ctx).get('two')['roles'] == []


@pytest.mark.parametrize('suffix,target', [('', '/admin'), ('/', '/admin'), ('/admin/', '/admin'),
                                          ('/guide/member/', '/guide/member'), ('/auth/session/', '/auth/session')])
def test_child_redirects_keep_the_club_namespace(hub, suffix, target):
    root, client, _ = hub
    _, prefix, _ = new_club(hub)
    response = client.get(prefix + suffix, follow_redirects=False)
    assert response.status_code in (301, 302, 307, 308)
    from urllib.parse import urlsplit
    assert urlsplit(response.headers['location']).path == prefix + target
    if target == '/admin':
        assert urlsplit(str(client.get(prefix + suffix).url)).path == prefix + '/admin'
