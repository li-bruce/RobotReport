"""Club-scoped event media, indexed labels and member-owned collections."""
import hashlib
import io
import json
import re
import unicodedata
from datetime import datetime
from PIL import Image, ImageOps
from .db import connect, stamp, audit
from .members import Members
from .media import Media
from .service import Service
from .competitions import TournamentService


def tags(value):
    if isinstance(value, str):value=re.split(r'[,，、\n]',value)
    if not isinstance(value,list) or len(value)>20:raise ValueError('标签最多20个')
    result=[]
    for item in value:
        if not isinstance(item,str):raise ValueError('标签须为文字')
        item=unicodedata.normalize('NFKC',item).strip().lstrip('#').strip().casefold()
        if not item:continue
        if len(item)>40 or any(ord(c)<32 for c in item):raise ValueError('每个标签最多40字')
        if item not in result:result.append(item)
    return result


class EventArchive:
    def __init__(self,ctx,clock):
        self.ctx,self.clock=ctx,clock
        Members(ctx,clock).require_approved(allow_admin=ctx.source!='member',bot_access=False)
        self.engine=TournamentService(ctx.db_path)
        self.media=Media(ctx,clock)
        self._events={};self._access=set()
        with connect(ctx.db_path) as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS event_media_meta(
              media_id TEXT PRIMARY KEY REFERENCES media(id),visibility TEXT NOT NULL DEFAULT 'participants',
              captured_at TEXT NOT NULL DEFAULT '',sha256 TEXT NOT NULL DEFAULT '',version INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS event_media_tags(
              media_id TEXT NOT NULL REFERENCES media(id),tag TEXT NOT NULL,PRIMARY KEY(media_id,tag));
            CREATE INDEX IF NOT EXISTS event_media_tag_lookup ON event_media_tags(tag,media_id);
            CREATE INDEX IF NOT EXISTS media_event_lookup ON media(tournament_id,created_at,id);
            CREATE TABLE IF NOT EXISTS member_media_collection(
              scope_id TEXT NOT NULL,user_id TEXT NOT NULL,media_id TEXT NOT NULL REFERENCES media(id),
              note TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
              PRIMARY KEY(scope_id,user_id,media_id));
            CREATE TABLE IF NOT EXISTS member_media_tags(
              scope_id TEXT NOT NULL,user_id TEXT NOT NULL,media_id TEXT NOT NULL REFERENCES media(id),tag TEXT NOT NULL,
              PRIMARY KEY(scope_id,user_id,media_id,tag));
            CREATE INDEX IF NOT EXISTS member_media_tag_lookup ON member_media_tags(scope_id,user_id,tag,media_id);
            ''')
            from .daily_media import ensure_schema
            ensure_schema(db)

    def event(self,event_id,*,manage=False,allow_club=False):
        if event_id not in self._events:self._events[event_id]=self.engine.get(event_id)
        event=self._events[event_id]
        access=(event_id,manage,allow_club)
        if access in self._access:return event
        if str(event['chat_id'])!=self.ctx.scope_id or event['status']=='deleted':
            raise PermissionError('此赛事档案暂不可访问')
        service=self.media.service
        service.venue(event['venue_id']);service.assert_event_scope(event)
        permissions=self.engine.permissions(event,self.ctx.actor,self.ctx.can('event.manage'),self.clock())
        if manage:
            if not permissions['manage']:raise PermissionError('仅赛事负责人或赛事管理员可以整理原素材')
        elif not allow_club and not (permissions['manage'] or permissions['coordinate'] or permissions['score'] or
                 any(p['user_id']==self.ctx.actor and not p['guest_index'] for p in event['participants'])):
            raise PermissionError('仅本赛事参赛者和工作人员可以访问此资料')
        self._access.add(access)
        return event

    def get(self,media_id,*,manage=False):
        row=self.media.get(media_id)
        source=None
        if row['tournament_id'] is None:
            from .daily_media import DailyMedia
            source=DailyMedia(self.ctx,self.clock,self).entry(media_id,manage)
        with connect(self.ctx.db_path) as db:
            meta=db.execute('SELECT * FROM event_media_meta WHERE media_id=?',(media_id,)).fetchone()
        meta=dict(meta) if meta else {'visibility':'participants','captured_at':'','sha256':'','version':0}
        event=source or self.event(row['tournament_id'],manage=manage,allow_club=not manage and meta['visibility']=='club')
        return row|meta, event

    def metadata(self,media_id,data):
        if self.media.get(media_id)['tournament_id'] is None:
            from .daily_media import DailyMedia
            return DailyMedia(self.ctx,self.clock,self).metadata(media_id,data)
        if not isinstance(data,dict) or set(data)-{'tags','caption','visibility','captured_at','expected_version'}:
            raise ValueError('素材信息字段无效')
        row,event=self.get(media_id,manage=True)
        labels=tags(data.get('tags',[]));caption=data.get('caption',row['caption'])
        if not isinstance(caption,str) or len(caption)>500:raise ValueError('说明最多500字')
        visibility=data.get('visibility',row['visibility'])
        if visibility not in ('participants','club'):raise ValueError('请选择参赛人员或全体会员可见')
        captured=data.get('captured_at',row['captured_at'])
        if not isinstance(captured,str) or len(captured)>40:raise ValueError('拍摄时间无效')
        if captured:
            try:datetime.fromisoformat(captured)
            except ValueError:raise ValueError('拍摄时间无效') from None
        digest=row['sha256'] or hashlib.sha256(self.media.download_path(row).read_bytes()).hexdigest()
        with connect(self.ctx.db_path,True) as db:
            current=db.execute('SELECT version FROM event_media_meta WHERE media_id=?',(media_id,)).fetchone()
            expected=data.get('expected_version')
            if expected is not None and (type(expected) is not int or expected!=(current[0] if current else 0)):
                raise ValueError('素材已被更新，请刷新后重试')
            db.execute('''INSERT INTO event_media_meta VALUES(?,?,?,?,1) ON CONFLICT(media_id) DO UPDATE SET
                visibility=excluded.visibility,captured_at=excluded.captured_at,sha256=excluded.sha256,version=event_media_meta.version+1''',
                (media_id,visibility,captured,digest))
            db.execute('UPDATE media SET caption=? WHERE id=?',(caption,media_id))
            db.execute('DELETE FROM event_media_tags WHERE media_id=?',(media_id,))
            db.executemany('INSERT INTO event_media_tags VALUES(?,?)',[(media_id,t) for t in labels])
            audit(db,self.ctx.actor,'event.media.metadata',{'event_id':event['id'],'media_id':media_id,'tags':labels,'visibility':visibility})
        return self.record(media_id)

    def record(self,media_id):
        row,event=self.get(media_id)
        result={k:row[k] for k in ('id','name','mime','kind','size','tournament_id','caption','created_at','visibility','captured_at','version')}
        with connect(self.ctx.db_path) as db:
            labels=[r[0] for r in db.execute('SELECT tag FROM event_media_tags WHERE media_id=? ORDER BY tag',(media_id,))]
            own=db.execute('SELECT note,created_at FROM member_media_collection WHERE scope_id=? AND user_id=? AND media_id=?',
                           (self.ctx.scope_id,self.ctx.actor,media_id)).fetchone()
            personal=[r[0] for r in db.execute('SELECT tag FROM member_media_tags WHERE scope_id=? AND user_id=? AND media_id=? ORDER BY tag',
                                             (self.ctx.scope_id,self.ctx.actor,media_id))]
        daily=event['kind']=='daily_media'
        return result|{'event_title':event['title'],'event_kind':event['kind'],'event_date':event['date'],
                       'source_kind':'daily' if daily else 'event',
                       **({'owner_name':event['owner_name'],'auto_tags':event['auto_tags'],
                           'custom_tags':[tag for tag in labels if tag not in event['auto_tags']],
                           'groups':event['groups'],'venue_name':event['venue_name'],'session':event['snapshot'],
                           'can_manage':event['can_manage']} if daily else {}),
                       'tags':labels,'collected':bool(own),'personal_tags':personal,'note':own['note'] if own else '',
                       'collected_at':own['created_at'] if own else '',
                       'url':f'/member/media/{media_id}/content','thumbnail_url':f'/member/media/{media_id}/thumbnail' if row['kind']=='image' else ''}

    def collect(self,media_id,data):
        if not isinstance(data,dict) or set(data)-{'selected','tags','note'}:raise ValueError('个人收录字段无效')
        self.get(media_id)
        selected=data.get('selected',True)
        if type(selected) is not bool:raise ValueError('请选择是否收录')
        labels=tags(data.get('tags',[]));note=data.get('note','')
        if not isinstance(note,str) or len(note)>300:raise ValueError('个人备注最多300字')
        key=(self.ctx.scope_id,self.ctx.actor,media_id);at=stamp(self.clock())
        with connect(self.ctx.db_path,True) as db:
            db.execute('DELETE FROM member_media_tags WHERE scope_id=? AND user_id=? AND media_id=?',key)
            if selected:
                db.execute('''INSERT INTO member_media_collection VALUES(?,?,?,?,?,?) ON CONFLICT(scope_id,user_id,media_id)
                    DO UPDATE SET note=excluded.note,updated_at=excluded.updated_at''',(*key,note,at,at))
                db.executemany('INSERT INTO member_media_tags VALUES(?,?,?,?)',[(*key,t) for t in labels])
            else:db.execute('DELETE FROM member_media_collection WHERE scope_id=? AND user_id=? AND media_id=?',key)
        return {'message':'已收录到个人历史' if selected else '已移出个人历史','item':self.record(media_id)}

    def library(self,event_id=None,*,collected=False,daily=False,tag='',kind='',offset=0,limit=24,date_from='',date_to='',group_id=None,timeline=False):
        """Page only authorized media; timeline uses capture/activity date, then a stable ID."""
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=60:raise ValueError('分页参数无效')
        if kind not in ('','image','video','file'):raise ValueError('素材类型无效')
        labels=tags(tag)
        if event_id is None and not collected and not daily:raise ValueError('请选择赛事、日常相册或我的收录')
        from .service import day_value
        for value in (date_from,date_to):
            if value:day_value(value)
        if date_from and date_to and date_from>date_to:raise ValueError('开始日期不能晚于结束日期')
        if group_id is not None and (type(group_id) is not int or group_id<1):raise ValueError('组别无效')
        if event_id is not None:self.event(event_id,allow_club=True)
        query="""SELECT m.id,m.tournament_id,COALESCE(meta.visibility,'participants') AS visibility FROM media m
            LEFT JOIN event_media_meta meta ON meta.media_id=m.id LEFT JOIN daily_media d ON d.media_id=m.id
            LEFT JOIN tour_events event ON event.id=m.tournament_id
            WHERE (m.tournament_id IS NOT NULL OR (d.scope_id=? AND d.status='active' AND
              (?=1 OR d.owner_id=? OR meta.visibility='club' OR (meta.visibility='groups' AND EXISTS(
                SELECT 1 FROM daily_media_groups dg JOIN member_group_links mg ON mg.group_id=dg.group_id
                WHERE dg.media_id=m.id AND mg.chat_id=? AND mg.user_id=?)))))"""
        values=[self.ctx.scope_id,int(self.ctx.can('event.manage')),self.ctx.actor,self.ctx.scope_id,self.ctx.actor]
        if daily:query+=' AND d.media_id IS NOT NULL'
        date_column=("COALESCE(NULLIF(SUBSTR(meta.captured_at,1,10),''),d.activity_date,NULLIF(event.date,''),SUBSTR(m.created_at,1,10))"
                     if timeline else 'COALESCE(d.activity_date,SUBSTR(m.created_at,1,10))')
        if date_from:query+=' AND '+date_column+'>=?';values.append(date_from)
        if date_to:query+=' AND '+date_column+'<=?';values.append(date_to)
        if group_id is not None:
            query+=' AND EXISTS(SELECT 1 FROM daily_media_groups filter_group WHERE filter_group.media_id=m.id AND filter_group.group_id=?)';values.append(group_id)
        if event_id is not None:query+=' AND m.tournament_id=?';values.append(event_id)
        if collected:
            query+=' AND EXISTS(SELECT 1 FROM member_media_collection c WHERE c.media_id=m.id AND c.scope_id=? AND c.user_id=?)'
            values.extend((self.ctx.scope_id,self.ctx.actor))
        if kind:query+=' AND m.kind=?';values.append(kind)
        for label in labels:
            query+=''' AND (EXISTS(SELECT 1 FROM event_media_tags t WHERE t.media_id=m.id AND t.tag=?) OR
                EXISTS(SELECT 1 FROM member_media_tags p WHERE p.media_id=m.id AND p.scope_id=? AND p.user_id=? AND p.tag=?))'''
            values.extend((label,self.ctx.scope_id,self.ctx.actor,label))
        ordering=date_column+' DESC,m.id' if timeline else 'm.created_at DESC,m.id'
        with connect(self.ctx.db_path) as db:candidates=list(db.execute(query+' ORDER BY '+ordering,values))
        ids=[]
        for row in candidates:
            try:
                if row['tournament_id'] is not None:self.event(row['tournament_id'],allow_club=row['visibility']=='club')
                ids.append(row['id'])
            except (PermissionError,ValueError):continue
        facets=set()
        with connect(self.ctx.db_path) as db:
            for start in range(0,len(ids),400):
                page=ids[start:start+400];placeholders=','.join('?' for _ in page)
                facets.update(r[0] for r in db.execute('SELECT DISTINCT tag FROM event_media_tags WHERE media_id IN ('+placeholders+')',page))
                facets.update(r[0] for r in db.execute('SELECT DISTINCT tag FROM member_media_tags WHERE scope_id=? AND user_id=? AND media_id IN ('+placeholders+')',
                                                     (self.ctx.scope_id,self.ctx.actor,*page)))
        rows=[self.record(media_id) for media_id in ids[offset:offset+limit]]
        return {'rows':rows,'count':len(ids),'offset':offset,'limit':limit,'tags':sorted(facets)}

    def content(self,media_id,thumbnail=False):
        row,_=self.get(media_id);path=self.media.download_path(row)
        if not thumbnail:return path,row
        if row['kind']!='image':raise ValueError('此素材不是照片')
        with Image.open(path) as image:
            image=ImageOps.exif_transpose(image).convert('RGB');image.thumbnail((640,640));out=io.BytesIO();image.save(out,'JPEG',quality=82)
        return out.getvalue(),row
