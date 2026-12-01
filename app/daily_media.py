"""Everyday photos and videos with server-owned identity and historical labels."""
import hashlib
import json
import re
import uuid
from .db import connect,stamp,dumps,audit
from .members import Members
from .media import validate_event_file
from .service import day_value
from .storage import save_asset


def ensure_schema(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS daily_media(
      media_id TEXT PRIMARY KEY REFERENCES media(id),scope_id TEXT NOT NULL,owner_id TEXT NOT NULL,
      owner_name TEXT NOT NULL,activity_date TEXT NOT NULL,venue_id INTEGER,venue_name TEXT NOT NULL DEFAULT '',
      session_id INTEGER,session_json TEXT NOT NULL DEFAULT '{}',auto_tags TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'active',created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS daily_media_date ON daily_media(scope_id,activity_date,media_id);
    CREATE INDEX IF NOT EXISTS daily_media_owner ON daily_media(scope_id,owner_id,media_id);
    CREATE TABLE IF NOT EXISTS daily_media_groups(
      media_id TEXT NOT NULL REFERENCES daily_media(media_id),group_id INTEGER NOT NULL,name TEXT NOT NULL,
      PRIMARY KEY(media_id,group_id));
    CREATE INDEX IF NOT EXISTS daily_media_group ON daily_media_groups(group_id,media_id);
    CREATE TABLE IF NOT EXISTS daily_media_uploads(
      scope_id TEXT NOT NULL,owner_id TEXT NOT NULL,request_id TEXT NOT NULL,signature TEXT NOT NULL,
      media_id TEXT NOT NULL REFERENCES media(id),PRIMARY KEY(scope_id,owner_id,request_id));
    ''')


class DailyMedia:
    def __init__(self,ctx,clock,archive=None):
        self.ctx,self.clock=ctx,clock
        if archive is None:
            from .event_archive import EventArchive
            archive=EventArchive(ctx,clock)
        self.archive=archive;self.people=Members(ctx,clock);self.service=archive.media.service

    def day(self,value=None):
        day=value or self.clock().date().isoformat()
        day_value(day)
        if day>self.clock().date().isoformat():raise ValueError('日常素材日期不能晚于今天')
        return day

    @staticmethod
    def label(prefix,value,identifier=None):
        text=prefix+str(value)
        if len(text)>40:
            tail='…'+(str(identifier) if identifier is not None else '')
            text=text[:40-len(tail)]+tail
        from .event_archive import tags
        return tags([text])[0]

    def options(self,day=None,venue_id=None):
        day=self.day(day);person=self.people.get()
        venues=[{'id':v['id'],'name':v['name']} for v in self.service.venues() if v['active']]
        sessions=[]
        if venue_id is not None:
            self.service.venue(venue_id)
            sessions=[{key:s[key] for key in ('id','number','name','start','end')} for s in self.service.sessions(day,venue_id)]
        return {'day':day,'today':self.clock().date().isoformat(),'groups':person['groups'],'venues':venues,'sessions':sessions,
                'default_visibility':'groups' if person['groups'] else 'owner',
                'auto_tags':['日常',day]+[self.label('组别:',g['name'],g['id']) for g in person['groups']]}

    def _data(self,data):
        from .event_archive import tags
        if not isinstance(data,dict) or set(data)-{'day','venue_id','session_id','caption','tags','visibility','request_id'}:
            raise ValueError('日常素材字段无效')
        day=self.day(data.get('day'));caption=data.get('caption','')
        if not isinstance(caption,str) or len(caption)>500:raise ValueError('说明最多500字')
        labels=tags(data.get('tags',[]))
        visibility=data.get('visibility')
        if visibility is not None and visibility not in ('groups','club','owner'):raise ValueError('请选择同组、全俱乐部或本人可见')
        def integer(value):
            if value in (None,''):return None
            if isinstance(value,str) and re.fullmatch(r'[1-9]\d{0,10}',value):value=int(value)
            if type(value) is not int or value<1:raise ValueError('场地或场次无效')
            return value
        venue_id=integer(data.get('venue_id'));session_id=integer(data.get('session_id'));snapshot={}
        if session_id is not None and venue_id is None:raise ValueError('请先选择场地')
        venue=self.service.venue(venue_id) if venue_id is not None else None
        if session_id is not None:
            session=next((s for s in self.service.sessions(day,venue_id) if s['id']==session_id),None)
            if session is None:raise ValueError('场次不属于所选日期和场地')
            snapshot={key:session[key] for key in ('id','number','name','start','end')}
        request_id=data.get('request_id') or uuid.uuid4().hex
        if not isinstance(request_id,str) or not re.fullmatch(r'[a-f0-9]{32}',request_id):raise ValueError('请重新选择文件后上传')
        return {'day':day,'caption':caption,'labels':labels,'visibility':visibility,'venue_id':venue_id,
                'venue_name':venue['name'] if venue else '', 'session_id':session_id,'snapshot':snapshot,'request_id':request_id}

    def save(self,filename,content,data):
        info=self._data(data)
        name,content,mime,kind=validate_event_file(filename,content)
        if kind not in ('image','video'):raise ValueError('日常相册支持照片和MP4/WebM视频')
        # Derive the retry signature from the submitted intent, not mutable groups.
        intent={key:value for key,value in data.items() if key!='request_id'}
        signature=hashlib.sha256(json.dumps([name,hashlib.sha256(content).hexdigest(),intent],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        folder=self.ctx.root/'uploads';folder.mkdir(exist_ok=True);path=None
        try:
            with connect(self.ctx.db_path,True) as db:
                person=self.people.require_approved(allow_admin=False,bot_access=False,db=db)
                previous=db.execute('SELECT signature,media_id FROM daily_media_uploads WHERE scope_id=? AND owner_id=? AND request_id=?',
                                    (self.ctx.scope_id,self.ctx.actor,info['request_id'])).fetchone()
                if previous:
                    if previous['signature']!=signature:raise ValueError('此上传已提交，请重新选择文件')
                    media_id=previous['media_id']
                else:
                    groups=person['groups'];visibility=info['visibility'] or ('groups' if groups else 'owner')
                    if visibility=='groups' and not groups:visibility='owner'
                    automatic=['日常',info['day']]+[self.label('组别:',g['name'],g['id']) for g in groups]
                    if info['venue_name']:automatic.append(self.label('场地:',info['venue_name'],info['venue_id']))
                    if info['snapshot']:
                        s=info['snapshot'];automatic.extend([self.label('场次:','第'+str(s['number'])+'场'),self.label('时段:',s['start']+'–'+s['end'])])
                    automatic=list(dict.fromkeys(automatic));labels=list(dict.fromkeys(automatic+info['labels']))
                    media_id=uuid.uuid4().hex;path=folder/(media_id+'.bin');save_asset(self.ctx,path,content);at=stamp(self.clock())
                    db.execute('INSERT INTO media VALUES(?,?,?,?,?,?,?,?,?)',(media_id,name,path.name,mime,kind,len(content),None,info['caption'],at))
                    db.execute('INSERT INTO daily_media(media_id,scope_id,owner_id,owner_name,activity_date,venue_id,venue_name,session_id,session_json,auto_tags,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                               (media_id,self.ctx.scope_id,self.ctx.actor,person['name'],info['day'],info['venue_id'],info['venue_name'],info['session_id'],dumps(info['snapshot']),dumps(automatic),at))
                    db.executemany('INSERT INTO daily_media_groups VALUES(?,?,?)',[(media_id,g['id'],g['name']) for g in groups])
                    db.execute('INSERT INTO event_media_meta VALUES(?,?,?,?,1)',(media_id,visibility,info['day'],hashlib.sha256(content).hexdigest()))
                    db.executemany('INSERT INTO event_media_tags VALUES(?,?)',[(media_id,label) for label in labels])
                    db.execute('INSERT INTO member_media_collection VALUES(?,?,?,?,?,?)',(self.ctx.scope_id,self.ctx.actor,media_id,'',at,at))
                    db.execute('INSERT INTO member_media_tags VALUES(?,?,?,?)',(self.ctx.scope_id,self.ctx.actor,media_id,'本人上传'))
                    db.execute('INSERT INTO daily_media_uploads VALUES(?,?,?,?,?)',(self.ctx.scope_id,self.ctx.actor,info['request_id'],signature,media_id))
                    audit(db,self.ctx.actor,'daily.media.upload',{'media_id':media_id,'date':info['day'],'tags':automatic})
        except BaseException:
            if path is not None:path.unlink(missing_ok=True)
            raise
        return {'message':'已上传并收录到个人历史','item':self.archive.record(media_id)}

    def entry(self,media_id,manage=False):
        with connect(self.ctx.db_path) as db:
            row=db.execute('SELECT * FROM daily_media WHERE media_id=? AND scope_id=?',(media_id,self.ctx.scope_id)).fetchone()
            groups=[dict(g) for g in db.execute('SELECT group_id AS id,name FROM daily_media_groups WHERE media_id=? ORDER BY group_id',(media_id,))]
            meta=db.execute('SELECT visibility FROM event_media_meta WHERE media_id=?',(media_id,)).fetchone()
        if not row or row['status']!='active':raise PermissionError('此日常素材暂不可访问')
        manager=self.ctx.actor==row['owner_id'] or self.ctx.can('event.manage')
        if manage and not manager:raise PermissionError('只能整理本人上传的日常素材')
        if not manager:
            visibility=meta['visibility'] if meta else 'owner'
            current=self.people.get()['group_ids']
            if visibility!='club' and not (visibility=='groups' and set(current)&{g['id'] for g in groups}):
                raise PermissionError('此日常素材仅对指定组别或本人开放')
        source=dict(row);source.update(groups=groups,auto_tags=json.loads(row['auto_tags']),snapshot=json.loads(row['session_json']),
                                      can_manage=manager,kind='daily_media',date=row['activity_date'],
                                      title='日常活动'+(' · '+row['venue_name'] if row['venue_name'] else ''))
        return source

    def metadata(self,media_id,data):
        from .event_archive import tags
        if not isinstance(data,dict) or set(data)-{'caption','tags','visibility','expected_version'}:raise ValueError('日常素材信息字段无效')
        row=self.entry(media_id,manage=True);labels=tags(data.get('tags',[]));caption=data.get('caption','')
        if not isinstance(caption,str) or len(caption)>500:raise ValueError('说明最多500字')
        visibility=data.get('visibility')
        if visibility not in ('groups','club','owner'):raise ValueError('请选择同组、全俱乐部或本人可见')
        if visibility=='groups' and not row['groups']:visibility='owner'
        with connect(self.ctx.db_path,True) as db:
            current=db.execute('SELECT version FROM event_media_meta WHERE media_id=?',(media_id,)).fetchone()
            if type(data.get('expected_version')) is not int or data['expected_version']!=current[0]:raise ValueError('素材已更新，请刷新后重试')
            db.execute('UPDATE media SET caption=? WHERE id=?',(caption,media_id))
            db.execute('UPDATE event_media_meta SET visibility=?,version=version+1 WHERE media_id=?',(visibility,media_id))
            db.execute('DELETE FROM event_media_tags WHERE media_id=?',(media_id,))
            db.executemany('INSERT INTO event_media_tags VALUES(?,?)',[(media_id,label) for label in dict.fromkeys(row['auto_tags']+labels)])
            audit(db,self.ctx.actor,'daily.media.metadata',{'media_id':media_id})
        return self.archive.record(media_id)

    def remove(self,media_id):
        row=self.entry(media_id,manage=True)
        with connect(self.ctx.db_path,True) as db:
            db.execute("UPDATE daily_media SET status='removed' WHERE media_id=? AND scope_id=?",(media_id,self.ctx.scope_id))
            audit(db,self.ctx.actor,'daily.media.remove',{'media_id':media_id})
        return {'message':'已移除日常素材'}
