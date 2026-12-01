"""Scheduled links are reusable public entry points, not personal bearer links."""
import json
from dataclasses import replace
from urllib.parse import urlsplit, parse_qs

import pytest

from app.db import connect
from app.dialogue import settings_api,link as styled_link
from app.enrollment_portal import public_enrollment_url
from app.messages import Outbox, with_enrollment_link, roster
from app.scheduler import Scheduler
from app.service import Service
from tests.test_list_guidance import bot, sessions
from tests.test_clubs import hub, new_club


@pytest.mark.parametrize('kind', ['open', 'closing', 'roster'])
@pytest.mark.parametrize('populated', [0, 1, 2])
def test_broadcast_link_appears_once_after_all_sessions_without_issuing_identity_tokens(bot, kind, populated):
    platform, _, ctx, at, clock = bot
    from app.enrollment_portal import EnrollmentPortal
    EnrollmentPortal(platform,clock)
    service=Service(ctx,clock)
    for item in service.sessions('2026-11-09')[:populated]:
        service.enroll('1001','小林',session_id=item['id'])
    service.update_config({'public_base_url':'https://example.test','broadcast_rules':[
        {'id':'linked-list','name':'播报','enabled':True,'kinds':[kind],'bot_ids':[ctx.id],'time':'17:00','when':{}}]})
    scheduler=Scheduler(platform,clock=clock);at[0]=at[0].replace(hour=17,minute=0)
    scheduler.tick();scheduler.tick()
    messages=Outbox(ctx).list();assert len(messages)==1
    text=messages[0]['text'];url=public_enrollment_url(ctx)
    assert text.count(styled_link('点击此处',url))==1
    assert text.index('[<font color=')>text.index('20:30–22:00')
    assert str(styled_link('点击此处',url)) in text
    assert ('![扫码报名]' in text)==(kind=='open')
    assert not urlsplit(url).query and not urlsplit(url).fragment
    with connect(platform.path) as db:
        assert db.execute('SELECT COUNT(*) FROM member_web_tokens').fetchone()[0]==0


def test_custom_copy_is_retained_and_web_link_copy_is_editable(bot):
    platform, admin, ctx, _, clock=bot
    Service(ctx,clock).update_config({'public_base_url':'https://example.test'})
    saved=settings_api(platform,admin,ctx.id)
    settings_api(platform,admin,ctx.id,{'revision':saved['revision'],'system_name':'聚场','overrides':{
        'roster.empty':'欢迎来活动，发送 {enroll_command}。','broadcast.web_enrollment':'{enroll_link} 选择场次。'}})
    text=with_enrollment_link(roster({'sessions':sessions(),'registrations':[]},ctx=ctx),ctx)
    assert '欢迎来活动' in text and '或 [<font color=' in text and text.endswith('选择场次。')
    assert text.count('[<font color=')==1


def test_missing_public_url_or_closed_enrollment_does_not_add_a_dead_link(bot):
    platform, admin, ctx, _, clock=bot
    assert with_enrollment_link('报名提醒。',ctx)=='报名提醒。'
    Service(ctx,clock).update_config({'public_base_url':'https://example.test'})
    platform.update(admin,ctx.id,{'capabilities':['registration']})
    ctx=platform.context(admin,ctx.id)
    assert with_enrollment_link('报名提醒。',ctx)=='报名提醒。'


def test_broadcasts_for_finished_sessions_have_no_booking_link(bot):
    platform, _, ctx, at, clock=bot
    service=Service(ctx,clock)
    service.update_config({'public_base_url':'https://example.test','broadcast_rules':[
        {'id':'finished','name':'晚间名单','enabled':True,'kinds':['roster'],'bot_ids':[ctx.id],'time':'23:00','when':{}}]})
    scheduler=Scheduler(platform,clock=clock);at[0]=at[0].replace(hour=23,minute=0);scheduler.tick()
    rows=Outbox(ctx).list();assert rows
    assert all('/enroll' not in row['text'] for row in rows)


def test_public_entry_keeps_club_prefix_and_cannot_authenticate_anyone(hub):
    _, client, _=hub
    _, prefix, child=new_club(hub)
    from app.security import Principal
    bot=child.state.platform.create(Principal('admin','platform_admin',()),{'name':'二组助理','chat_id':'club-chat'})
    ctx=child.state.platform.system_contexts()[0]
    url=public_enrollment_url(ctx)
    assert url=='https://example.test'+prefix+'/enroll'
    assert client.get(prefix+'/enroll',params={'bot':bot['id']}).status_code==200
    assert client.get(prefix+'/member/session').status_code==403
    assert client.get('/member/session').status_code==403
