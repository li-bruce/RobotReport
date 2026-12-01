"""Aggregate quota, concurrent writes, unchanged business access and alert scope."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import sqlite3

import pytest

from app.clubs import ClubDirectory
from app.db import connect
from app.feedback import enabled
from app.media import Media
from app.messages import Outbox
from app.storage import StorageFull, StorageMonitor, StorageQuota, save_asset, state_root
from app.storage import DISK_WARNING_BYTES, DISK_RESERVE_BYTES
from app.table_images import publish_tables
from tests.test_daily_media import photo, upload
from tests.test_member_hub import hub, login
from tests.test_clubs import hub as platform_hub, new_club

MIB = 1024 ** 2


def settings(quota, **values):
    return quota.configure({'expected_version': quota.status()['settings']['version'], **values})


def fill_to(quota, fraction=.9):
    """External filler represents existing records, never production state."""
    path = quota.root / 'existing-data.bin'
    path.unlink(missing_ok=True)
    status = quota.status()
    path.write_bytes(b'x' * max(0, int(status['settings']['limit_bytes'] * fraction) - status['used_bytes']))
    return path


def test_default_counts_all_clubs_config_databases_media_and_cache(tmp_path):
    quota = StorageQuota(tmp_path)
    assert quota.status()['settings'] == {'limit_bytes': 20 * 1024 ** 3, 'warning_percent': 80, 'cooldown_hours': 24, 'version': 1}
    samples = {'workspace/uploads/file.bin': 17, 'clubs/archived/workspace/avatars/a.png': 23,
               'clubs/archived/config.local.json': 29, 'workspace/tables/a.png': 31,
               'clubs/archived/business.sqlite3': 37, '.env.local': 41}
    for relative, size in samples.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
    status = quota.status()
    assert status['categories']['media'] == 40
    assert status['categories']['configuration'] == 70
    assert status['categories']['cache'] == 31
    assert status['used_bytes'] == sum(status['categories'].values())
    assert 'path' not in status and 'clubs' not in status


def test_club_resolves_installation_and_cannot_spend_separate_quota(tmp_path):
    directory = ClubDirectory(tmp_path)
    club = directory.create({'name': '隔离测试'})
    child = directory.root_for(club['id']);child.mkdir(parents=True)
    directory.bind(child, club['id'])
    context = SimpleNamespace(platform_root=child, root=child/'workspace')
    context.root.mkdir()
    assert state_root(context) == tmp_path
    quota = StorageQuota(tmp_path);settings(quota, limit_bytes=MIB)
    fill_to(quota, 1.01)
    with pytest.raises(StorageFull):save_asset(context, context.root/'new.bin', b'new')
    assert not (child/'storage.sqlite3').exists()


@pytest.mark.parametrize('data',[{'limit_bytes':True}, {'warning_percent':100}, {'cooldown_hours':0},
                                {'limit_bytes':0}, {'limit_bytes':1024**6}, {'unknown':1}])
def test_bad_settings_and_optimistic_revision(tmp_path, data):
    quota=StorageQuota(tmp_path)
    with pytest.raises(ValueError):quota.configure({'expected_version':1,**data})
    settings(quota, warning_percent=90)
    with pytest.raises(ValueError):quota.configure({'expected_version':1,'warning_percent':70})


def test_concurrent_writers_only_one_fits_and_failed_bytes_are_not_reserved(tmp_path):
    quota=StorageQuota(tmp_path);settings(quota,limit_bytes=MIB)
    fill_to(quota, 1 - 15000/MIB)
    def attempt(index):
        try:StorageQuota(tmp_path).write(tmp_path/f'{index}.bin',b'x'*10000);return True
        except StorageFull:return False
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,range(2)))
    assert sorted(results)==[False,True]
    assert quota.status()['used_bytes']<=MIB
    next(path for path in tmp_path.glob('[01].bin')).unlink()
    assert quota.write(tmp_path/'retry.bin',b'x'*10000).is_file()
    with pytest.raises(FileExistsError):quota.write(tmp_path/'retry.bin',b'x')


def test_partial_write_failure_removes_file_before_unlock(tmp_path, monkeypatch):
    quota=StorageQuota(tmp_path)
    original=Path.open
    class Broken:
        def __init__(self,path):self.stream=original(path,'xb')
        def __enter__(self):return self
        def __exit__(self,*args):self.stream.close()
        def write(self,content):self.stream.write(content[:4]);raise OSError('disk failure')
    target=tmp_path/'broken.bin'
    monkeypatch.setattr(Path,'open',lambda path,*a,**k:Broken(path) if path==target else original(path,*a,**k))
    with pytest.raises(OSError):quota.write(target,b'partial-data')
    assert not target.exists()
    quota.write(tmp_path/'ok.bin',b'ok')


def test_independent_processes_share_the_capacity_lock(tmp_path):
    quota=StorageQuota(tmp_path);settings(quota,limit_bytes=MIB);fill_to(quota,1-15000/MIB)
    source='''from pathlib import Path
import sys
from app.storage import StorageQuota, StorageFull
root=Path(sys.argv[1])
try: StorageQuota(root).write(root/(sys.argv[2]+'.bin'), b'x'*10000)
except StorageFull: sys.exit(2)
'''
    def run(index):
        return subprocess.run([sys.executable,'-c',source,str(tmp_path),str(index)],capture_output=True,timeout=40)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,range(2)))
    assert sorted(r.returncode for r in results)==[0,2],[r.stderr.decode(errors='replace') for r in results]
    assert quota.status()['used_bytes']<=MIB


def test_reject_path_escape_and_low_disk_space(tmp_path, monkeypatch):
    quota=StorageQuota(tmp_path)
    with pytest.raises(ValueError):quota.write(tmp_path.parent/'escape.bin',b'x')
    monkeypatch.setattr('app.storage.shutil.disk_usage',lambda _:SimpleNamespace(free=1024))
    with pytest.raises(StorageFull,match='服务器'):quota.write(tmp_path/'disk.bin',b'x')
    assert not (tmp_path/'disk.bin').exists()


def test_full_quota_rejects_daily_event_announcement_avatar_but_keeps_reads_and_retry(hub):
    headers=login(hub);item=upload(hub,headers).json()['item']
    quota=StorageQuota(hub[1].root);settings(quota,limit_bytes=MIB);fill_to(quota,1.05)
    assert upload(hub,headers).status_code==200  # completed idempotent retry needs no new file
    assert upload(hub,headers,request_id='c'*32).status_code==400
    assert hub[4].get('/member/daily-media').json()['count']==1
    assert hub[4].get(item['url']).status_code==200
    assert hub[4].get('/member/sessions',params={'day':'2026-12-02'}).status_code==200
    assert hub[4].post('/member/avatar',content=photo(),headers=headers|{'Content-Type':'image/png'}).status_code==400
    with pytest.raises(StorageFull):Media(hub[3],hub[6]).save('notice.png',photo())
    assert len(list((hub[3].root/'uploads').glob('*.bin')))==1


def test_business_failure_unlinks_uploaded_bytes(hub, monkeypatch):
    import app.media as module
    def fail(*args,**kwargs):raise RuntimeError('database write failed')
    monkeypatch.setattr(module,'audit',fail)
    with pytest.raises(RuntimeError):Media(hub[3],hub[6]).save('notice.png',photo())
    assert not list((hub[3].root/'uploads').glob('*.bin'))


def test_generated_table_falls_back_to_complete_text_at_limit(hub):
    quota=StorageQuota(hub[1].root);settings(quota,limit_bytes=MIB);fill_to(quota,1.05)
    source='|姓名|席位|\n|---|---|\n|小林|正式|'
    with connect(hub[3].db_path,True) as db:
        assert publish_tables(source,hub[3],db,hub[6])==source
        assert db.execute('SELECT COUNT(*) FROM generated_tables').fetchone()[0]==0
    assert not list((hub[3].root/'tables').glob('*.png'))


def managers(hub):
    for bot in hub[5][:2]:hub[1].update(hub[2],bot['id'],{'capabilities':['management','enrollment'],'notification_types':[]})
    hub[1].update(hub[2],hub[5][2]['id'],{'capabilities':['enrollment'],'notification_types':['role_change']})
    return [hub[1].context_for_channel(b['channels'][0]['id']) for b in hub[5]]


def notices(hub):
    with connect(hub[3].db_path) as db:
        return [dict(r) for r in db.execute("SELECT * FROM notification_jobs WHERE notification_type='storage_alert' ORDER BY created_at,dedupe_key")]


def test_warning_uses_management_bots_once_per_group_and_cooldown_recovery(hub):
    contexts=managers(hub)
    assert enabled(contexts[0],'storage_alert') and not enabled(contexts[2],'storage_alert')
    quota=StorageQuota(hub[1].root);settings(quota,limit_bytes=MIB)
    filler=fill_to(quota,.85);at=hub[6]()
    monitor=StorageMonitor(hub[1],hub[6]);monitor.tick(at)
    jobs=notices(hub);assert len(jobs)==1
    with connect(hub[3].db_path) as db:assert db.execute('SELECT COUNT(*) FROM notification_deliveries WHERE job_id=?',(jobs[0]['id'],)).fetchone()[0]==1
    assert sum(len(Outbox(c).list()) for c in contexts)==1
    StorageMonitor(hub[1],hub[6]).tick(at+timedelta(minutes=2))
    assert len(notices(hub))==1
    monitor.tick(at+timedelta(hours=25));assert len(notices(hub))==2
    filler.unlink();monitor.tick(at+timedelta(hours=25,minutes=2))
    assert len(notices(hub))==3 and any('已恢复' in j['text'] for j in notices(hub))
    monitor.tick(at+timedelta(days=3));assert len(notices(hub))==3


def test_escalation_ignores_cooldown_and_revoked_management_blocks_delivery(hub):
    contexts=managers(hub);quota=StorageQuota(hub[1].root);settings(quota,limit_bytes=MIB)
    fill_to(quota,.85);monitor=StorageMonitor(hub[1],hub[6]);monitor.tick()
    fill_to(quota,1.05);monitor.tick(hub[6]()+timedelta(minutes=2))
    assert len(notices(hub))==2 and any('已达上限' in j['text'] for j in notices(hub))
    sender=next(c for c in contexts if Outbox(c).list())
    hub[1].update(hub[2],sender.id,{'capabilities':['enrollment']})
    assert asyncio.run(Outbox(sender).deliver_one(hub[1],at=hub[6]()))=='failed'
    assert Outbox(sender).list()[0]['attempts']==0


def test_restart_retries_same_durable_notice_without_duplicate(hub,monkeypatch):
    from app.notifications import Notifications
    managers(hub);quota=StorageQuota(hub[1].root);settings(quota,limit_bytes=MIB);fill_to(quota,.85)
    original=Notifications.enqueue
    def lose_reply(self,*args,**kwargs):
        original(self,*args,**kwargs)
        raise OSError('lost acknowledgement')
    monkeypatch.setattr(Notifications,'enqueue',lose_reply)
    with pytest.raises(OSError):StorageMonitor(hub[1],hub[6]).tick()
    assert len(notices(hub))==1
    monkeypatch.setattr(Notifications,'enqueue',original)
    StorageMonitor(hub[1],hub[6]).tick(hub[6]()+timedelta(minutes=2))
    assert len(notices(hub))==1
    with quota._connection() as db:assert not db.execute('SELECT pending_key FROM storage_notices').fetchone()[0]


def test_platform_only_api_csrf_and_no_child_club_access(platform_hub):
    app,client,headers=platform_hub
    assert client.get('/platform/api/storage').status_code==200
    current=client.get('/platform/api/storage').json()
    payload={'expected_version':current['settings']['version'],'limit_bytes':3*1024**3,'warning_percent':85}
    assert client.patch('/platform/api/storage',json=payload).status_code==403
    result=client.patch('/platform/api/storage',json=payload,headers=headers)
    assert result.status_code==200 and result.json()['settings']['limit_bytes']==3*1024**3
    club,prefix,child=new_club(platform_hub)
    assert client.get(prefix+'/platform/api/storage').status_code in (403,404)
    client.cookies.clear()
    assert client.get('/platform/api/storage').status_code==403


def test_capacity_inspection_failure_is_reported_without_blocking_business(platform_hub,monkeypatch):
    app,client,headers=platform_hub
    def unavailable(*args,**kwargs):raise sqlite3.OperationalError('synthetic private database path')
    monkeypatch.setattr(StorageQuota,'status',unavailable)
    result=client.get('/platform/api/storage')
    assert result.status_code==503 and 'synthetic private' not in result.text
    assert client.get('/platform/api/clubs').status_code==200


def test_scheduler_capacity_failure_does_not_skip_business_tick(hub,monkeypatch):
    scheduler=hub[0].state.scheduler
    def unavailable(*args,**kwargs):raise sqlite3.OperationalError('synthetic lock')
    monkeypatch.setattr(scheduler.storage_monitor,'tick',unavailable)
    called=[]
    monkeypatch.setattr('app.service.Service.promote_today',lambda self:called.append(True))
    scheduler.tick(hub[6]())
    assert called==[True]


def test_failed_capacity_database_keeps_text_roster_available(hub,monkeypatch):
    def unavailable(*args,**kwargs):raise sqlite3.OperationalError('synthetic lock')
    monkeypatch.setattr(StorageQuota,'write',unavailable)
    source='|姓名|席位|\n|---|---|\n|小林|正式|'
    with connect(hub[3].db_path,True) as db:
        assert publish_tables(source,hub[3],db,hub[6])==source


@pytest.mark.parametrize('free,level',[(DISK_WARNING_BYTES+1,'normal'),(DISK_WARNING_BYTES,'warning'),
                                      (DISK_RESERVE_BYTES+1,'warning'),(DISK_RESERVE_BYTES,'full')])
def test_physical_disk_level_is_independent_of_generous_quota(tmp_path,monkeypatch,free,level):
    quota=StorageQuota(tmp_path)
    monkeypatch.setattr('app.storage.shutil.disk_usage',lambda _:SimpleNamespace(free=free))
    status=quota.status()
    assert status['quota_level']=='normal'
    assert status['disk_level']==status['level']==level
    assert status['limit_reason']==('disk' if level!='normal' else '')
    assert status['effective_remaining_bytes']==max(0,free-DISK_RESERVE_BYTES)


def test_each_upload_preserves_physical_disk_reserve(tmp_path,monkeypatch):
    quota=StorageQuota(tmp_path)
    monkeypatch.setattr('app.storage.shutil.disk_usage',lambda _:SimpleNamespace(free=DISK_RESERVE_BYTES+100))
    with pytest.raises(StorageFull,match='服务器'):quota.write(tmp_path/'too-large.bin',b'x'*101)
    assert not (tmp_path/'too-large.bin').exists()
    assert quota.write(tmp_path/'fits.bin',b'x'*100).stat().st_size==100


def test_disk_alerts_escalate_and_recover_without_quota_being_full(hub,monkeypatch):
    managers(hub);space={'free':DISK_WARNING_BYTES}
    monkeypatch.setattr('app.storage.shutil.disk_usage',lambda _:SimpleNamespace(free=space['free']))
    monitor=StorageMonitor(hub[1],hub[6]);monitor.tick()
    assert len(notices(hub))==1 and '服务器磁盘空间即将用满' in notices(hub)[0]['text']
    assert '存储空间已达上限' not in notices(hub)[0]['text']
    space['free']=DISK_RESERVE_BYTES
    monitor.tick(hub[6]()+timedelta(minutes=2))
    assert len(notices(hub))==2 and any('服务器磁盘空间不足' in row['text'] for row in notices(hub))
    space['free']=DISK_WARNING_BYTES+MIB
    monitor.tick(hub[6]()+timedelta(minutes=4))
    assert len(notices(hub))==3 and any('存储空间已恢复' in row['text'] for row in notices(hub))
