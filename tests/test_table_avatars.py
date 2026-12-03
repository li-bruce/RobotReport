"""Robot-owned avatar settings and conservative identity decoration in actual PNGs."""
import io
from dataclasses import replace
import pytest
from PIL import Image
from app.db import connect
from app.member_workspace import MemberWorkspace
from app.table_avatars import TableAvatars
from app.table_images import render_pages
from tests.test_member_hub import hub


def portrait(hub,user='member1'):
    body=io.BytesIO();Image.new('RGB',(80,80),(250,10,170)).save(body,'PNG')
    return MemberWorkspace(replace(hub[3],actor=user,is_admin=False,source='member'),hub[6]).save_avatar(body.getvalue())


def directory(hub,index=0):
    platform,bot=hub[1],hub[5][index]
    ctx=platform.context_for_channel(bot['channels'][0]['id'])
    with connect(ctx.db_path) as db:return TableAvatars(ctx,db)


def test_setting_is_opt_in_per_robot_and_updates_actual_images(hub):
    portrait(hub);platform,admin,bots=hub[1],hub[2],hub[5]
    assert not bots[0]['show_member_avatars']
    assert not directory(hub).paths
    saved=platform.update(admin,bots[0]['id'],{'show_member_avatars':True})
    assert saved['show_member_avatars']
    avatars=directory(hub);assert set(avatars.paths)=={'小林'}
    assert not directory(hub,1).paths
    image=Image.open(io.BytesIO(next(render_pages(['姓名','名额'],[['小林','正式']],avatars=avatars))))
    assert (250,10,170) in image.getdata()
    for header in ['姓名','甲方','乙方','成员（等级）','搭档组合','对手个人']:
        assert any(picture is not None for _,picture in avatars.runs(header,'小林（3级）'))
    assert not any(picture is not None for _,picture in avatars.runs('说明','小林'))
    platform.update(admin,bots[0]['id'],{'show_member_avatars':False})
    assert not directory(hub).paths


def test_ambiguous_names_guests_missing_and_broken_avatars_stay_text(hub):
    portrait(hub);platform,admin,bots=hub[1],hub[2],hub[5]
    platform.update(admin,bots[0]['id'],{'show_member_avatars':True})
    avatars=directory(hub)
    for text in ['小林（访客）','小林（小周代报名）','小林+1','大名小林']:
        assert not any(image is not None for _,image in avatars.runs('姓名',text))
    with connect(hub[3].db_path,True) as db:db.execute("UPDATE profiles SET name='小林' WHERE user_id='member2'")
    assert not directory(hub).paths
    with connect(hub[3].db_path,True) as db:db.execute("UPDATE profiles SET name='小周' WHERE user_id='member2'")
    avatars=directory(hub);avatars.paths['小林'].write_bytes(b'broken image')
    assert avatars.portrait('小林') is None
    assert next(render_pages(['姓名'],[['小林']],avatars=avatars)).startswith(b'\x89PNG')


def test_avatar_paths_are_local_and_preference_requires_real_boolean(hub):
    portrait(hub);platform,admin,bots=hub[1],hub[2],hub[5]
    for bad in ['true',1,None,[]]:
        with pytest.raises(ValueError):platform.update(admin,bots[0]['id'],{'show_member_avatars':bad})
        with pytest.raises(ValueError):platform.create(admin,{'name':'invalid','show_member_avatars':bad})
    platform.update(admin,bots[0]['id'],{'show_member_avatars':True})
    with connect(hub[3].db_path,True) as db:db.execute("UPDATE member_avatars SET filename='../outside.png'")
    assert not directory(hub).paths
