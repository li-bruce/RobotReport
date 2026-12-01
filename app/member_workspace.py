"""Self-service member views; identities always come from the session."""
import hashlib
import io
import json
import secrets
from datetime import timedelta
from PIL import Image, ImageOps
from .db import connect, stamp
from .members import Members
from .membership_terms import MembershipTerms
from .profile_changes import ProfileChanges
from .service import Service, session_time


class MemberWorkspace:
    def __init__(self, ctx, clock):
        self.ctx, self.clock = ctx, clock
        self.people = Members(ctx, clock)
        self.people.require_approved(allow_admin=False, bot_access=False)
        with connect(ctx.db_path, True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS member_avatars(
                scope_id TEXT NOT NULL,user_id TEXT NOT NULL,filename TEXT NOT NULL,updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id,user_id))''')
            db.execute('CREATE INDEX IF NOT EXISTS registrations_member_history ON registrations(chat_id,user_id)')

    def profile(self):
        person = self.people.get()
        fields = ('name','gender','phone','level','requested_level','level_status','groups','group_ids',
                  'status','created_at','submitted_at','reviewed_at','show_level')
        result = {key: person.get(key) for key in fields}
        with connect(self.ctx.db_path) as db:
            avatar = db.execute('SELECT filename FROM member_avatars WHERE scope_id=? AND user_id=?',
                                (self.ctx.scope_id,self.ctx.actor)).fetchone()
        requests=ProfileChanges(self.ctx,self.clock)
        with connect(self.ctx.db_path) as db:
            draft=db.execute("SELECT changes_json FROM member_profile_requests WHERE scope_id=? AND user_id=? AND status='pending'",(self.ctx.scope_id,self.ctx.actor)).fetchone()
        return result | {'avatar_version':avatar['filename'][:-4] if avatar else '',
                         'membership':MembershipTerms(self.ctx,self.clock).summary(),
                         'terms':MembershipTerms(self.ctx,self.clock).list(),
                         'available_groups':requests.groups(),'draft':json.loads(draft[0]) if draft else {},
                         'requests':requests.list()}

    def save_profile(self, data):
        if not isinstance(data,dict) or set(data)-{'name','gender','phone','level','group_ids','show_level'}:
            raise ValueError('资料字段无效')
        fields = {key:value for key,value in data.items() if key!='show_level'}
        changes = ProfileChanges(self.ctx,self.clock)
        # Visibility and the reviewed request commit together.
        with connect(self.ctx.db_path,True) as db:
            result = changes.submit(fields,db=db,allow_unchanged=True) if fields else None
            if 'show_level' in data:self.people.set_level_visibility(data['show_level'],db=db)
        return {'message':'资料申请已提交，等待审核' if result else '已保存','profile':self.profile()}

    def cancel_profile(self):
        ProfileChanges(self.ctx,self.clock).cancel()
        return {'message':'已撤回资料申请','profile':self.profile()}

    def activities(self, date_from=None, date_to=None, status=None, offset=0, limit=30):
        from .service import day_value, registration_name
        if date_from:day_value(date_from)
        if date_to:day_value(date_to)
        if date_from and date_to and date_from>date_to:raise ValueError('开始日期不能晚于结束日期')
        if status not in (None,'all','active','cancelled','upcoming','ongoing','past'):raise ValueError('活动状态无效')
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:raise ValueError('分页参数无效')
        with connect(self.ctx.db_path) as db:
            rows=db.execute('''SELECT r.*,s.date,s.start,s.end,NULL AS number,s.name AS session_name,s.venue_id,s.venue_name
                FROM registrations r JOIN sessions s ON s.id=r.session_id
                WHERE r.chat_id=? AND r.user_id=? ORDER BY s.date DESC,s.start DESC,r.guest_index,r.id''',
                (self.ctx.scope_id,self.ctx.actor)).fetchall()
        person=self.people.get();result=[]
        for source in rows:
            row=dict(source);saved=json.loads(row.get('session_snapshot') or '{}')
            view={key:saved.get(key,row.get(key)) for key in ('date','start','end','number','venue_id','venue_name')}
            view['session_name']=saved.get('name') or row['session_name']
            phase='past' if session_time(view,'end')<=self.clock() else 'ongoing' if session_time(view,'start')<=self.clock() else 'upcoming'
            if date_from and view['date']<date_from or date_to and view['date']>date_to:continue
            if status in ('active','cancelled') and row['status']!=status:continue
            if status in ('upcoming','ongoing','past') and (phase!=status or row['status']!='active'):continue
            result.append(view|{'session_id':row['session_id'],'guest_index':row['guest_index'],
                               'name':registration_name(row,person['name']),'guest_name':row['guest_name'],
                               'status':row['status'],'phase':phase,'can_cancel':row['status']=='active' and phase!='past',
                               'updated_at':row['updated_at']})
        if status in ('ongoing','upcoming'):result.sort(key=lambda row:(row['date'],row['start'],row['guest_index']))
        return {'count':len(result),'offset':offset,'limit':limit,'rows':result[offset:offset+limit]}

    def matches(self, date_from=None, date_to=None, offset=0, limit=30):
        from .casual import CasualMatches
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:raise ValueError('分页参数无效')
        engine=CasualMatches(self.ctx,self.clock)
        rows=engine.history(self.ctx.actor,date_from,date_to)['matches']
        stats=engine.statistics(self.ctx.actor,date_from,date_to)
        def clean(value):
            if isinstance(value,list):return [clean(item) for item in value]
            if isinstance(value,dict):return {key:clean(item) for key,item in value.items() if key not in ('user_id','guest_id','created_by')}
            return value
        return clean({'count':len(rows),'offset':offset,'limit':limit,'rows':rows[offset:offset+limit],'statistics':stats})

    def events(self):
        from .competitions import TournamentService
        with connect(self.ctx.db_path) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='tour_events'").fetchone():return []
            ids=[row[0] for row in db.execute('''SELECT DISTINCT e.id FROM tour_events e JOIN tour_participants p ON p.tournament_id=e.id
                WHERE e.chat_id=? AND p.user_id=? AND p.guest_index=0 AND e.status NOT IN ('deleted','cancelled')
                ORDER BY e.date DESC,e.id DESC LIMIT 100''',(self.ctx.scope_id,self.ctx.actor))]
        engine=TournamentService(self.ctx.db_path,initialize=False);result=[]
        for event_id in ids:
            event=engine.get(event_id)
            own={p['id'] for p in event['participants'] if p['user_id']==self.ctx.actor and not p['guest_index']}
            matches=[{'number':m['number'],'side_a':m['side_a_name'],'side_b':m['side_b_name'],
                      'status':m['status'],'scores':m['scores'],'winner':('a' if m['winner']==(m.get('side_a') or {}).get('id') else 'b') if m['winner'] else ''}
                     for m in event['matches'] if any(own.intersection((m.get(side) or {}).get('members',[])) for side in ('side_a','side_b'))]
            result.append({key:event[key] for key in ('id','title','date','kind','format','status')}|{'matches':matches})
        return result

    def overview(self):
        rows=self.activities(status='ongoing',limit=8)['rows']+self.activities(status='upcoming',limit=8)['rows']
        # Aggregate independently of the paginated activity list.
        with connect(self.ctx.db_path) as db:
            counts=db.execute('''SELECT COUNT(*),SUM(r.guest_index>0),SUM(r.status='cancelled')
                FROM registrations r WHERE r.chat_id=? AND r.user_id=?''',(self.ctx.scope_id,self.ctx.actor)).fetchone()
            trend=[dict(row) for row in db.execute('''SELECT s.date,COUNT(*) AS count FROM registrations r JOIN sessions s ON s.id=r.session_id
                WHERE r.chat_id=? AND r.user_id=? AND r.guest_index=0 AND r.status='active' AND s.date>=? AND s.date<=?
                GROUP BY s.date ORDER BY s.date''',(self.ctx.scope_id,self.ctx.actor,(self.clock().date()-timedelta(days=29)).isoformat(),self.clock().date().isoformat()))]
        stats=self.matches(limit=1)['statistics']
        return {'profile':self.profile(),'summary':{'registrations':counts[0],'guests':counts[1] or 0,
                    'cancelled':counts[2] or 0,'played':stats['played'],'wins':stats['wins'],'losses':stats['losses'],'win_rate':stats['win_rate']},
                'trend':trend,'upcoming':sorted((row for row in rows if row['status']=='active' and row['phase']!='past'),key=lambda row:(row['date'],row['start']))[:8]}

    def save_avatar(self, content):
        if not content or len(content)>4*1024*1024:raise ValueError('请选择4MB以内的PNG、JPEG或WebP图片')
        try:
            with Image.open(io.BytesIO(content)) as picture:
                if picture.format not in ('PNG','JPEG','WEBP') or picture.width*picture.height>16_000_000:raise ValueError()
                picture.load();picture=ImageOps.exif_transpose(picture).convert('RGB')
                picture=ImageOps.fit(picture,(512,512));out=io.BytesIO();picture.save(out,format='PNG',optimize=True)
        except Exception as exc:raise ValueError('图片无法读取，请选择PNG、JPEG或WebP照片') from exc
        folder=self.ctx.root/'avatars';folder.mkdir(exist_ok=True)
        name=hashlib.sha256(out.getvalue()+secrets.token_bytes(16)).hexdigest()+'.png';path=folder/name
        path.write_bytes(out.getvalue())
        try:
            with connect(self.ctx.db_path,True) as db:
                old=db.execute('SELECT filename FROM member_avatars WHERE scope_id=? AND user_id=?',(self.ctx.scope_id,self.ctx.actor)).fetchone()
                db.execute('INSERT INTO member_avatars VALUES(?,?,?,?) ON CONFLICT(scope_id,user_id) DO UPDATE SET filename=excluded.filename,updated_at=excluded.updated_at',
                           (self.ctx.scope_id,self.ctx.actor,name,stamp(self.clock())))
        except BaseException:
            path.unlink(missing_ok=True);raise
        if old:(folder/old['filename']).unlink(missing_ok=True)
        return {'message':'头像已更新','avatar_version':name[:-4]}

    def avatar(self):
        with connect(self.ctx.db_path) as db:
            row=db.execute('SELECT filename FROM member_avatars WHERE scope_id=? AND user_id=?',(self.ctx.scope_id,self.ctx.actor)).fetchone()
        if not row:raise ValueError('尚未设置头像')
        path=self.ctx.root/'avatars'/row['filename']
        if not path.is_file():raise ValueError('头像暂不可用，请重新上传')
        return path
