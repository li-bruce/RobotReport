"""Trusted club path routing, lifecycle and platform administration."""
import asyncio
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit
import re
import threading

from fastapi import FastAPI, Request, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse

from .clubs import ClubDirectory
from .db import connect, stamp, now
from .password_auth import PasswordAuth
from . import env_settings


class ClubHub:
    def __init__(self, default_app, factory, settings, clock=now, start_scheduler=True):
        self.directory = ClubDirectory(default_app.state.platform.root)
        self.factory, self.settings, self.clock = factory, settings, clock
        self.start_scheduler = start_scheduler
        self.apps = {'default': default_app}
        self.lifespans = {}
        self.running = False
        self.lock = threading.RLock()
        self.lifecycle_lock = asyncio.Lock()
        self.directory.seed_ownership(default_app.state.platform, 'default')
        default_app.state.club_id = 'default'
        self.passwords = PasswordAuth(SimpleNamespace(path=self.directory.path), clock)
        self.passwords.cookie_name = 'robort_platform_session'
        initial = settings.get('ROBORT_PLATFORM_ADMIN_PASSWORD')
        if initial and not self.passwords.initialized():
            self.passwords.set_initial(initial)
        self.web = self._web()

    def bootstrap_password(self):
        """Copy only an existing hash once; require an independent password next."""
        with self.lock:
            if self.passwords.initialized():
                return
            source = self.apps['default'].state.passwords
            with connect(source.path) as db:
                row = db.execute('SELECT * FROM password_credentials WHERE id=1').fetchone()
            if row is None:
                return
            with connect(self.directory.path, True) as db:
                db.execute('INSERT OR IGNORE INTO password_credentials VALUES(1,?,?,?,?)', (row['salt'], row['password_hash'], row['iterations'], stamp(self.clock())))
                db.execute("INSERT OR IGNORE INTO platform_meta VALUES('password_setup','1')")

    def needs_setup(self):
        with connect(self.directory.path) as db:
            row = db.execute("SELECT value FROM platform_meta WHERE key='password_setup'").fetchone()
        return bool(row and row[0] == '1')

    def app_for(self, club_id):
        club = self.directory.get(club_id)
        with self.lock:
            if club_id in self.apps:
                return self.apps[club_id]
            root = self.directory.root_for(club_id)
            root.mkdir(parents=True, exist_ok=True)
            env_path = root / '.env.local'
            local = env_settings.LocalEnv(env_path, process={})
            if not env_path.exists():
                base = self.settings.get('ROBORT_PUBLIC_BASE_URL').rstrip('/')
                values = {'ROBORT_STATE_DIR': str(root), 'ROBORT_LIVE_SEND': '1' if self.apps['default'].state.live else '0',
                          'ROBORT_PUBLIC_BASE_URL': base + self.directory.prefix(club_id) if base else ''}
                for key in ('ROBORT_AI_ENDPOINTS', 'ROBORT_WEBHOOK_ENDPOINTS', 'ROBORT_WEBHOOK_JSON_ENDPOINTS'):
                    if self.settings.get(key):
                        values[key] = self.settings.get(key)
                with local.change(values):
                    pass
            self.directory.bind(root, club_id)
            app = self.factory(root, start_scheduler=self.start_scheduler, live=self.apps['default'].state.live,
                               clock=self.clock, _club_id=club_id, _settings=local)
            self.directory.seed_ownership(app.state.platform, club_id)
            self.apps[club_id] = app
            return app

    async def start(self):
        self.running = True
        for club in self.directory.list(active_only=True):
            if club['id'] != 'default':
                await self.activate(club['id'])

    async def activate(self, club_id):
        app = self.app_for(club_id)
        if not self.running:
            return app
        async with self.lifecycle_lock:
            if club_id == 'default':
                task = getattr(app.state, 'scheduler_task', None)
                if self.start_scheduler and (task is None or task.done()):
                    app.state.scheduler_task = asyncio.create_task(app.state.scheduler.run())
            elif club_id not in self.lifespans:
                stack = AsyncExitStack()
                await stack.enter_async_context(app.router.lifespan_context(app))
                self.lifespans[club_id] = stack
        return app

    async def deactivate(self, club_id):
        async with self.lifecycle_lock:
            if club_id in self.lifespans:
                await self.lifespans.pop(club_id).aclose()
            if club_id == 'default':
                task = getattr(self.apps['default'].state, 'scheduler_task', None)
                if task:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                    self.apps['default'].state.scheduler_task = None
        app = self.apps.get(club_id)
        if app:
            with connect(app.state.passwords.path, True) as db:
                db.execute('DELETE FROM password_sessions')

    async def stop(self):
        self.running = False
        for club_id in list(self.lifespans):
            await self.lifespans.pop(club_id).aclose()

    def _web(self):
        web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        root = Path(__file__).resolve().parent

        @web.exception_handler(RequestValidationError)
        async def validation(request, exc):
            return JSONResponse({'detail': '请求参数格式无效，请检查必填字段'}, status_code=422)

        @web.exception_handler(ValueError)
        async def invalid(request, exc):
            return JSONResponse({'detail': str(exc)}, status_code=400)

        @web.exception_handler(PermissionError)
        async def forbidden(request, exc):
            return JSONResponse({'detail': str(exc)}, status_code=403)

        @web.middleware('http')
        async def boundaries(request, call_next):
            if request.method not in ('GET', 'HEAD', 'OPTIONS'):
                if request.headers.get('origin') not in (None, f'{request.url.scheme}://{request.url.netloc}'):
                    return JSONResponse({'detail': '请求来源无效'}, status_code=403)
                try:
                    if int(request.headers.get('content-length', '0')) > 65536:
                        return JSONResponse({'detail': '请求正文过大'}, status_code=413)
                except ValueError:
                    return JSONResponse({'detail': '请求长度无效'}, status_code=400)
                chunks, length = [], 0
                async for chunk in request.stream():
                    length += len(chunk)
                    if length > 65536:
                        return JSONResponse({'detail': '请求正文过大'}, status_code=413)
                    chunks.append(chunk)
                request._body = b''.join(chunks)
            response = await call_next(request)
            response.headers['Cache-Control'] = 'no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            response.headers['Referrer-Policy'] = 'same-origin'
            response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
            return response

        def auth(request: Request):
            session = self.passwords.session(request.cookies.get(self.passwords.cookie_name, ''))
            if request.method not in ('GET', 'HEAD'):
                self.passwords._require_csrf(request.headers.get('x-csrf-token'), session['csrf_token'])
            if self.needs_setup():
                raise PermissionError('请先设置独立的平台管理员密码')
            return session

        def session_response(result, request):
            response = JSONResponse({'csrf_token': result['csrf_token'], 'expires_at': result['expires_at'], 'password_setup': self.needs_setup()})
            response.set_cookie(self.passwords.cookie_name, result['session_token'], httponly=True,
                                secure=request.url.scheme == 'https', samesite='strict', path='/platform', max_age=86400)
            return response

        # Aggregate capacity belongs to the platform, never a club-selected scope.
        from .storage_api import mount_storage_api
        mount_storage_api(web, self.directory.root, auth, self.clock)

        @web.get('/platform/api/migration-guide')
        def migration_guide(current=Depends(auth)):
            """Download the operator runbook without exposing any private settings."""
            return FileResponse(root.parent / 'docs' / 'SYSTEM_MIGRATION.zh-CN.md',
                                media_type='text/markdown; charset=utf-8',
                                filename='GatherSpace-Migration.zh-CN.md')

        @web.get('/platform')
        @web.get('/platform/')
        def page():
            return FileResponse(root / 'static' / 'platform.html')

        @web.post('/platform/auth/login')
        def login(data: dict, request: Request):
            self.bootstrap_password()
            return session_response(self.passwords.login(data.get('password'), request.client.host if request.client else 'unknown'), request)

        @web.get('/platform/auth/session')
        def session(request: Request):
            result = self.passwords.session(request.cookies.get(self.passwords.cookie_name, ''))
            return {k: v for k, v in result.items() if k != 'principal'} | {'password_setup': self.needs_setup()}

        @web.post('/platform/auth/password')
        def password(data: dict, request: Request):
            token = request.cookies.get(self.passwords.cookie_name, '')
            # Setup must not leave the two administrator entrances sharing a password.
            with connect(self.apps['default'].state.passwords.path) as db:
                original = db.execute('SELECT * FROM password_credentials WHERE id=1').fetchone()
            if self.needs_setup() and self.passwords._verify(data.get('new_password'), original):
                raise ValueError('请为平台管理员使用一个不同的密码')
            self.passwords.change(token, data.get('current_password'), data.get('new_password'), request.headers.get('x-csrf-token'))
            with connect(self.directory.path, True) as db:
                db.execute("INSERT OR REPLACE INTO platform_meta VALUES('password_setup','0')")
            response = JSONResponse({'ok': True})
            response.delete_cookie(self.passwords.cookie_name, path='/platform')
            return response

        @web.post('/platform/auth/logout')
        def logout(request: Request):
            self.passwords.logout(request.cookies.get(self.passwords.cookie_name, ''), request.headers.get('x-csrf-token'))
            response = JSONResponse({'ok': True})
            response.delete_cookie(self.passwords.cookie_name, path='/platform')
            return response

        @web.get('/platform/api/clubs')
        def clubs(current=Depends(auth)):
            return {'clubs': self.directory.list(), 'sports': self.directory.rules.sports()}

        @web.post('/platform/api/clubs')
        async def create(data: dict, current=Depends(auth)):
            PasswordAuth._password(data.get('password'))
            club = self.directory.create(data)
            try:
                child = self.app_for(club['id'])
                child.state.passwords.set_initial(data['password'])
                club = self.directory.status(club['id'], 'active')
                await self.activate(club['id'])
            except BaseException:
                self.directory.status(club['id'], 'failed')
                raise
            return club

        @web.patch('/platform/api/clubs/{club_id}')
        def update(club_id: str, data: dict, current=Depends(auth)):
            return self.directory.update(club_id, data)

        @web.delete('/platform/api/clubs/{club_id}')
        async def archive(club_id: str, current=Depends(auth)):
            self.directory.get(club_id)
            result = self.directory.status(club_id, 'archived')
            await self.deactivate(club_id)
            return result

        @web.post('/platform/api/clubs/{club_id}/restore')
        async def restore(club_id: str, current=Depends(auth)):
            club = self.directory.get(club_id)
            if club['status'] not in ('active', 'archived'):
                raise ValueError('俱乐部初始化未完成，请先检查服务记录')
            result = self.directory.status(club_id, 'active')
            await self.activate(club_id)
            return result

        @web.post('/platform/api/clubs/{club_id}/password')
        def reset_password(club_id: str, data: dict, current=Depends(auth)):
            child = self.app_for(club_id)
            child.state.passwords.reset(data.get('password'))
            with connect(self.directory.path, True) as db:
                self.directory.audit(db, 'club.password', club_id, {})
            return {'ok': True}

        @web.post('/platform/api/clubs/{club_id}/enter')
        def enter(club_id: str, request: Request, current=Depends(auth)):
            if self.directory.get(club_id)['status'] != 'active':
                raise ValueError('俱乐部已停用')
            child = self.app_for(club_id)
            result = child.state.passwords.issue_session()
            response = JSONResponse({'url': self.directory.prefix(club_id) + '/admin'})
            response.set_cookie(child.state.passwords.cookie_name, result['session_token'], httponly=True,
                                secure=request.url.scheme == 'https', samesite='strict', path=self.directory.prefix(club_id) + '/', max_age=86400)
            with connect(self.directory.path, True) as db:
                self.directory.audit(db, 'club.enter', club_id, {})
            return response

        @web.get('/platform/api/clubs/{club_id}/members')
        def members(club_id: str, current=Depends(auth)):
            from .people import People
            child = self.app_for(club_id)
            ctx = child.state.platform.workspace_context(actor='platform-admin', is_admin=True, source='system')
            return {'members': [{'user_id': m['user_id'], 'name': m['name'], 'roles': m['roles']} for m in People(ctx, self.clock).list() if m['status'] == 'approved']}

        @web.put('/platform/api/clubs/{club_id}/admins')
        def admins(club_id: str, data: dict, current=Depends(auth)):
            from .people import People
            selected = data.get('user_ids')
            if not isinstance(selected, list) or len(selected) > 100 or any(not isinstance(x, str) for x in selected):
                raise ValueError('请选择俱乐部管理员')
            child = self.app_for(club_id)
            ctx = child.state.platform.workspace_context(actor='platform-admin', is_admin=True, source='system')
            people = People(ctx, self.clock)
            people.set_administrators(selected)
            with connect(self.directory.path, True) as db:
                self.directory.audit(db, 'club.admins', club_id, {'count': len(set(selected))})
            return {'ok': True}

        @web.get('/platform/api/rules')
        def rules(current=Depends(auth)):
            return {'rules': self.directory.rules.list(history=True), 'sports': self.directory.rules.sports()}

        @web.post('/platform/api/rules')
        def save_rule(data: dict, current=Depends(auth)):
            return self.directory.rules.save(data)

        @web.get('/platform/api/audit')
        def audit(current=Depends(auth)):
            with connect(self.directory.path) as db:
                return {'records': [dict(r) for r in db.execute('SELECT * FROM platform_audit ORDER BY id DESC LIMIT 200')]}

        return web


