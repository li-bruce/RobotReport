"""Resolve web bookings from member identity and declared activity ownership."""
import hashlib
import json
import re
from .bot_capabilities import require_capability
from .db import connect, dumps
from .members import Members
from .membership_terms import MembershipTerms
from .service import Service
from .time_rules import bind_clock


class MemberRouting:
    def __init__(self, platform, actor, clock):
        self.platform, self.actor, self.clock = platform, actor, clock
        self._catalog=None;self._services={};self._access={};self._policies={}
        self.identity = bind_clock(platform.workspace_context(actor, False, 'member'), clock)
        Members(self.identity, clock).require_approved(allow_admin=False, bot_access=False)

    def contexts(self, *, open_only=True, eligible_only=True):
        if self._catalog is None:self._catalog=list(self._base_contexts())
        for ctx in self._catalog:
            try:
                if open_only:require_capability(ctx,'enrollment')
                if eligible_only:Members(ctx,self.clock).require_approved(allow_admin=False)
            except (PermissionError,ValueError):continue
            yield ctx

    def _base_contexts(self):
        seen = set()
        for channel in self.platform.list_channels(active_only=True):
            if channel['bot_id'] in seen:
                continue
            try:
                ctx = bind_clock(self.platform.context_for_channel(channel['id'], self.actor, False, 'callback'), self.clock)
                if not ctx.receive_commands or 'enrollment' not in (ctx.capabilities or ()):
                    continue
            except (PermissionError, ValueError):
                continue
            seen.add(ctx.id)
            yield ctx

    def service(self,ctx):
        if ctx.id not in self._services:self._services[ctx.id]=Service(ctx,self.clock)
        return self._services[ctx.id]

    def simple_allowed(self):
        return any(self.platform.bot(ctx.id)['simple_login_enabled'] for ctx in self.contexts(open_only=False))

    def candidates(self, session, guests=0):
        catalog = list(self.contexts(open_only=False, eligible_only=False))
        # A general management bot cannot bypass a declared slot owner's rules.
        explicit = any(ctx.slot_keys is not None and self.service(ctx).allows_session(session) for ctx in catalog)
        choices, errors = [], []
        for ctx in catalog:
            service = self.service(ctx)
            try:
                primary = service.allows_session(session)
                if primary and explicit and ctx.slot_keys is None:
                    continue
                external = not primary
                if external and not service.allows_external_session(session):continue
                require_capability(ctx, 'enrollment')
                if ctx.id not in self._access:
                    try:Members(ctx,self.clock).require_approved(allow_admin=False);self._access[ctx.id]=''
                    except (PermissionError,ValueError) as exc:self._access[ctx.id]=str(exc)
                if self._access[ctx.id]:raise PermissionError(self._access[ctx.id])
                Members(ctx, self.clock).assert_eligible(self.actor, session, guests)
                MembershipTerms(ctx, self.clock).require_enrollment(self.actor, session['date'])
                if ctx.id not in self._policies:self._policies[ctx.id]=json.loads(self.platform.bot(ctx.id)['user_policy'] or 'null') or {}
                policy = self._policies[ctx.id]
                specificity = len(policy.get('rules', [])) if policy.get('enabled') else 0
                rank = (external, -specificity, ctx.slot_keys is None,
                        len(ctx.slot_keys or ()), not bool(self.platform.channel(ctx.channel_id)['webhook_url']), ctx.id)
                choices.append((rank, ctx, external))
            except (PermissionError, ValueError) as exc:
                errors.append(str(exc).replace('当前账号不符合本机器人的使用条件','您的资料暂不符合本场次的报名条件'))
        choices.sort(key=lambda value: value[0])
        return choices, errors

    def select(self, session, guests=0):
        choices, errors = self.candidates(session, guests)
        if not choices:
            raise PermissionError(errors[0] if errors else '此场次暂未开放适合您的报名通道，请联系管理员')
        return choices[0][1], choices[0][2]

    def sessions(self, day):
        service = Service(self.identity, self.clock)
        rows = []
        for venue in service.venues():
            if not venue['active']:
                continue
            for session in service.sessions(day, venue['id']):
                choices, errors = self.candidates(session)
                # Show configured activities, including a useful reason if blocked.
                catalog = list(self.contexts(open_only=False, eligible_only=False))
                if not any(self.service(ctx).allows_session(session) or self.service(ctx).allows_external_session(session) for ctx in catalog):
                    continue
                data = service.registrations(day, venue['id'], session['id'])
                own = [{'name': r['name'], 'guest_name': r['guest_name'], 'guest_index': r['guest_index'],
                        'category': r['category'], 'can_cancel': session['can_manage']}
                       for r in data['registrations'] if r['user_id'] == self.actor and r['status'] == 'active']
                reason = session.get('booking_notice') if session.get('occupancies') else '场次已结束' if session['status'] == 'ended' else ''
                if not choices and not reason:
                    reason = errors[0] if errors else '暂未开放适合您的报名通道'
                ctx, external = (choices[0][1], choices[0][2]) if choices else (None, False)
                rows.append({k: session[k] for k in ('id', 'venue_id', 'venue_name', 'number', 'start', 'end', 'status', 'count', 'capacity', 'substitute_capacity', 'can_manage')} |
                            {'external_substitute': external, 'can_enroll': bool(choices) and session['can_enroll'] and not reason,
                             'reason': reason or '', 'own': own,
                             'can_announce': bool(ctx and self.platform.channel(ctx.channel_id)['webhook_url'])})
        rows.sort(key=lambda row: (row['start'], row['venue_id'], row['id']))
        return rows

    def pin(self, request_id, payload, ctx):
        """Pin one destination before the transactional enrollment receipt runs."""
        if not isinstance(request_id, str) or not re.fullmatch(r'[a-f0-9]{32}', request_id):
            raise ValueError('请刷新报名页面后重试')
        signature = hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with connect(self.identity.db_path, True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS member_portal_routes(
                scope_id TEXT NOT NULL,user_id TEXT NOT NULL,request_id TEXT NOT NULL,
                signature TEXT NOT NULL,bot_id TEXT NOT NULL,channel_id TEXT NOT NULL,
                PRIMARY KEY(scope_id,user_id,request_id))''')
            row = db.execute('SELECT * FROM member_portal_routes WHERE scope_id=? AND user_id=? AND request_id=?',
                             (self.identity.scope_id, self.actor, request_id)).fetchone()
            if row:
                if row['signature'] != signature:
                    raise ValueError('此操作已经提交，请重新选择')
                return bind_clock(self.platform.context_for_channel(row['channel_id'], self.actor, False, 'callback'), self.clock)
            db.execute('INSERT INTO member_portal_routes VALUES(?,?,?,?,?,?)',
                       (self.identity.scope_id, self.actor, request_id, signature, ctx.id, ctx.channel_id))
        return ctx
