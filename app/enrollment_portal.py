"""Member web access: personal links, per-bot verification and passwords."""
from datetime import timedelta
import hmac
import json
import re
import secrets

from .db import connect, dumps, now, stamp
from .password_auth import PasswordAuth
from .members import Members
from .service import Service, day_value
from .bot_capabilities import require_capability
from .time_rules import bind_clock


class MemberPasswordAuth(PasswordAuth):
    MIN_LENGTH = 8


def public_enrollment_url(ctx):
    """A shared club entry point; member identity never comes from a bot hint."""
    base = Service(ctx).config().get('public_base_url', '').rstrip('/')
    return base + '/enroll' if base else ''


class EnrollmentPortal:
    def __init__(self, platform, clock=now):
        self.platform, self.clock, self.path = platform, clock, platform.path
        with connect(self.path) as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS member_web_accounts(
                scope_id TEXT NOT NULL,user_id TEXT NOT NULL,login_name TEXT NOT NULL UNIQUE,
                salt TEXT NOT NULL,password_hash TEXT NOT NULL,iterations INTEGER NOT NULL,
                updated_at TEXT NOT NULL,PRIMARY KEY(scope_id,user_id));
            CREATE TABLE IF NOT EXISTS member_web_tokens(
                token_hash TEXT PRIMARY KEY,kind TEXT NOT NULL,user_id TEXT NOT NULL,
                bot_id TEXT NOT NULL,channel_id TEXT NOT NULL,chat_id TEXT NOT NULL,
                csrf_secret TEXT NOT NULL,expires_at TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS member_web_bindings(
                code_hash TEXT PRIMARY KEY,session_hash TEXT NOT NULL,user_id TEXT NOT NULL,
                bot_id TEXT NOT NULL,channel_id TEXT NOT NULL,expires_at TEXT NOT NULL,
                confirmed_at TEXT NOT NULL DEFAULT '',consumed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS member_web_failures(
                id INTEGER PRIMARY KEY,peer_hash TEXT NOT NULL,account_hash TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS member_web_expiry ON member_web_tokens(expires_at);
            CREATE INDEX IF NOT EXISTS member_web_attempt_time ON member_web_failures(created_at);
            ''')

    def _context(self, row, *, enrollment=True):
        ctx=bind_clock(self.platform.context_for_channel(row['channel_id'],row['user_id'],False,'callback'),self.clock)
        if (ctx.id,ctx.chat_id)!=(row['bot_id'],row['chat_id']) or not ctx.receive_commands:
            raise PermissionError('机器人连接已变更，请回群重新发送 手动报名')
        if enrollment:require_capability(ctx,'enrollment')
        Members(ctx,self.clock).require_approved(allow_admin=False,bot_access=False)
        return ctx

    def _issue(self, db, ctx, kind, minutes):
        token=secrets.token_urlsafe(36)
        secret=secrets.token_hex(32)
        expires=stamp(self.clock()+timedelta(minutes=minutes))
        db.execute('INSERT INTO member_web_tokens VALUES(?,?,?,?,?,?,?,?,?)',
                   (PasswordAuth._digest(token),kind,ctx.actor,ctx.id,ctx.channel_id,ctx.chat_id,secret,expires,stamp(self.clock())))
        return {'token':token,'csrf_token':PasswordAuth._csrf(token,secret),'expires_at':expires}

    def link(self, ctx, page='enroll'):
        if page not in ('enroll','me'):raise ValueError('会员页面无效')
        if ctx.source not in ('callback','simulator') or not ctx.channel_id:
            raise PermissionError('请从群内机器人获取报名链接')
        ctx=self._context({'channel_id':ctx.channel_id,'user_id':ctx.actor,'bot_id':ctx.id,'chat_id':ctx.chat_id},enrollment=page=='enroll')
        base=Service(ctx,self.clock).config().get('public_base_url','').rstrip('/')
        if not base:
            raise ValueError('管理员尚未配置报名网页地址')
        with connect(self.path,True) as db:
            db.execute('DELETE FROM member_web_tokens WHERE expires_at<=?',(stamp(self.clock()),))
            db.execute("DELETE FROM member_web_tokens WHERE kind='link' AND user_id=? AND bot_id=?",(ctx.actor,ctx.id))
            result=self._issue(db,ctx,'link',20)
        return base+'/'+page+'#'+result['token']

    def exchange(self, token):
        PasswordAuth._token(token)
        with connect(self.path,True) as db:
            row=db.execute("SELECT * FROM member_web_tokens WHERE token_hash=? AND kind='link' AND expires_at>?",
                           (PasswordAuth._digest(token),stamp(self.clock()))).fetchone()
            if not row:
                raise PermissionError('报名链接已使用或过期，请回群重新发送 手动报名')
            ctx=self.member_context(row['user_id'])
            from dataclasses import replace
            ctx=replace(ctx,id=row['bot_id'],channel_id=row['channel_id'],chat_id=row['chat_id'])
            db.execute('DELETE FROM member_web_tokens WHERE token_hash=?',(row['token_hash'],))
            return self._issue(db,ctx,'session',60)

    def session(self, token, csrf=None):
        PasswordAuth._token(token)
        with connect(self.path) as db:
            row=db.execute("SELECT * FROM member_web_tokens WHERE token_hash=? AND kind IN ('session','password_session','simple_session','setup_session') AND expires_at>?",
                           (PasswordAuth._digest(token),stamp(self.clock()))).fetchone()
        if not row:raise PermissionError('请登录后继续，或回群发送 我的主页')
        actual=PasswordAuth._csrf(token,row['csrf_secret'])
        if csrf is not None:PasswordAuth._require_csrf(csrf,actual)
        ctx=self.member_context(row['user_id'])
        if row['kind'] in ('simple_session','setup_session') and not self.simple_allowed(ctx.actor):
            with connect(self.path) as db:
                account=db.execute('SELECT 1 FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone()
            if account:raise PermissionError('简化登录已关闭，请使用密码重新登录')
        return ctx,dict(row)|{'csrf_token':actual}

    def member_context(self, actor):
        ctx=bind_clock(self.platform.workspace_context(actor,False,'member'),self.clock)
        Members(ctx,self.clock).require_approved(allow_admin=False,bot_access=False)
        return ctx

    def simple_allowed(self, actor):
        from .member_routing import MemberRouting
        return MemberRouting(self.platform,actor,self.clock).simple_allowed()

    def simple_enabled(self, bot_id):
        return bool(self.platform.bot(bot_id,active=True)['simple_login_enabled'])

    def login_options(self, bot_id=None):
        # Old bot query strings remain accepted but do not select an identity.
        with connect(self.path) as db:
            bots=db.execute("SELECT simple_login_enabled,capabilities FROM bots WHERE active=1 AND deleted_at=''").fetchall()
        return {'simple_login_enabled':any(row['simple_login_enabled'] and 'enrollment' in json.loads(row['capabilities']) for row in bots),'bot_name':''}

    def _phone_members(self, phone):
        from .member_imports import normalize_phone
        with connect(self.platform.workspace_context().db_path) as db:
            rows=db.execute("SELECT m.user_id,COALESCE(p.name,'') AS name,m.status,m.phone FROM member_records m LEFT JOIN profiles p ON p.chat_id=m.chat_id AND p.user_id=m.user_id WHERE m.chat_id='club' AND m.phone<>''").fetchall()
        result=[]
        for row in rows:
            try:matched=normalize_phone(row['phone'])==phone
            except ValueError:matched=False
            if matched:result.append(dict(row))
        return result

    def _password_state(self, ctx):
        with connect(self.path) as db:
            account=db.execute('SELECT login_name FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone()
        return bool(account), bool(not account and not self.simple_allowed(ctx.actor))

    def _require_password(self, ctx):
        if self._password_state(ctx)[1]:
            raise PermissionError('请先设置网页登录密码，再继续报名')

    def simple_login(self, name, phone, peer, *, bot_id=None):
        from .member_imports import normalize_phone
        from .member_matching import normalized
        if not isinstance(name,str) or not 1<=len(name.strip())<=80:
            raise ValueError('请填写会员姓名')
        phone=normalize_phone(phone,required=True)
        if bot_id is not None and (not isinstance(bot_id,str) or not re.fullmatch(r'[a-f0-9]{32}',bot_id)):
            raise ValueError('报名机器人无效，请重新打开群内报名链接')
        candidates=self._phone_members(phone)
        peer_hash=PasswordAuth._digest(str(peer)[:256]);account_hash=PasswordAuth._digest('simple:'+phone)
        failed=False;cutoff=stamp(self.clock()-timedelta(minutes=10))
        with connect(self.path,True) as db:
            db.execute('DELETE FROM member_web_failures WHERE created_at<=?',(cutoff,))
            count=db.execute('SELECT COUNT(*) FROM member_web_failures WHERE peer_hash=? OR account_hash=?',(peer_hash,account_hash)).fetchone()[0]
            total=db.execute('SELECT COUNT(*) FROM member_web_failures').fetchone()[0]
            if count>=6 or total>=150:raise PermissionError('登录失败次数较多，请稍后再试')
            if len(candidates)!=1 or candidates[0]['status']!='approved' or normalized(candidates[0]['name'])!=normalized(name):
                db.execute('INSERT INTO member_web_failures(peer_hash,account_hash,created_at) VALUES(?,?,?)',(peer_hash,account_hash,stamp(self.clock())))
                failed=True
            else:
                target=self.member_context(candidates[0]['user_id'])
                account=db.execute('SELECT 1 FROM member_web_accounts WHERE scope_id=? AND user_id=?',(target.scope_id,target.actor)).fetchone()
                enabled=self.simple_allowed(target.actor)
                if account and not enabled:raise PermissionError('您已设置密码，请使用密码登录')
                result=self._issue(db,target,'simple_session' if enabled else 'setup_session',60 if enabled else 20)
        if failed:raise PermissionError('姓名或手机号不匹配，或会员尚未通过审核')
        return result

    def _destinations(self, actor):
        result=[]
        for channel in self.platform.list_channels(active_only=True):
            try:
                ctx=self._context({'channel_id':channel['id'],'user_id':actor,'bot_id':channel['bot_id'],'chat_id':channel['chat_id']})
            except (ValueError,PermissionError):
                continue
            result.append(ctx)
        return result

    def login(self, login_name, password, peer, *, bot_id=None):
        if bot_id is not None and (not isinstance(bot_id, str) or not re.fullmatch(r'[a-f0-9]{32}', bot_id)):
            raise ValueError('报名机器人无效，请重新打开群内报名链接')
        name=str(login_name or '').strip().casefold()[:100]
        from .member_imports import normalize_phone
        try:name=normalize_phone(name,required=True)
        except ValueError:pass
        peer_hash=PasswordAuth._digest(str(peer)[:256]); account_hash=PasswordAuth._digest(name)
        cutoff=stamp(self.clock()-timedelta(minutes=10)); failed=False
        with connect(self.path,True) as db:
            db.execute('DELETE FROM member_web_failures WHERE created_at<=?',(cutoff,))
            count=db.execute('SELECT COUNT(*) FROM member_web_failures WHERE peer_hash=? OR account_hash=?',(peer_hash,account_hash)).fetchone()[0]
            total=db.execute('SELECT COUNT(*) FROM member_web_failures').fetchone()[0]
            if count>=6 or total>=150:
                raise PermissionError('登录失败次数较多，请稍后再试')
            row=db.execute('SELECT * FROM member_web_accounts WHERE login_name=?',(name,)).fetchone()
            if re.fullmatch(r'\+?\d{7,15}',name):
                users=[r['user_id'] for r in self._phone_members(name)]
                row=db.execute('SELECT * FROM member_web_accounts WHERE scope_id=? AND user_id=?',('club',users[0])).fetchone() if len(users)==1 else None
            if not PasswordAuth._verify(password,row):
                db.execute('INSERT INTO member_web_failures(peer_hash,account_hash,created_at) VALUES(?,?,?)',(peer_hash,account_hash,stamp(self.clock())))
                failed=True
            else:
                target=self.member_context(row['user_id'])
                result=self._issue(db,target,'password_session',24*60)
        if failed:
            raise PermissionError('登录名、手机号或密码不正确')
        return result

    def logout(self, token, csrf):
        self.session(token,csrf)
        with connect(self.path,True) as db:
            db.execute('DELETE FROM member_web_tokens WHERE token_hash=?',(PasswordAuth._digest(token),))

    def switch_bot(self, token, csrf, bot_id):
        # Compatibility endpoint for older pages; routing is now server-owned.
        self.session(token,csrf)

    def info(self, token):
        ctx,row=self.session(token)
        profile=Members(ctx,self.clock).require_approved(allow_admin=False,bot_access=False)
        with connect(self.path) as db:
            account=db.execute('SELECT login_name FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone()
        from .member_imports import normalize_phone
        try:phone=normalize_phone(profile.get('phone'),required=True)
        except ValueError:phone=''
        has_password,required=self._password_state(ctx)
        return {'name':profile['name'],'csrf_token':row['csrf_token'],'has_password':has_password,
                'password_required':required,'needs_login_name':not bool(phone and len(self._phone_members(phone))==1),
                'simple_login_enabled':self.simple_allowed(ctx.actor),'login_name':account['login_name'] if account else '',
                'today':self.clock().date().isoformat(),'expires_at':row['expires_at'],
                'bot_id':'','bot_name':'','bots':[],'can_announce':any(self.platform.channel(c.channel_id)['webhook_url'] for c in self._destinations(ctx.actor))}

    def choices(self, token, day):
        ctx,_=self.session(token);self._require_password(ctx)
        target=day_value(day)
        if not self.clock().date()<=target<=self.clock().date()+timedelta(days=366):raise ValueError('请选择今天起366天内的日期')
        from .member_routing import MemberRouting
        return {'day':day,'sessions':MemberRouting(self.platform,ctx.actor,self.clock).sessions(day)}

    def act(self, token, csrf, data):
        ctx,_=self.session(token,csrf)
        self._require_password(ctx)
        if set(data)-{'action','request_id','day','venue_id','session_id','guests','guest_count','notify_group','onsite'}:
            raise ValueError('报名字段无效')
        action=data.get('action')
        if action not in ('enroll','cancel','cancel_guests'):
            raise ValueError('请选择报名或取消')
        notify = data.get('notify_group',False)
        if type(notify) is not bool or (notify and action != 'enroll'):
            raise ValueError('群内播报选项无效')
        if type(data.get('venue_id')) is not int or type(data.get('session_id')) is not int:
            raise ValueError('请重新选择场地和场次')
        service=Service(ctx,self.clock)
        target=day_value(data.get('day'))
        if not self.clock().date() <= target <= self.clock().date()+timedelta(days=366):
            raise ValueError('请选择今天起366天内的日期')
        selection={key:data.get(key) for key in ('day','venue_id','session_id','request_id')}
        if not selection['request_id']:
            raise ValueError('缺少操作标识，请刷新后再试')
        if not isinstance(selection['day'],str):
            raise ValueError('请选择日期')
        guests=data.get('guests',[])
        if not isinstance(guests,list) or len(guests)>20 or any(not isinstance(v,str) for v in guests):
            raise ValueError('同行名单格式无效')
        if action=='enroll':
            count=data.get('guest_count',len(guests))
            if type(count) is not int or not 0<=count<=20 or guests and len(guests)!=count:
                raise ValueError('同行人数须为0至20的整数，并与同行姓名数量一致')
        onsite=data.get('onsite',False)
        if type(onsite) is not bool:raise ValueError('现场报名选项无效')
        session=service.resolve_session(selection['day'],selection['venue_id'],selection['session_id'],registration=True,available_only=action=='enroll')
        if onsite and (action!='enroll' or session['date']!=self.clock().date().isoformat() or session['status']!='ongoing'):
            raise ValueError('现场报名仅适用于今天正在进行的场次')
        if action=='enroll':
            from .member_routing import MemberRouting
            routing=MemberRouting(self.platform,ctx.actor,self.clock)
            ctx,_=routing.select(session,data.get('guest_count',len(guests)))
            payload={**data,'guest_count':data.get('guest_count',len(guests)),'guests':guests,'notify_group':notify,'onsite':onsite}
            ctx=routing.pin(selection['request_id'],payload,ctx)
            service=Service(ctx,self.clock)
            if notify and not self.platform.channel(ctx.channel_id)['webhook_url']:
                raise PermissionError('负责此场次的机器人无法发送消息，请选择静默报名')
        from .enrollment_receipts import ReplayedEnrollment
        try:
            if action=='enroll':
                count=data.get('guest_count',len(guests))
                result=service.enroll(ctx.actor,'',guests=count,guest_names=guests or None,notify_group=notify,**selection)
            elif action=='cancel':
                service.cancel(ctx.actor,**selection)
            else:
                service.cancel_guests(ctx.actor,guests,**selection)
        except ReplayedEnrollment:
            result=service.registrations(selection['day'],selection['venue_id'],selection['session_id'],registration=True)
        if notify:
            from .messages import Outbox, registration_table, session_heading, enrollment_summary, enrollment_schedule_note
            from .dialogue import render, Markup
            session=result['sessions'][0]
            owned=[r for r in result['registrations'] if r['user_id']==ctx.actor and r['status']=='active']
            detail='\n\n'.join(part for part in (registration_table(owned),enrollment_summary(result,session,ctx),enrollment_schedule_note(result,ctx)) if part)
            reply=render(ctx,'enrollment.success',heading=Markup(session_heading(session,selection['venue_id'],'报名成功')),table=Markup(detail))
            Outbox(ctx).enqueue(reply,'web-enroll:'+ctx.actor+':'+selection['request_id'])
        message=('报名成功，已提交群内播报' if notify else '报名成功 · 静默报名') if action=='enroll' else '已取消报名'
        return {'message':message,'announcement_queued':notify, **self.choices(token,selection['day'])}

    def initial_password(self, token, csrf, password, login_name=None):
        ctx,session=self.session(token,csrf)
        profile=Members(ctx,self.clock).require_approved(allow_admin=False)
        from .member_imports import normalize_phone
        try:phone=normalize_phone(profile.get('phone'),required=True)
        except ValueError:phone=''
        if login_name:
            name=str(login_name).strip().casefold()
            if not re.fullmatch(r'[a-z][a-z0-9_.-]{2,39}',name):raise ValueError('登录名需3至40位，以字母开头')
        elif phone and len(self._phone_members(phone))==1:name=phone
        else:raise ValueError('请设置登录名，或先补齐唯一的登记手机号')
        salt,hashed,iterations=MemberPasswordAuth._hash(password)
        with connect(self.path,True) as db:
            if db.execute('SELECT 1 FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone():
                raise PermissionError('已经设置过密码，请使用原密码登录；忘记密码请回群确认')
            if db.execute('SELECT 1 FROM member_web_accounts WHERE login_name=?',(name,)).fetchone():
                raise ValueError('登录名已被使用，请更换登录名')
            db.execute('INSERT INTO member_web_accounts VALUES(?,?,?,?,?,?,?)',(ctx.scope_id,ctx.actor,name,salt,hashed,iterations,stamp(self.clock())))
            db.execute('DELETE FROM member_web_tokens WHERE user_id=? AND token_hash<>?',(ctx.actor,session['token_hash']))
            db.execute("UPDATE member_web_tokens SET kind='password_session',expires_at=? WHERE token_hash=?",(stamp(self.clock()+timedelta(days=1)),session['token_hash']))
        return {'message':'密码已设置'}

    def change_password(self, token, csrf, current_password, new_password):
        ctx,session=self.session(token,csrf)
        with connect(self.path) as db:
            previous=db.execute('SELECT * FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone()
        if not previous:raise ValueError('请先设置登录密码')
        if not PasswordAuth._verify(current_password,previous):raise PermissionError('当前密码不正确')
        salt,hashed,iterations=MemberPasswordAuth._hash(new_password)
        with connect(self.path,True) as db:
            current=db.execute('SELECT password_hash FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone()
            if not current or current['password_hash']!=previous['password_hash']:raise PermissionError('密码已变更，请重新登录')
            db.execute('UPDATE member_web_accounts SET salt=?,password_hash=?,iterations=?,updated_at=? WHERE scope_id=? AND user_id=?',
                       (salt,hashed,iterations,stamp(self.clock()),ctx.scope_id,ctx.actor))
            db.execute('DELETE FROM member_web_tokens WHERE user_id=? AND token_hash<>?',(ctx.actor,session['token_hash']))
            db.execute("UPDATE member_web_tokens SET kind='password_session',expires_at=? WHERE token_hash=?",(stamp(self.clock()+timedelta(days=1)),session['token_hash']))
        return {'message':'密码已更新'}

    def request_binding(self, token, csrf):
        ctx,row=self.session(token,csrf)
        contexts=self._destinations(ctx.actor)
        selected=(next((c for c in contexts if c.channel_id==row['channel_id']),None) or
                  next((c for c in contexts if c.chat_id==row['chat_id']),None) or next(iter(contexts),None))
        if selected is None:raise PermissionError('请通过支持报名的群机器人确认本人身份')
        ctx=selected
        code=secrets.token_hex(5).upper()
        with connect(self.path,True) as db:
            db.execute('DELETE FROM member_web_bindings WHERE session_hash=? OR expires_at<=?',(row['token_hash'],stamp(self.clock())))
            db.execute('INSERT INTO member_web_bindings(code_hash,session_hash,user_id,bot_id,channel_id,expires_at) VALUES(?,?,?,?,?,?)',
                       (PasswordAuth._digest(code),row['token_hash'],ctx.actor,ctx.id,ctx.channel_id,stamp(self.clock()+timedelta(minutes=10))))
        name=ctx.recipient_name or ctx.bot_name
        return {'command':f'@{name} 确认网页登录 {code}'}

    def confirm_binding(self, ctx, code):
        # Only authenticated callback identity can approve persistent credentials.
        if ctx.source!='callback':
            raise PermissionError('请在群内由本人确认网页登录')
        ctx=self._context({'channel_id':ctx.channel_id,'user_id':ctx.actor,'bot_id':ctx.id,'chat_id':ctx.chat_id})
        with connect(self.path,True) as db:
            row=db.execute('SELECT * FROM member_web_bindings WHERE code_hash=? AND expires_at>? AND consumed=0',
                           (PasswordAuth._digest(code.upper()),stamp(self.clock()))).fetchone()
            if not row or (row['user_id'],row['bot_id'],row['channel_id'])!=(ctx.actor,ctx.id,ctx.channel_id):
                raise PermissionError('确认信息与本人不匹配，或已过期，请在报名页面重新发起')
            db.execute('UPDATE member_web_bindings SET confirmed_at=? WHERE code_hash=?',(stamp(self.clock()),row['code_hash']))
        return Members(ctx,self.clock).get(ctx.actor)['name']

    def binding_status(self, token):
        _,session=self.session(token)
        with connect(self.path) as db:
            row=db.execute('SELECT confirmed_at FROM member_web_bindings WHERE session_hash=? AND expires_at>? AND consumed=0',
                           (session['token_hash'],stamp(self.clock()))).fetchone()
        return {'confirmed':bool(row and row['confirmed_at'])}

    def save_account(self, token, csrf, login_name, password):
        ctx,session=self.session(token,csrf)
        name=str(login_name or '').strip().casefold()
        with connect(self.path) as db:
            current=db.execute('SELECT login_name FROM member_web_accounts WHERE scope_id=? AND user_id=?',(ctx.scope_id,ctx.actor)).fetchone()
        if not name and current:name=current['login_name']
        if not re.fullmatch(r'[a-z][a-z0-9_.-]{2,39}',name) and not (current and name==current['login_name']):
            raise ValueError('登录名需3至40位，以字母开头，可包含数字、点、下划线或横线')
        salt,hashed,iterations=MemberPasswordAuth._hash(password)
        with connect(self.path,True) as db:
            row=db.execute("SELECT * FROM member_web_bindings WHERE session_hash=? AND expires_at>? AND confirmed_at<>'' AND consumed=0",
                           (session['token_hash'],stamp(self.clock()))).fetchone()
            if not row or row['user_id']!=ctx.actor:
                raise PermissionError('请先在群里由本人确认网页登录')
            duplicate=db.execute('SELECT user_id FROM member_web_accounts WHERE login_name=? AND user_id<>?',(name,ctx.actor)).fetchone()
            if duplicate:
                raise ValueError('此登录名已被使用，请换一个')
            db.execute('''INSERT INTO member_web_accounts VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(scope_id,user_id) DO UPDATE SET login_name=excluded.login_name,salt=excluded.salt,
                password_hash=excluded.password_hash,iterations=excluded.iterations,updated_at=excluded.updated_at''',
                (ctx.scope_id,ctx.actor,name,salt,hashed,iterations,stamp(self.clock())))
            db.execute('UPDATE member_web_bindings SET consumed=1 WHERE session_hash=?',(session['token_hash'],))
            db.execute('DELETE FROM member_web_tokens WHERE user_id=? AND token_hash<>?',(ctx.actor,session['token_hash']))
            db.execute("UPDATE member_web_tokens SET kind='password_session' WHERE token_hash=?",(session['token_hash'],))
        return {'message':'登录信息已保存'}


def mount_portal(app, platform, clock, root):
    from fastapi import Request
    from fastapi.responses import FileResponse, JSONResponse
    portal=EnrollmentPortal(platform,clock)
    from .clubs import binding, ClubDirectory
    club = binding(platform.root)
    prefix = ClubDirectory.prefix(club[1]) if club else ''
    cookie='gather_member' + ('_' + club[1] if prefix else '')
    cookie_path=prefix+'/member'

    def origin(request):
        value=request.headers.get('origin')
        if value and value!=request.url.scheme+'://'+request.url.netloc:
            raise PermissionError('请求来源无效')

    def credentials(request):
        origin(request)
        return request.cookies.get(cookie,''),request.headers.get('x-csrf-token','')

    def signed(result, request):
        response=JSONResponse({k:v for k,v in result.items() if k!='token'})
        response.set_cookie(cookie,result['token'],httponly=True,secure=request.url.scheme=='https',samesite='strict',path=cookie_path,max_age=86400)
        return response

    @app.get('/enroll')
    def page():
        return FileResponse(root/'app'/'static'/'member.html')

    @app.get('/me')
    def member_page():
        return FileResponse(root/'app'/'static'/'member.html')

    @app.middleware('http')
    async def member_cache(request,call_next):
        response=await call_next(request)
        if request.url.path.startswith('/member/') or request.url.path in ('/me','/enroll'):
            response.headers['Cache-Control']='no-store'
        return response

    @app.get('/public/enrollment-qr.png')
    def enrollment_qr():
        from .enrollment_qr import render_qr
        from fastapi.responses import Response
        ctx=platform.workspace_context()
        url=public_enrollment_url(ctx)
        if not url:raise ValueError('报名页面尚未配置')
        return Response(render_qr(url),media_type='image/png',headers={'Cache-Control':'public, max-age=3600'})

    def workspace(request, *, write=False):
        from .member_workspace import MemberWorkspace
        ctx,_=portal.session(*credentials(request)) if write else portal.session(request.cookies.get(cookie,''))
        portal._require_password(ctx)
        return MemberWorkspace(ctx,clock)

    @app.get('/member/overview')
    def overview(request:Request):
        return workspace(request).overview()

    @app.get('/member/profile')
    def profile(request:Request):
        return workspace(request).profile()

    @app.post('/member/profile')
    def save_profile(data:dict,request:Request):
        return workspace(request,write=True).save_profile(data)

    @app.post('/member/profile/cancel')
    def cancel_profile(request:Request):
        return workspace(request,write=True).cancel_profile()

    @app.get('/member/activities')
    def activities(request:Request,date_from:str=None,date_to:str=None,status:str=None,offset:int=0,limit:int=30):
        return workspace(request).activities(date_from,date_to,status,offset,limit)

    @app.get('/member/matches')
    def matches(request:Request,date_from:str=None,date_to:str=None,offset:int=0,limit:int=30,record_kind:str=''):
        return workspace(request).matches(date_from,date_to,offset,limit,record_kind)

    @app.get('/member/events')
    def events(request:Request,kind:str=''):
        return {'events':workspace(request).events(kind)}

    def archive(request,write=False):
        from .event_archive import EventArchive
        return EventArchive(workspace(request,write=write).ctx,clock)

    @app.get('/member/events/{event_id}')
    def event_detail(event_id:int,request:Request):
        from .member_events import MemberEvents
        return MemberEvents(workspace(request).ctx,clock).detail(event_id)

    @app.get('/member/events/{event_id}/media')
    def member_event_media(event_id:int,request:Request,tag:str='',kind:str='',offset:int=0,limit:int=24):
        return archive(request).library(event_id,tag=tag,kind=kind,offset=offset,limit=limit)

    @app.get('/member/collection')
    def member_collection(request:Request,tag:str='',kind:str='',offset:int=0,limit:int=24,date_from:str='',date_to:str='',timeline:bool=False):
        return archive(request).library(collected=True,tag=tag,kind=kind,offset=offset,limit=limit,
                                        date_from=date_from,date_to=date_to,timeline=timeline)

    def daily_manager(request,write=False):
        from .daily_media import DailyMedia
        owner=archive(request,write=write)
        return DailyMedia(owner.ctx,clock,owner)

    @app.get('/member/daily-media/options')
    def daily_media_options(request:Request,day:str=None,venue_id:int=None):
        return daily_manager(request).options(day,venue_id)

    @app.get('/member/daily-media')
    def daily_media_list(request:Request,tag:str='',kind:str='',offset:int=0,limit:int=24,date_from:str='',date_to:str='',group_id:int=None):
        return archive(request).library(daily=True,tag=tag,kind=kind,offset=offset,limit=limit,date_from=date_from,date_to=date_to,group_id=group_id)

    @app.post('/member/daily-media')
    async def upload_daily_media(request:Request):
        # Authenticate before Starlette parses or spools any multipart bytes.
        manager=daily_manager(request,write=True)
        from starlette.datastructures import UploadFile
        from pathlib import Path
        from .media import MAX_BYTES,MAX_EVENT_BYTES
        async with request.form(max_files=1,max_fields=10) as form:
            if set(form)-{'file','day','venue_id','session_id','caption','tags','visibility','request_id'}:
                raise ValueError('日常素材字段无效')
            file=form.get('file')
            if not isinstance(file,UploadFile):raise ValueError('请选择照片或视频')
            suffix=Path(file.filename or '').suffix.lower()
            if suffix not in ('.png','.jpg','.jpeg','.webp','.mp4','.webm'):raise ValueError('日常相册支持照片和MP4/WebM视频')
            data={key:value for key,value in form.items() if key!='file'}
            manager._data(data)
            content=await file.read((MAX_EVENT_BYTES if suffix in ('.mp4','.webm') else MAX_BYTES)+1)
            return manager.save(file.filename,content,data)

    @app.post('/member/daily-media/{media_id}')
    def edit_daily_media(media_id:str,data:dict,request:Request):
        return daily_manager(request,write=True).metadata(media_id,data)

    @app.post('/member/daily-media/{media_id}/remove')
    def remove_daily_media(media_id:str,request:Request):
        return daily_manager(request,write=True).remove(media_id)

    @app.post('/member/media/{media_id}/collection')
    def collect_media(media_id:str,data:dict,request:Request):
        return archive(request,write=True).collect(media_id,data)

    @app.get('/member/media/{media_id}/content')
    def member_media_content(media_id:str,request:Request,download:bool=False):
        path,row=archive(request).content(media_id)
        return FileResponse(path,media_type=row['mime'],filename=row['name'],
                            content_disposition_type='attachment' if download or row['kind']=='file' else 'inline',
                            headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    @app.get('/member/media/{media_id}/thumbnail')
    def member_media_thumbnail(media_id:str,request:Request):
        from fastapi.responses import Response
        content,_=archive(request).content(media_id,thumbnail=True)
        return Response(content,media_type='image/jpeg',headers={'Cache-Control':'no-store'})

    @app.get('/member/avatar')
    def avatar(request:Request):
        from fastapi.responses import Response
        owner=workspace(request)
        # Upload replaces and deletes the old file. Snapshot these small bytes
        # before handing off to ASGI, and retry a concurrent replacement once.
        for attempt in range(2):
            try:
                return Response(owner.avatar().read_bytes(),media_type='image/png',headers={'Cache-Control':'no-store'})
            except FileNotFoundError:
                if attempt:raise ValueError('头像暂不可用，请重试') from None

    @app.post('/member/avatar')
    async def save_avatar(request:Request):
        owner=workspace(request,write=True);content=bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content)>4*1024*1024:raise ValueError('头像请控制在4MB以内')
        return owner.save_avatar(bytes(content))

    @app.post('/member/password')
    def change_password(data:dict,request:Request):
        if set(data)-{'current_password','password'}:raise ValueError('密码字段无效')
        return portal.change_password(*credentials(request),data.get('current_password'),data.get('password'))

    @app.post('/member/exchange')
    def exchange(data:dict,request:Request):
        origin(request)
        return signed(portal.exchange(data.get('token','')),request)

    @app.post('/member/login')
    def login(data:dict,request:Request):
        origin(request)
        return signed(portal.login(data.get('login'),data.get('password'),request.client.host if request.client else 'unknown',bot_id=data.get('bot_id')),request)

    @app.get('/member/login-options')
    def login_options(bot_id:str=None):
        return portal.login_options(bot_id)

    @app.post('/member/simple-login')
    def simple_login(data:dict,request:Request):
        origin(request)
        if set(data)-{'name','phone','bot_id'}:raise ValueError('登录字段无效')
        return signed(portal.simple_login(data.get('name'),data.get('phone'),request.client.host if request.client else 'unknown',bot_id=data.get('bot_id')),request)

    @app.post('/member/initial-password')
    def initial_password(data:dict,request:Request):
        if set(data)-{'login','password'}:raise ValueError('密码设置字段无效')
        return portal.initial_password(*credentials(request),data.get('password'),data.get('login'))

    @app.get('/member/session')
    def session(request:Request):
        return portal.info(request.cookies.get(cookie,''))

    @app.post('/member/logout')
    def logout(request:Request):
        portal.logout(*credentials(request))
        response=JSONResponse({'ok':True}); response.delete_cookie(cookie,path=cookie_path)
        return response

    @app.post('/member/bot')
    def switch(data:dict,request:Request):
        portal.switch_bot(*credentials(request),data.get('bot_id'))
        return portal.info(request.cookies.get(cookie,''))

    @app.get('/member/sessions')
    def choices(day:str,request:Request):
        return portal.choices(request.cookies.get(cookie,''),day)

    @app.post('/member/enrollments')
    def act(data:dict,request:Request):
        return portal.act(*credentials(request),data)

    @app.post('/member/account/request')
    def binding(request:Request):
        return portal.request_binding(*credentials(request))

    @app.get('/member/account/status')
    def binding_status(request:Request):
        return portal.binding_status(request.cookies.get(cookie,''))

    @app.post('/member/account')
    def account(data:dict,request:Request):
        return portal.save_account(*credentials(request),data.get('login'),data.get('password'))

    app.state.enrollment_portal=portal
