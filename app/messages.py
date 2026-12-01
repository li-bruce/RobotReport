"""Safe message composition and durable, per-bot delivery outbox."""
from datetime import timedelta
import html
import json
import re
import uuid
from urllib.parse import urlsplit
import httpx
from .db import connect, dumps, stamp, now, audit


def escape(value):
    value = html.escape(str(value), quote=True)
    return re.sub(r'([\\`*_{}\[\]()#+.!|>~-])', r'\\\1', value)


def safe_markdown(value):
    """Allow authored Markdown while escaping raw HTML and rejecting active links."""
    for match in re.finditer(r'\]\(([^\s)]*)', value):
        url = urlsplit(html.unescape(match[1]))
        if url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password:
            raise ValueError('消息链接仅支持正常的 HTTP/HTTPS 地址')
    return html.escape(value, quote=False)


def style_markdown(text, theme):
    """Apply the shared message heading style to every section, outside code blocks."""
    if not theme.get('enabled', True):
        return text
    accent = theme.get('accent', '#197661')
    if not isinstance(accent, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', accent):
        accent = '#197661'
    lines, fence, styled = [], None, False
    for line in text.splitlines(keepends=True):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*?)(?:\r?\n)?$', line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        else:
            heading = re.match(r'^ {0,3}#{1,6}[\t ]+([^\r\n]+?)[\t ]*(\r?\n)?$', line)
            if heading:
                title = re.sub(r'[\t ]+#+[\t ]*$', '', heading[1])
                line = f"<font color='{accent}'><b>{title}</b></font>" + (heading[2] or '')
                styled = True
        lines.append(line)
    result = ''.join(lines)
    if styled and theme.get('banner_url'):
        result = '![](' + theme['banner_url'] + ')\n\n' + result
    return result


def chunks(text, limit=4500):
    if len(text) > 200000:
        raise ValueError('消息过长')
    parts, current = [], ''
    for line in str(text).splitlines(keepends=True):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ''
            parts.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            parts.append(current)
            current = ''
        current += line
    if current:
        parts.append(current)
    return parts or ['（空消息）']


def table(headers, rows):
    def cell(value):
        return escape(value if value is not None else '—').replace('\n', ' ')
    return '\n'.join(['| ' + ' | '.join(map(cell, headers)) + ' |',
                      '| ' + ' | '.join('---' for _ in headers) + ' |',
                      *['| ' + ' | '.join(map(cell, row)) + ' |' for row in rows]])


def mention(user_id, name=''):
    # WPS resolves an empty at label to the actual platform display name.
    from .security import identifier
    return '<at user_id="' + html.escape(identifier(user_id), quote=True) + '">' + html.escape(name) + '</at>'


def registration_name(row, include_level=True):
    """Human-facing label shared by rosters and registration receipts, before escaping."""
    guest = bool(row.get('is_proxy')) or int(row.get('guest_index') or 0) > 0
    name = str(row.get('name') or '').strip()
    user_id = str(row.get('user_id') or '')
    if not name or (user_id and (name == user_id or re.fullmatch(re.escape(user_id) + r'\+\d+', name))):
        name = (f"同行{row['guest_index']}" if row.get('guest_index') else '同行') if guest else '待完善姓名'
    if guest:
        sponsor = str(row.get('sponsor_name') or '').strip()
        if not sponsor or sponsor in (user_id, str(row.get('sponsor_id') or '')):
            sponsor = '待补姓名'
        return f'{name}（{sponsor}代报名）'
    level = row.get('level')
    if include_level and row.get('show_level') and isinstance(level, int) and not isinstance(level, bool) and 1 <= level <= 9:
        name += f'（{level}级）'
    return name


def registration_gender(row):
    if row.get('is_proxy') or int(row.get('guest_index') or 0) > 0:
        return '未填写'
    return {'male': '男', 'female': '女', '男': '男', '女': '女'}.get(row.get('gender'), '未填写')


