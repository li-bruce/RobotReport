"""Unscoped robot URLs route by trusted ownership, never by callback payload."""
import json

import pytest

from app import env_settings
from app.db import connect
from app.integrations import callback_origin
from app.security import Principal
from tests.test_clubs import hub, new_club, login


ADMIN = Principal('test-admin', 'platform_admin', ())


def robot(child, **values):
    data = {'name': '测试助手', **values}
    if 'group_id' not in data:
        data.setdefault('chat_id', 'isolated-group')
    bot = child.state.platform.create(ADMIN, data)
    secret = json.loads((child.state.platform.root_for(bot['id']) / 'callback.local.json').read_text())['callback_token']
    return bot, secret


@pytest.mark.parametrize('generic', [False, True])
def test_shared_get_post_and_old_prefixed_urls_use_the_same_club(hub, generic):
    root, client, _ = hub
    _, prefix, child = new_club(hub)
    options = {}
    if generic:
        with env_settings.change(child.state.platform.root, {'ROBORT_WEBHOOK_JSON_ENDPOINTS': 'https://adapter.example.test/messages'}):
            pass
        options['webhook_url'] = 'https://adapter.example.test/messages'
    bot, secret = robot(child, **options)
    path = ('/webhooks/' if generic else '/kingsoft/callback/') + bot['id'] + '/' + secret
    assert client.get(path).json() == {'result': 'ok'}
    assert client.get(prefix + path).json() == {'result': 'ok'}
    body = ({'event_id': 'one-message', 'group_id': 'isolated-group', 'user_id': 'member-one', 'text': '帮助'} if generic else
            {'chatid': 'isolated-group', 'creator': 'member-one', 'content': '帮助', 'ctime': '12345'})
    for url in (path, prefix + path):
        assert client.post(url, json=body).status_code == 200
    with connect(child.state.platform.root_for(bot['id']) / 'transport.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM inbox').fetchone()[0] == 1
    with connect(root.state.platform.path) as db:
        assert not db.execute('SELECT 1 FROM bots WHERE id=?', (bot['id'],)).fetchone()
    wrong_group = {'group_id': 'another-club'} if generic else {'chatid': 'another-club'}
    assert client.post(path, json=body | wrong_group).status_code == 403


def test_shared_url_credentials_and_club_state_remain_enforced(hub):
    _, client, h = hub
    club, prefix, child = new_club(hub)
    _, other_prefix, _ = new_club(hub, name='另一个俱乐部')
    bot, secret = robot(child)
    path = '/kingsoft/callback/' + bot['id'] + '/' + secret
    assert client.get(path + 'wrong').status_code == 403
    assert client.get(other_prefix + path).status_code in (400, 403)
    child.state.platform.update(ADMIN, bot['id'], {'active': False})
    assert client.get(path).status_code in (400, 403)
    child.state.platform.update(ADMIN, bot['id'], {'active': True})
    assert client.delete('/platform/api/clubs/' + club['id'], headers=h).status_code == 200
    assert client.get(path).status_code == client.get(prefix + path).status_code == 410
    assert client.post('/platform/api/clubs/' + club['id'] + '/restore', json={}, headers=h).status_code == 200
    assert client.get(path).status_code == 200
    child.state.platform.remove(ADMIN, bot['id'])
    assert client.get(path).status_code in (400, 403)


def test_admin_copy_create_and_rotation_publish_unscoped_urls(hub):
    _, client, _ = hub
    _, prefix, child = new_club(hub)
    h = login(client, prefix)
    created = client.post(prefix + '/api/bots', json={'name': '新助手'}, headers=h)
    assert created.status_code == 200
    bot = created.json(); original = bot['callback_url']
    assert original.startswith('https://example.test/kingsoft/callback/' + bot['id'] + '/')
    assert len(original) <= 128
    assert client.get(prefix + '/api/bots/' + bot['id'] + '/callback').json()['callback_url'] == original
    assert client.get(prefix + '/api/bots/' + bot['id'] + '/connection').json()['callback_url'] == original
    rotated = client.post(prefix + '/api/bots/' + bot['id'] + '/rotate-callback', json={}, headers=h)
    assert rotated.status_code == 200
    current = rotated.json()['callback_url']
    assert current != original and prefix not in current
    assert client.get(original.replace('https://example.test', '')).status_code == 403
    assert client.get(current.replace('https://example.test', '')).status_code == 200


@pytest.mark.parametrize('configured', [True, False])
def test_callback_origin_preserves_reverse_proxy_base_and_fallback(hub, configured):
    _, _, _ = hub
    _, prefix, child = new_club(hub)
    with env_settings.change(child.state.platform.root, {'ROBORT_PUBLIC_BASE_URL': 'https://example.test/service' + prefix if configured else ''}):
        pass
    assert callback_origin(child.state.platform, 'https://example.test/service' + prefix + '/') == 'https://example.test/service'


def test_default_robot_keeps_original_callback_and_unknown_id_never_falls_back(hub):
    root, client, _ = hub
    bot, secret = robot(root)
    path = '/kingsoft/callback/' + bot['id'] + '/' + secret
    assert client.get(path).json() == {'result': 'ok'}
    assert client.get(path.replace(bot['id'], 'f' * 32)).status_code in (400, 403)
    assert client.get('/api/members').status_code == 401


def test_pending_group_discovery_uses_shared_url_and_retains_scoped_registration_link(hub):
    _, client, _ = hub
    _, prefix, child = new_club(hub)
    from app.bot_groups import BotGroups
    group = BotGroups(child.state.platform).save(ADMIN, {'name': '待识别群'})
    bot, secret = robot(child, group_id=group['id'],
                        webhook_url='https://xz.wps.cn/api/v1/webhook/send?key=synthetic-new-bot-key')
    path = '/kingsoft/callback/' + bot['id'] + '/' + secret
    assert client.get(path).json() == {'result': 'ok'}
    body = {'chatid': 'new-physical-group', 'creator': 'new-user', 'ctime': '87654', 'content': '注册', 'robot_key': 'incorrect'}
    assert client.post(path, json=body).status_code == 403
    assert BotGroups(child.state.platform).list(ADMIN)[0]['chat_id'] == ''
    body['robot_key'] = 'synthetic-new-bot-key'
    assert client.post(path, json=body).status_code == 200
    assert BotGroups(child.state.platform).list(ADMIN)[0]['chat_id'] == 'new-physical-group'
    with connect(child.state.platform.root_for(bot['id']) / 'transport.sqlite3') as db:
        reply = db.execute('SELECT reply FROM inbox').fetchone()[0]
        assert 'https://example.test' + prefix + '/register#' in reply
    assert client.post(prefix + path, json=body).status_code == 200
    with connect(child.state.platform.root_for(bot['id']) / 'transport.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM inbox').fetchone()[0] == 1


def test_shared_routing_is_by_bot_id_even_when_clubs_use_the_same_token(hub):
    _, client, _ = hub
    children = [new_club(hub)[2], new_club(hub)[2]]
    for index, child in enumerate(children):
        bot, secret = robot(child, chat_id='unique-group-' + str(index), callback_token='synthetic-shared-token-at-least-24')
        path = '/kingsoft/callback/' + bot['id'] + '/' + secret
        assert client.get(path).status_code == 200
        body = {'chatid': 'unique-group-' + str(index), 'creator': 'member', 'content': '帮助', 'ctime': '987'}
        assert client.post(path, json=body).status_code == 200
        with connect(child.state.platform.root_for(bot['id']) / 'transport.sqlite3') as db:
            assert db.execute('SELECT COUNT(*) FROM inbox').fetchone()[0] == 1
