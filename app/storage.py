"""Whole-installation file quota and durable administrative capacity notices.

The configured limit counts all regular files under the runtime state directory,
including inactive clubs, SQLite journals, configuration, media and cache files.
It gates new asset bytes only: bookings, cancellation, authentication and repair
must remain usable when full. All writers serialize check + write on a separate
SQLite lock, so uploads in different clubs/processes cannot spend the same space.
"""
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import json
import os
import shutil
import sqlite3
import stat

from .db import now, stamp

GIB = 1024 ** 3
DEFAULT_LIMIT = 20 * GIB
DEFAULT_WARNING_PERCENT = 80
DISK_WARNING_BYTES = 512 * 1024 ** 2
DISK_RESERVE_BYTES = 128 * 1024 ** 2


class StorageFull(ValueError):
    """A new asset would exceed the installation quota or available disk space."""


class StorageUnavailable(ValueError):
    """A temporary storage failure prevents safely accepting new asset bytes."""


def state_root(context) -> Path:
    """Resolve a trusted business context to its owning installation directory."""
    from .clubs import binding
    root = Path(context.platform_root or context.root).resolve()
    bound = binding(root)
    return bound[0].root if bound else root


def save_asset(context, path: Path | str, content: bytes) -> Path:
    """Write one new validated asset, enforcing the installation-wide quota.

    ``path`` must be an unused file inside the trusted state root. Database
    callers retain responsibility for unlinking it if their business transaction
    fails. No quota reservation survives a failed write or a process restart.
    """
    try:
        return StorageQuota(state_root(context)).write(path, content)
    except (sqlite3.Error, OSError):
        # Infrastructure contention/corruption must fail closed for new bytes,
        # while the route still returns a concise, actionable business error.
        raise StorageUnavailable('暂时无法保存素材，请稍后重试或联系管理员') from None


