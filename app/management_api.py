"""Organization APIs kept separate from transport and tournament execution."""
from fastapi import APIRouter, Depends, UploadFile, File
from fastapi.responses import Response
from .db import connect
from .members import Members
from .people import People


def management_router(platform, principal, context, clock):
    router = APIRouter()

    @router.get('/api/workspace')
    def workspace(ctx=Depends(context)):
        with connect(ctx.db_path) as db:
            counts = {'members':db.execute("SELECT COUNT(*) FROM member_records WHERE status='approved'").fetchone()[0],
                      'applications':db.execute("SELECT COUNT(*) FROM member_records WHERE status='pending'").fetchone()[0],
                      'unregistered':db.execute("SELECT COUNT(*) FROM member_records WHERE status='unregistered'").fetchone()[0],
                      'venues':db.execute('SELECT COUNT(*) FROM venues WHERE id NOT IN (SELECT venue_id FROM venue_deletions)').fetchone()[0]}
        from .clubs import club_info
        club = club_info(platform.root)
        return {'name':club['name'],'club':club,'architecture_version':3,'counts':counts}

    @router.get('/api/club')
    def club(ctx=Depends(context)):
        from .clubs import club_info
        return club_info(platform.root)

    @router.get('/api/sport-rules')
    def sport_rules(ctx=Depends(context)):
        from .sport_rules import for_club
        catalog, club = for_club(platform.root)
        if catalog is None:
            return {'rules': [], 'sports': []}
        return {'rules': catalog.list(club['sport_ids']), 'sports': [s for s in catalog.sports() if s['id'] in club['sport_ids']], 'default_sport': club['default_sport']}

    @router.get('/api/roles')
    def roles(ctx=Depends(context)):
        return People(ctx,clock).role_directory()

    @router.put('/api/members/{user_id}/roles')
    def set_roles(user_id:str,data:dict,ctx=Depends(context)):
        return People(ctx,clock).set_roles(user_id,data.get('roles'))

    @router.get('/api/registration-applications')
    def applications(user_id:str=None,ctx=Depends(context)):
        return People(ctx,clock).applications(user_id)

    @router.get('/api/identity-notices')
    def identity_notices(limit:int=50,ctx=Depends(context)):
        ctx.require('member.manage')
        from .identity_notifications import IdentityNotifications
        return {'notices':IdentityNotifications(platform,clock).list(limit)}

    @router.post('/api/identity-notices/{event_id}/retry')
    def retry_identity_notice(event_id:str,ctx=Depends(context)):
        ctx.require('member.manage')
        from .identity_notifications import IdentityNotifications
        return IdentityNotifications(platform,clock).retry(event_id,ctx.actor)

    @router.get('/api/guests')
    def guests(ctx=Depends(context)):
        return People(ctx,clock).guests()

    @router.get('/api/member-imports/template')
    def import_template(ctx=Depends(context)):
        from .member_imports import MemberImports
        return Response(MemberImports(ctx,clock).template(),media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':'attachment; filename="members-template.csv"'})

    @router.post('/api/member-imports/preview')
    async def preview_import(file:UploadFile=File(...),ctx=Depends(context)):
        from .member_imports import MemberImports
        try:
            content=await file.read(2*1024*1024+1)
            if len(content)>2*1024*1024:
                raise ValueError('名册文件不能超过2MiB')
            return MemberImports(ctx,clock).preview(content,file.filename or 'members.csv')
        finally:
            await file.close()

    @router.post('/api/member-imports/commit')
    def commit_import(data:dict,ctx=Depends(context)):
        from .member_imports import MemberImports
        return MemberImports(ctx,clock).commit(data.get('token'))

    @router.post('/api/member-imports/matches')
    def resolve_import_matches(data:dict,ctx=Depends(context)):
        from .member_imports import MemberImports
        return MemberImports(ctx,clock).resolve(data.get('token'),data.get('choices'))

    @router.get('/api/member-imports/records')
    def imported_records(status:str=None,ctx=Depends(context)):
        from .member_imports import MemberImports
        return MemberImports(ctx,clock).list(status)

    @router.post('/api/member-imports/reconcile')
    def reconcile_imported_records(data:dict,ctx=Depends(context)):
        from .member_imports import MemberImports
        if type(data.get('commit',False)) is not bool:raise ValueError('确认参数无效')
        return MemberImports(ctx,clock).reconcile(data.get('record_ids'),commit=data.get('commit',False))

    @router.get('/api/member-imports/invite-channels')
    def registration_invite_channels(ctx=Depends(context)):
        from .registration_invites import RegistrationInvites
        return RegistrationInvites(platform,ctx,clock).channels()

    @router.post('/api/member-imports/invite-preview')
    def registration_invite_preview(data:dict,ctx=Depends(context)):
        from .registration_invites import RegistrationInvites
        return RegistrationInvites(platform,ctx,clock).preview(data)

    @router.post('/api/member-imports/invite')
    def registration_invite(data:dict,ctx=Depends(context)):
        from .registration_invites import RegistrationInvites
        return RegistrationInvites(platform,ctx,clock).send(data)

    @router.patch('/api/member-imports/records/{record_id}')
    def update_imported_record(record_id:int,data:dict,ctx=Depends(context)):
        from .member_imports import MemberImports
        return MemberImports(ctx,clock).update(record_id,data)

    @router.get('/api/channels')
    def channels(user=Depends(principal)):
        return platform.list_channels(user)

    @router.get('/api/groups')
    def groups(user=Depends(principal)):
        from .bot_groups import BotGroups
        return {'groups':BotGroups(platform).list(user)}

    @router.post('/api/groups')
    def create_group(data:dict,user=Depends(principal)):
        from .bot_groups import BotGroups
        return BotGroups(platform).save(user,data)

    @router.patch('/api/groups/{group_id}')
    def update_group(group_id:str,data:dict,user=Depends(principal)):
        from .bot_groups import BotGroups
        return BotGroups(platform).save(user,data,group_id)

    @router.delete('/api/groups/{group_id}')
    def remove_group(group_id:str,user=Depends(principal)):
        from .bot_groups import BotGroups
        return BotGroups(platform).remove(user,group_id)

    @router.get('/api/bots/{bot_id}/channels')
    def bot_channels(bot_id:str,include_archived:bool=False,user=Depends(principal)):
        return platform.list_channels(user,bot_id,include_archived=include_archived)

    @router.post('/api/bots/{bot_id}/channels')
    def create_channel(bot_id:str,data:dict,user=Depends(principal)):
        return platform.save_channel(user,bot_id,data)

    @router.patch('/api/bots/{bot_id}/channels/{channel_id}')
    def update_channel(bot_id:str,channel_id:str,data:dict,user=Depends(principal)):
        return platform.save_channel(user,bot_id,data,channel_id)

    @router.delete('/api/bots/{bot_id}/channels/{channel_id}')
    def remove_channel(bot_id:str,channel_id:str,user=Depends(principal)):
        return platform.archive_channel(user,bot_id,channel_id)

    def validate_channels(ids,venue_id,kind='large'):
        if not isinstance(ids,list) or len(ids)>100 or any(not isinstance(x,str) for x in ids):
            raise ValueError('请选择有效的群通道列表')
        for channel_id in set(ids):
            ctx = platform.context_for_channel(channel_id)
            from .feedback import require as require_feedback
            require_feedback(ctx, 'daily_event' if kind=='daily' else 'large_event')
            if (ctx.venue_restricted or ctx.venue_ids) and venue_id not in ctx.venue_ids:
                raise ValueError('所选群通道未开通赛事所在场地')
        return list(dict.fromkeys(ids))

    @router.get('/api/tournaments/{event_id}/organization')
    def organization(event_id:int,ctx=Depends(context)):
        from .event_management import EventManagement
        return EventManagement(ctx,clock).get_organization(event_id)

    @router.put('/api/tournaments/{event_id}/organization')
    def save_organization(event_id:int,data:dict,ctx=Depends(context)):
        from .event_management import EventManagement
        from .tournaments import Tournaments
        event = Tournaments(ctx,clock).get(event_id)
        return EventManagement(ctx,clock).save_organization(event_id,data,
            channel_validator=lambda ids,venue_id: validate_channels(ids,venue_id,event['kind']))

    return router