def registration_category(row):
    return {'formal': '正式', 'substitute': '替补', 'waitlist': '候补',
            '正式': '正式', '替补': '替补', '候补': '候补'}.get(row.get('category'), '—')


def registration_table(rows):
    return table(['姓名', '性别', '名额'], [
        [registration_name(row), registration_gender(row), registration_category(row)] for row in rows
    ])


class ListReply(str):
    """Keep list content separate from shared guidance until replies are combined."""
    def __new__(cls, body, guidance=()):
        tips = {}
        for key, text in guidance:
            tips.setdefault(key, text)
        result = super().__new__(cls, '\n\n'.join(part for part in (body, *tips.values()) if part))
        result.body, result.guidance = body, tuple(tips.items())
        return result


def join_replies(replies, separator='\n\n'):
    """Append each kind of guidance once, after all facts, without editing text."""
    bodies, tips = [], []
    for reply in replies:
        bodies.append(reply.body if isinstance(reply, ListReply) else str(reply))
        if isinstance(reply, ListReply):
            tips.extend(reply.guidance)
    return ListReply(separator.join(bodies), tips)


def can_invite(session):
    return session.get('status') != 'ended' and session.get('can_enroll') is not False and not session.get('occupancies')


def enrollment_example(ctx, session, venue_id=1):
    from .dialogue import command
    return command(ctx, '报名')


def with_enrollment_link(reply, ctx, *, qr=False):
    """Add one public login link, retaining existing copy and list footers."""
    from .bot_capabilities import supports
    from .dialogue import render, link as form_link
    from .enrollment_portal import public_enrollment_url
    if not supports(ctx, 'enrollment'):
        return reply
    url = public_enrollment_url(ctx)
    if not url:
        return reply
    hint = render(ctx, 'broadcast.web_enrollment', enroll_link=form_link('点击此处', url))
    if qr:
        base=url.rsplit('/enroll',1)[0]
        hint+='\n\n![扫码报名]('+base+'/public/enrollment-qr.png)'
    if isinstance(reply, ListReply):
        key = 'enrollment:' + ctx.id
        if any(k == key for k, _ in reply.guidance):
            return ListReply(reply.body, [(k, text + '或 ' + hint if k == key else text) for k, text in reply.guidance])
        return ListReply(reply.body, [*reply.guidance, ('enrollment-web:' + ctx.id, hint)])
    body = str(reply).rstrip()
    return body + ('或 ' if body.endswith(('。', '！', '!', '.')) else '\n\n') + hint


def empty_roster(data):
    """An empty visible roster without an occupancy notice that needs showing."""
    sessions = data['sessions']
    ids = {session['id'] for session in sessions}
    return bool(ids) and not any(session.get('occupancies') for session in sessions) and not any(
        row['status'] == 'active' and row['session_id'] in ids for row in data['registrations'])


def session_heading(session, venue_id=1, title=''):
    """Use the day's actual session number, never the scheduling-rule name."""
    number = session.get('number')
    label = f'第{number}场' if isinstance(number, int) and not isinstance(number, bool) and number > 0 else '本场'
    venue = session.get('venue_name') or f'场地{venue_id}'
    heading = ' · '.join(escape(v) for v in (title, session['date'], venue, label) if v)
    return f"## {heading}\n\n**{escape(session['start'])}–{escape(session['end'])}**"


def empty_session_notice(session, ctx=None):
    from .dialogue import render
    if session.get('status') == 'ended':
        return render(ctx,'roster.ended')
    if session.get('can_enroll') is False:
        return render(ctx,'roster.unavailable')
    if ctx is None:
        return '暂时无人报名，欢迎报名参与！'
    return render(ctx,'roster.empty_status')


def enrollment_summary(data, session, ctx=None):
    from .dialogue import render
    rows = [row for row in data['registrations'] if row['session_id'] == session['id'] and row['status'] == 'active']
    vacant = max(0, session['capacity'] - sum(registration_category(row) == '正式' for row in rows))
    return render(ctx, 'enrollment.summary', count=len(rows), vacant=vacant)