class StorageQuota:
    """Persist settings and serialize asset growth; never read business records."""

    def __init__(self, root: Path | str, clock=now):
        self.root = Path(root).resolve()
        self.clock = clock
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / 'storage.sqlite3'
        with self._connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS storage_settings(
                  id INTEGER PRIMARY KEY CHECK(id=1),limit_bytes INTEGER NOT NULL,
                  warning_percent INTEGER NOT NULL,cooldown_hours INTEGER NOT NULL,
                  version INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS storage_audit(
                  id INTEGER PRIMARY KEY,actor TEXT NOT NULL,detail TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS storage_notices(
                  club_id TEXT PRIMARY KEY,last_level TEXT NOT NULL DEFAULT 'normal',
                  last_sent TEXT NOT NULL DEFAULT '',sequence INTEGER NOT NULL DEFAULT 0,
                  pending_key TEXT NOT NULL DEFAULT '',pending_level TEXT NOT NULL DEFAULT '');
            ''')
            db.execute('INSERT OR IGNORE INTO storage_settings VALUES(1,?,?,24,1)',
                       (DEFAULT_LIMIT, DEFAULT_WARNING_PERCENT))

    @contextmanager
    def _connection(self, write=False):
        """An independent lock prevents lock-order cycles with business databases."""
        db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def _scan(self) -> tuple[dict[str, int], int, int]:
        """Count bytes without following symlinks/reparse points or reading data."""
        totals = {'database': 0, 'media': 0, 'cache': 0, 'configuration': 0, 'other': 0}
        count = skipped = 0
        stack = [self.root]
        while stack:
            directory = stack.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue  # SQLite journals and expired tables may disappear.
                    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                        skipped += 1
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        stack.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode):
                        path = Path(entry.path)
                        parts = path.relative_to(self.root).parts
                        if '.sqlite' in path.name or path.suffix in ('.db', '.db-wal', '.db-shm'):
                            category = 'database'
                        elif any(part in ('uploads', 'avatars') for part in parts):
                            category = 'media'
                        elif 'tables' in parts:
                            category = 'cache'
                        elif path.suffix == '.json' or path.name.startswith('.env'):
                            category = 'configuration'
                        else:
                            category = 'other'
                        totals[category] += info.st_size
                        count += 1
        return totals, count, skipped

    def _status(self, db):
        settings = dict(db.execute('SELECT * FROM storage_settings WHERE id=1').fetchone())
        settings.pop('id')
        categories, count, skipped = self._scan()
        used = sum(categories.values())
        ratio = used / settings['limit_bytes']
        quota_level = 'full' if ratio >= 1 else 'warning' if ratio * 100 >= settings['warning_percent'] else 'normal'
        free = shutil.disk_usage(self.root).free
        disk_level = 'full' if free <= DISK_RESERVE_BYTES else 'warning' if free <= DISK_WARNING_BYTES else 'normal'
        severity = {'normal': 0, 'warning': 1, 'full': 2}
        level = max((quota_level, disk_level), key=severity.__getitem__)
        reason = 'disk' if disk_level != 'normal' and severity[disk_level] >= severity[quota_level] else 'quota' if quota_level != 'normal' else ''
        remaining = max(0, settings['limit_bytes'] - used)
        return {'settings': settings, 'used_bytes': used, 'remaining_bytes': max(0, settings['limit_bytes'] - used),
                'used_percent': round(ratio * 100, 2), 'level': level, 'categories': categories,
                'quota_level': quota_level, 'disk_level': disk_level, 'limit_reason': reason,
                'effective_remaining_bytes': min(remaining, max(0, free - DISK_RESERVE_BYTES)),
                'disk_warning_bytes': DISK_WARNING_BYTES, 'disk_reserve_bytes': DISK_RESERVE_BYTES,
                'file_count': count, 'excluded_links': skipped, 'disk_free_bytes': free,
                'checked_at': stamp(self.clock())}

    def status(self) -> dict:
        """Return aggregate sizes and settings, without filenames or club details."""
        with self._connection() as db:
            return self._status(db)

    def configure(self, data: dict, actor: str = 'platform-admin') -> dict:
        """Set byte limit, warning percentage and repeated-warning interval.

        ``expected_version`` is required to avoid overwriting another admin's
        edit. Lowering the limit below current usage is allowed and stops new
        uploads; it never deletes data or blocks the repair interface.
        """
        allowed = {'limit_bytes', 'warning_percent', 'cooldown_hours', 'expected_version'}
        if not isinstance(data, dict) or set(data) - allowed or 'expected_version' not in data:
            raise ValueError('存储设置字段无效，请刷新后重试')
        with self._connection(True) as db:
            old = dict(db.execute('SELECT * FROM storage_settings WHERE id=1').fetchone())
            values = {key: data.get(key, old[key]) for key in ('limit_bytes', 'warning_percent', 'cooldown_hours')}
            if type(data['expected_version']) is not int or data['expected_version'] != old['version']:
                raise ValueError('存储设置已修改，请刷新后重试')
            if any(type(value) is not int for value in values.values()):
                raise ValueError('容量和告警阈值须为整数')
            if not 1024 ** 2 <= values['limit_bytes'] <= 1024 ** 5:
                raise ValueError('存储容量须在1MiB至1PiB之间')
            if not 1 <= values['warning_percent'] <= 99 or not 1 <= values['cooldown_hours'] <= 168:
                raise ValueError('告警阈值须为1–99%，重复提醒间隔须为1–168小时')
            db.execute('UPDATE storage_settings SET limit_bytes=?,warning_percent=?,cooldown_hours=?,version=version+1 WHERE id=1', tuple(values.values()))
            db.execute('INSERT INTO storage_audit(actor,detail,created_at) VALUES(?,?,?)',
                       (str(actor)[:120], json.dumps(values), stamp(self.clock())))
        return self.status()

    def write(self, destination: Path | str, content: bytes) -> Path:
        """Create one file atomically with respect to all quota-aware writers.

        The lock is held through the actual write, so bytes are never reserved
        twice. A partial/failed file is removed before releasing it. File names
        are generated by business modules, not accepted directly from users.
        """
        path = Path(destination)
        resolved = path.resolve()
        if resolved == self.root or self.root not in resolved.parents:
            raise ValueError('素材路径超出数据目录')
        for parent in (path, *path.parents):
            if parent == self.root:
                break
            if parent.exists() and (parent.is_symlink() or getattr(parent.stat(follow_symlinks=False), 'st_file_attributes', 0) & 0x400):
                raise ValueError('素材路径不能包含链接')
        with self._connection(True) as db:
            usage = self._status(db)
            if usage['used_bytes'] + len(content) > usage['settings']['limit_bytes']:
                raise StorageFull('存储空间已达上限，请联系管理员调整容量后再上传')
            if usage['disk_free_bytes'] < len(content) + DISK_RESERVE_BYTES:
                raise StorageFull('服务器可用空间不足，请联系管理员后再上传')
            opened = False
            try:
                with resolved.open('xb') as stream:
                    opened = True
                    stream.write(content)
            except BaseException:
                if opened:
                    resolved.unlink(missing_ok=True)
                raise
        return resolved


class StorageMonitor:
    """Check one club's administrative destinations against the global quota."""

    def __init__(self, platform, clock=now):
        self.platform, self.clock = platform, clock
        self.last_check = None

    def tick(self, at: datetime | None = None) -> None:
        """Queue warning/escalation/recovery once, retry safely after restarts.

        No network call occurs here. Existing durable notification/outbox workers
        deliver messages and recheck the management capability before sending.
        Each club receives only aggregate capacity, never another club's data.
        """
        from .bot_capabilities import supports
        from .clubs import binding
        from .notifications import Notifications
        from .time_rules import bind_clock

        at = at or self.clock()
        if self.last_check and (at - self.last_check).total_seconds() < 60:
            return
        self.last_check = at
        contexts = [bind_clock(ctx, lambda: at) for ctx in self.platform.system_contexts()]
        channels = [ctx.channel_id for ctx in contexts if supports(ctx, 'management')
                    and self.platform.channel(ctx.channel_id)['webhook_url']]
        if not channels:
            return
        bound = binding(self.platform.root)
        club_id = bound[1] if bound else 'default'
        quota = StorageQuota(bound[0].root if bound else self.platform.root, lambda: at)
        usage = quota.status()
        level = usage['level']
        with quota._connection(True) as db:
            db.execute('INSERT OR IGNORE INTO storage_notices(club_id) VALUES(?)', (club_id,))
            notice = dict(db.execute('SELECT * FROM storage_notices WHERE club_id=?', (club_id,)).fetchone())
            pending = notice['pending_key']
            superseded = bool(pending and notice['pending_level'] != level)
            if superseded:
                pending = ''  # Do not replay an obsolete warning after recovery.
            if not pending:
                changed = level != notice['last_level']
                elapsed = (at - datetime.fromisoformat(notice['last_sent'])).total_seconds() if notice['last_sent'] else float('inf')
                due = changed or superseded or (level != 'normal' and elapsed >= usage['settings']['cooldown_hours'] * 3600)
                if not due:
                    return
                pending = f"storage:{club_id}:{notice['sequence'] + 1}:{level}"
                db.execute('UPDATE storage_notices SET sequence=sequence+1,pending_key=?,pending_level=? WHERE club_id=?',
                           (pending, level, club_id))
            else:
                level = notice['pending_level']
        if usage['limit_reason'] == 'disk' and level != 'normal':
            title = '服务器磁盘空间不足' if level == 'full' else '服务器磁盘空间即将用满'
            text = f"**{title}**\n\n服务器磁盘剩余 {usage['disk_free_bytes']/1024**2:.0f} MiB；系统数据已用 {usage['used_bytes']/GIB:.2f} GiB。"
        else:
            title = {'warning': '存储空间即将用满', 'full': '存储空间已达上限', 'normal': '存储空间已恢复'}[level]
            text = f"**{title}**\n\n已用 {usage['used_bytes']/GIB:.2f} / {usage['settings']['limit_bytes']/GIB:.2f} GiB（{usage['used_percent']:.1f}%）。"
        if level != 'normal':
            text += '\n\n请平台管理员检查存储容量。' if level == 'warning' else '\n\n新增素材上传已暂停；报名、查询和历史资料仍可使用。'
        result = Notifications(self.platform, lambda: at).enqueue(text, channels, key=pending, notification_type='storage_alert')
        if result['status'] in ('queued', 'partial'):
            # Failed destinations remain visible in the notification history;
            # the next cooldown retry gets a fresh job rather than getting stuck
            # forever on a failed immutable delivery selection.
            with quota._connection(True) as db:
                db.execute("UPDATE storage_notices SET last_level=?,last_sent=?,pending_key='',pending_level='' WHERE club_id=? AND pending_key=?",
                           (level, stamp(at), club_id, pending))