class ClubRouting:
    def __init__(self, app, hub):
        self.app, self.hub = app, hub

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        path = scope['path']
        if path == '/clubs/public':
            response = JSONResponse({'clubs': [{'id': c['id'], 'name': c['name'], 'admin_url': c['admin_url']} for c in self.hub.directory.list(active_only=True)]}, headers={'Cache-Control': 'no-store'})
            return await response(scope, receive, send)
        if path == '/platform' or path.startswith('/platform/'):
            return await self.hub.web(scope, receive, send)
        club_id = 'default'
        shared_callback = re.fullmatch(r'/(?:kingsoft/callback|webhooks)/([a-f0-9]{32})/[^/]+', path)
        if shared_callback:
            # Bot UUID ownership selects a club; the selected app still verifies
            # the token, active bot, channel credentials and physical group.
            club_id = self.hub.directory.owner('bot', shared_callback[1]) or 'default'
        match = re.match(r'^/c/([a-f0-9]{32})(/.*)?$', path)
        if path.startswith('/c/'):
            if not match:
                return await JSONResponse({'detail': '俱乐部不存在'}, status_code=404)(scope, receive, send)
            club_id = match[1]
        try:
            club = self.hub.directory.get(club_id)
        except ValueError:
            return await JSONResponse({'detail': '俱乐部不存在'}, status_code=404)(scope, receive, send)
        if club['status'] != 'active' and (club_id != 'default' or path not in ('/', '/admin', '/guide', '/guide/admin', '/guide/member', '/healthz') and not path.startswith('/static/')):
            return await JSONResponse({'detail': '俱乐部已停用，请选择其他俱乐部'}, status_code=410)(scope, receive, send)
        if club_id == 'default':
            return await self.app(scope, receive, send)
        child = await self.hub.activate(club_id)
        prefix = '/c/' + club_id
        forwarded = dict(scope, path=path if shared_callback else path[len(prefix):] or '/',
                         root_path=scope.get('root_path', '') + ('' if shared_callback else prefix))
        forwarded['raw_path'] = forwarded['path'].encode('utf-8')

        async def scoped_send(message):
            if message['type'] == 'http.response.start':
                headers = []
                host = dict(scope.get('headers', [])).get(b'host', b'').decode('latin1')
                for key, value in message.get('headers', []):
                    if key.lower() == b'location':
                        target = urlsplit(value.decode('latin1'))
                        local = not target.netloc or (target.netloc == host and target.scheme == scope.get('scheme', 'http'))
                        if local and target.path.startswith('/') and not target.path.startswith(prefix + '/'):
                            value = urlunsplit(target._replace(path=prefix + target.path)).encode('latin1')
                    headers.append((key, value))
                message = dict(message, headers=headers)
            await send(message)

        return await child(forwarded, receive, scoped_send)