def enrollment_schedule_note(data, ctx=None):
    from .dialogue import render
    return render(ctx, 'enrollment.fixed_schedule') if data.get('outside_daily_schedule') else ''


def roster(data, venue_id=1, *, ctx=None, title='', guidance=True):
    lines, inviting = [], []
    for session in data['sessions']:
        rows = [r for r in data['registrations'] if r['session_id'] == session['id'] and r['status'] == 'active']
        lines.append(session_heading(session, venue_id, title))
        if session.get('occupancies'):
            lines.append('🔴 **已占用 · 不可报名** '+escape(session['booking_notice']))
        if not rows:
            if not session.get('occupancies'):
                lines.append(empty_session_notice(dict(session,venue_id=venue_id),ctx))
                if can_invite(session):
                    inviting.append(session)
            continue
        lines.append(registration_table(rows))
        lines.append(enrollment_summary(data, session, ctx))
    if data.get('outside_daily_schedule'):
        lines.append(enrollment_schedule_note(data, ctx))
    from .dialogue import render
    if not lines:
        return render(ctx,'roster.no_sessions') if ctx else '暂无场次安排。'
    tips = []
    if guidance and ctx is not None and inviting:
        tips.append(('enrollment:' + ctx.id, render(ctx, 'roster.empty', enroll_command=enrollment_example(ctx, inviting[0], venue_id))))
    return ListReply('\n\n'.join(lines), tips)


def tournament_text(item, mode='schedule'):
    lines = [f"# 赛事 {item['id']} · {escape(item['title'])}", f"状态：{escape(item['status'])} · 场地{item['venue_id']}"]
    if mode == 'registration':
        lines.extend([f"报名口令：{escape(item.get('keyword') or ('赛事 ' + str(item['id']) + ' 报名'))}",
                      f"报名时间：{escape(item.get('registration_open', ''))} 至 {escape(item.get('registration_close', ''))}"])
    elif mode == 'closed':
        lines.append('报名已截止，后续分组和赛程由管理员公布。')
    else:
        for m in item.get('matches', []):
            left = m.get('side_a_name') or (m.get('side_a') or {}).get('name', '待定')
            right = m.get('side_b_name') or (m.get('side_b') or {}).get('name', '待定')
            score = m.get('scores') or []
            scores = ', '.join(f'{s[0]}:{s[1]}' for s in score) if isinstance(score, list) else str(score)
            lines.append(f"第{m.get('number', m['id'])}场　{escape(left)} vs {escape(right)}　{scores}　{escape(m.get('scheduled_at') or '')} {escape(m.get('court') or '')}")
        if item.get('standings'):
            lines.append('## 积分 / 排名')
            for s in item['standings'][:100]:
                lines.append(escape(s.get('name', s.get('team_id', s.get('id', '')))) + '　' +
                             ' · '.join(f'{k} {escape(s[k])}' for k in ('points', 'wins', 'losses', 'rank') if k in s))
        winner = item.get('champion') or item.get('winner') or item.get('winner_name')
        if winner:
            lines.append('**胜者：' + escape(winner.get('name', winner) if isinstance(winner, dict) else winner) + '**')
    return '\n\n'.join(lines)


