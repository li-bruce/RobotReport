"""Member event archives with explicit daily/large categories and no private IDs."""
from .db import connect
from .event_archive import EventArchive


class MemberEvents:
    def __init__(self,ctx,clock):
        self.ctx,self.clock=ctx,clock
        self.archive=EventArchive(ctx,clock)

    def list(self,kind=''):
        if kind not in ('','daily','large'):raise ValueError('赛事分类无效')
        with connect(self.ctx.db_path) as db:
            ids=[r[0] for r in db.execute('''SELECT DISTINCT e.id FROM tour_events e LEFT JOIN tour_participants p ON p.tournament_id=e.id
                WHERE e.chat_id=? AND (e.creator=? OR (p.user_id=? AND p.guest_index=0) OR EXISTS(
                  SELECT 1 FROM json_each(e.staff) s WHERE json_extract(s.value,'$.user_id')=?))
                AND e.status<>'deleted' AND (?='' OR e.kind=?) ORDER BY e.date DESC,e.id DESC''',
                (self.ctx.scope_id,self.ctx.actor,self.ctx.actor,self.ctx.actor,kind,kind))]
        result=[]
        for event_id in ids:
            try:result.append(self.detail(event_id,summary=True))
            except PermissionError:continue
        return result

    def detail(self,event_id,summary=False):
        event=self.archive.event(event_id)
        own={p['id'] for p in event['participants'] if p['user_id']==self.ctx.actor and not p['guest_index']}
        people={p['id']:p['name']+('（代报）' if p.get('guest_index') else '') for p in event['participants']}
        def name(side):return ' / '.join(people.get(pid,'待完善姓名') for pid in (side or {}).get('members',[])) or '待定'
        def mine(match):return any(own.intersection((match.get(side) or {}).get('members',[])) for side in ('side_a','side_b'))
        matches=[{'number':m['number'],'stage':m['stage'],'round':m['round'],'group':m.get('group_id',''),
                  'side_a':name(m['side_a']),'side_b':name(m['side_b']),'mine':mine(m),
                  'status':m['status'],'scores':m['scores'],
                  'winner':('a' if m['winner']==(m.get('side_a') or {}).get('id') else 'b') if m['winner'] else '',
                  'scheduled_at':m.get('scheduled_at'),'court':m.get('court','')}
                 for m in event['matches'] if not summary or mine(m)]
        options=event['options'];org=event['organization']
        with connect(self.ctx.db_path) as db:
            venue=db.execute('SELECT name FROM venues WHERE id=?',(event['venue_id'],)).fetchone()
            media_count=db.execute('SELECT COUNT(*) FROM media WHERE tournament_id=?',(event_id,)).fetchone()[0]
        result={k:event[k] for k in ('id','title','date','kind','format','status','participant_count','completed_matches')}
        result.update(matches=matches,venue_name=(options.get('session_snapshot') or {}).get('venue_name') or (venue[0] if venue else ''),
                      discipline=options.get('discipline','doubles'),doubles_category=options.get('doubles_category','open'),
                      media_count=media_count,champions=[name(c) for c in event['champion']],
                      rules=org.get('rules_text') or event.get('rules',''),description=org.get('description',''),
                      meeting_instructions=org.get('meeting_instructions',''),
                      registration_open=event.get('registration_open'),registration_close=event.get('registration_close'),
                      created_at=event['created_at'],updated_at=event['updated_at'])
        if not summary:
            result['groups']=[{'name':g.get('id',g.get('name','')),'teams':[{'name':name(t),'mine':bool(own.intersection(t['members']))} for t in g['entrants']]} for g in event['groups']]
            result['standings']=[{k:r[k] for k in ('rank','group_id','played','won','lost','point_diff')}|
                                 {'name':' / '.join(people.get(pid,'待完善姓名') for pid in r['members']),
                                  'mine':bool(own.intersection(r['members']))} for r in event['standings']]
            result['participants']=[{'name':p['name'],'status':p['status'],'mine':p['id'] in own,'is_proxy':bool(p.get('guest_index'))} for p in event['participants']]
        return result
