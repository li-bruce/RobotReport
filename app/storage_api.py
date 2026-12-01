"""Platform-only capacity settings, mounted with the platform auth dependency."""
import sqlite3
from fastapi import Depends, HTTPException

from .db import now
from .storage import StorageQuota


def mount_storage_api(web, root, auth, clock=now):
    """Mount aggregate storage APIs; ``auth`` must validate platform login + CSRF."""
    @web.get('/platform/api/storage')
    def status(current=Depends(auth)):
        try:
            return StorageQuota(root, clock).status()
        except (sqlite3.Error, OSError):
            raise HTTPException(503, '暂时无法读取存储状态，请检查数据目录后重试') from None

    @web.patch('/platform/api/storage')
    def configure(data: dict, current=Depends(auth)):
        try:
            return StorageQuota(root, clock).configure(data, actor='platform-admin')
        except (sqlite3.Error, OSError):
            raise HTTPException(503, '暂时无法保存或读取存储设置，请刷新后重试') from None