class Outbox:
    def __init__(self, context):
        self.ctx = context
        self.path = context.transport_db_path
        with connect(self.path) as db:
            columns = {r['name'] for r in db.execute('PRAGMA table_info(outbox)')}
        if 'scope_json' not in columns:
            with connect(self.path,True) as db:
                if 'scope_json' not in {r['name'] for r in db.execute('PRAGMA table_info(outbox)')}:
                    db.execute("ALTER TABLE outbox ADD COLUMN scope_json TEXT NOT NULL DEFAULT '{}'")

    @staticmethod
    def scope_signature(ctx, refresh=True):
        from .scope import refresh_context
        from .bot_capabilities import normalize_capabilities
        if refresh:
            ctx=refresh_context(ctx)
        from .time_rules import effective_capabilities
        capabilities = sorted(effective_capabilities(ctx))
        return {'venues': sorted(ctx.venue_ids) if ctx.venue_restricted or ctx.venue_ids else None,
                'slots': sorted(ctx.slot_keys) if ctx.slot_keys is not None else None,
                'capabilities': None if capabilities == sorted(normalize_capabilities(None)) else capabilities}

    def enqueue(self, text, key=None, db=None):
        # Capture the scope under which the caller composed this text. A scope
        # change between composition and enqueue must invalidate the old reply.
        scope = self.scope_signature(self.ctx, refresh=False)
        if not self.ctx.chat_id:
            raise ValueError('机器人尚未绑定群')
        key = (self.ctx.channel_id or self.ctx.chat_id) + ':' + (key or 'manual:' + uuid.uuid4().hex)
        def insert(conn):
            prefix=key+':'
            previous = list(conn.execute('SELECT id FROM outbox WHERE substr(dedupe_key,1,?)=? ORDER BY id', (len(prefix),prefix)))
            if previous:
                return [r[0] for r in previous]
            from .table_images import publish_tables
            if self.path == self.ctx.db_path:
                themed = publish_tables(text, self.ctx, conn)
                row = conn.execute("SELECT value FROM config WHERE key='theme'").fetchone()
            else:
                with connect(self.ctx.db_path,True) as business:
                    themed = publish_tables(text,self.ctx,business)
                    row = business.execute("SELECT value FROM config WHERE key='theme'").fetchone()
            theme = json.loads(row[0]) if row else {}
            themed = style_markdown(themed, theme)
            ids = []
            for i, part in enumerate(chunks(themed)):
                conn.execute('INSERT OR IGNORE INTO outbox(dedupe_key,chat_id,payload,created_at,channel_id,scope_json) VALUES(?,?,?,?,?,?)',
                             (f'{key}:{i}', self.ctx.chat_id, dumps({'msgtype': 'markdown', 'markdown': {'text': part}}), stamp(),self.ctx.channel_id,dumps(scope)))
                ids.append(conn.execute('SELECT id FROM outbox WHERE dedupe_key=?', (f'{key}:{i}',)).fetchone()[0])
            return ids
        if db is not None:
            return insert(db)
        with connect(self.path, True) as conn:
            return insert(conn)

    def list(self):
        with connect(self.path) as db:
            rows = [dict(x) for x in db.execute('SELECT * FROM outbox WHERE channel_id=? ORDER BY id DESC LIMIT 300',(self.ctx.channel_id,))]
        for row in rows:
            row['payload'] = json.loads(row['payload'])
            row['text'] = row['payload'].get('markdown', {}).get('text', '')
        return rows

    def recover(self):
        with connect(self.path, True) as db:
            db.execute("UPDATE outbox SET status='unknown',last_error='进程中断，需人工核实发送结果' WHERE status='sending'")
            db.execute("UPDATE inbox SET status='unknown',error='进程中断，业务可能已经执行，禁止自动重放' WHERE status='processing'")
            db.execute("UPDATE ai_pending SET status='unknown' WHERE status='consuming'")

    async def deliver_one(self, platform, live=False, client=None, at=None):
        at = at or now()
        robot = platform.bot(self.ctx.id, active=True)
        bot = platform.channel(self.ctx.channel_id,active=True)
        with connect(self.path, True) as db:
            recent = db.execute('SELECT COUNT(*) FROM outbox WHERE channel_id=? AND last_attempt_at>?', (self.ctx.channel_id,stamp(at - timedelta(seconds=60)))).fetchone()[0]
            if recent >= 20:
                return None
            row = db.execute("SELECT * FROM outbox WHERE channel_id=? AND status='pending' ORDER BY id LIMIT 1",(self.ctx.channel_id,)).fetchone()
            if not row:
                return None
            if row['chat_id'] != bot['chat_id']:
                db.execute("UPDATE outbox SET status='failed',last_error='消息群绑定不匹配' WHERE id=?", (row['id'],))
                return 'failed'
            from .time_rules import bind_clock
            current_ctx = bind_clock(platform.context_for_channel(self.ctx.channel_id),lambda:at)
            # Personal receipts follow their recorded business, not unrelated
            # activity scopes or the robot's ability to perform an approval.
            from .bot_capabilities import require_capability
            from .identity_notifications import delivery_capability
            try:
                with connect(self.ctx.db_path) as business:
                    identity_capability = delivery_capability(business, current_ctx, row['dedupe_key'])
                if identity_capability:
                    from .feedback import require as require_feedback
                    require_feedback(current_ctx, {'registration':'registration_result', 'member_notifications':'member_profile', 'management':'role_change'}[identity_capability])
            except (ValueError, PermissionError) as error:
                db.execute("UPDATE outbox SET status='failed',last_error=? WHERE id=?", (str(error),row['id']))
                return 'failed'
            from .time_rules import broadcast_delivery_allowed
            from .service import Service
            if not broadcast_delivery_allowed(row['dedupe_key'],current_ctx,at,Service(current_ctx,lambda:at).config()):
                db.execute("UPDATE outbox SET status='failed',last_error='播报规则已变更或消息已过期' WHERE id=?",(row['id'],))
                return 'failed'
            current_scope=self.scope_signature(current_ctx)
            mandatory_notice = False
            # Only a persisted job allocated to this channel can bypass unrelated
            # command/scope edits. A caller-chosen outbox key is not authority.
            with connect(self.ctx.db_path) as business:
                if business.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_jobs'").fetchone():
                    prefix = (self.ctx.channel_id or self.ctx.chat_id) + ':notice:'
                    if row['dedupe_key'].startswith(prefix):
                        key = row['dedupe_key'][len(prefix):].rsplit(':', 1)[0]
                        saved = business.execute('SELECT * FROM notification_jobs WHERE dedupe_key=?', (key,)).fetchone()
                        if saved:
                            from .feedback import require as require_feedback, kind_for_job
                            kind = kind_for_job(dict(saved), self.ctx.db_path)
                            try:
                                if current_ctx.channel_id not in json.loads(saved['channel_ids']):
                                    raise PermissionError('通知目的群不匹配')
                                require_feedback(current_ctx, kind)
                            except (ValueError, PermissionError) as error:
                                db.execute("UPDATE outbox SET status='failed',last_error=? WHERE id=?", (str(error),row['id']))
                                return 'failed'
                            mandatory_notice = kind == 'announcement'
                if ':registration-invite:' in row['dedupe_key']:
                    from .feedback import require as require_feedback
                    try:
                        require_feedback(current_ctx, 'registration_invite')
                        require_capability(current_ctx, 'registration')
                    except PermissionError as error:
                        db.execute("UPDATE outbox SET status='failed',last_error=? WHERE id=?", (str(error),row['id']))
                        return 'failed'
            captured_scope=json.loads(row['scope_json'])
            if captured_scope:
                captured_scope.setdefault('capabilities', None)
            if not identity_capability and not mandatory_notice and ((captured_scope and captured_scope!=current_scope) or (not captured_scope and any(v is not None for v in current_scope.values()))):
                db.execute("UPDATE outbox SET status='failed',last_error='机器人负责范围已变更，旧消息已取消发送' WHERE id=?",(row['id'],))
                return 'failed'
            # Recheck the business notice against the destination's current scope.
            # A channel's venue permissions may change while a message is queued.
            with connect(self.ctx.db_path) as business:
                has_notices = business.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_jobs'").fetchone()
                if has_notices:
                    prefix = (self.ctx.channel_id or self.ctx.chat_id) + ':notice:'
                    if row['dedupe_key'].startswith(prefix):
                        notice_key = row['dedupe_key'][len(prefix):].rsplit(':',1)[0]
                        notice = business.execute('SELECT * FROM notification_jobs WHERE dedupe_key=?',(notice_key,)).fetchone()
                        if notice:
                            from .service import Service
                            scoped=Service(platform.context_for_channel(self.ctx.channel_id))
                            try:
                                if notice['venue_id'] is not None:
                                    scoped.venue(notice['venue_id'])
                                session_ids=json.loads(notice['session_ids']) if 'session_ids' in notice.keys() else None
                                if notice['tournament_id'] is not None:
                                    event=business.execute('SELECT * FROM tour_events WHERE id=?',(notice['tournament_id'],)).fetchone()
                                    if not event or event['status']=='deleted':raise PermissionError('赛事不存在或已删除')
                                    scoped.assert_event_scope(dict(event))
                                if session_ids is not None:
                                    from .scope import snapshot
                                    captured_sessions=json.loads(notice['session_snapshots']) if 'session_snapshots' in notice.keys() else None
                                    for sid in session_ids:
                                        activity=business.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone()
                                        if not activity:raise PermissionError('活动已调整')
                                        scoped.assert_session_scope(dict(activity))
                                        if captured_sessions is not None and snapshot(activity) not in captured_sessions:
                                            raise PermissionError('活动时间已调整，旧通知不再发送')
                                elif notice['venue_id'] is not None and notice['tournament_id'] is None and scoped.scope_context().slot_keys is not None:
                                    raise PermissionError('活动通知缺少负责时段')
                            except (PermissionError,ValueError):
                                db.execute("UPDATE outbox SET status='failed',last_error='目的群的场地或时段权限已撤销，旧通知不再发送' WHERE id=?",(row['id'],))
                                return 'failed'
            if live and not bot['webhook_url']:
                db.execute("UPDATE outbox SET status='failed',last_error='未配置发送Webhook' WHERE id=?", (row['id'],))
                return 'failed'
            db.execute("UPDATE outbox SET status='sending',attempts=attempts+1,last_attempt_at=? WHERE id=?", (stamp(at), row['id']))
        status, error = 'simulated', None
        if live:
            owned = client is None
            client = client or httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False)
            try:
                from .integrations import outbound_payload, accepted
                payload = outbound_payload(json.loads(row['payload']), bot['webhook_url'], platform.root,
                                           event_id=row['id'], group_id=bot['chat_id'])
                response = await client.post(bot['webhook_url'], json=payload, timeout=15)
                if response.status_code >= 500:
                    status, error = 'unknown', f'HTTP {response.status_code}，结果待核实'
                else:
                    status = 'sent' if accepted(response, bot['webhook_url'], platform.root) else 'failed'
                    error = None if status == 'sent' else f'HTTP {response.status_code}，平台未接受消息'
            except Exception:
                status, error = 'unknown', '发送中断或响应无法确认，请人工核实；不会自动重发'
            finally:
                if owned:
                    await client.aclose()
        with connect(self.path, True) as db:
            db.execute('UPDATE outbox SET status=?,last_error=? WHERE id=?', (status, error, row['id']))
        if status == 'sent':
            from .bot_connection import record_sent
            record_sent(platform,bot,robot,at)
        return status

    def cancel(self, message_id):
        if not self.ctx.is_admin:
            raise PermissionError('需要管理员权限')
        with connect(self.path, True) as db:
            changed = db.execute("UPDATE outbox SET status='cancelled' WHERE id=? AND channel_id=? AND status='pending'", (message_id,self.ctx.channel_id)).rowcount
            if not changed:
                raise ValueError('仅待发送消息可撤回')
        with connect(self.ctx.db_path,True) as db:
            audit(db, self.ctx.actor, 'message.cancel', {'message_id': message_id,'channel_id':self.ctx.channel_id})
        return {'ok': True}
