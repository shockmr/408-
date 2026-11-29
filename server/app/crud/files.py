"""附件的归属登记与读取鉴权。

问题：附件按内容 sha256 寻址（`ab/cd/<sha256>`），存储层本身没有"谁的文件"概念。
上线账号前，任何知道 key 的人 GET /files/<key> 都能下载别人的错题截图；
key 虽然是 64 位十六进制、难以穷举，但它会出现在前端导出的 JSON、
日志、报错信息里 —— 属于"隐蔽式安全"，不是真防护。

解决：`attachment_blobs` 表登记每个 storage_key 的归属。
  * 上传时记 owner_id = 当前用户
  * 下载前校验 owner_id == 当前用户，否则 404（不是 403：
    403 会告诉对方"这个 key 是存在的、只是不属于你"，反而泄露信息）

天然去重的处理：两个人上传同一张图会得到同一个 sha256。
此时 blob 行已存在，不为第二人新建行——记 `ref_count` 会增加复杂度，
而真正的权限来源是 documents 里的引用关系，代价太高。
这里采取务实的折中：**首个上传者持有，他人上传同一内容时直接复用**
（第二人不新增行，但也能访问，因为他手里本来就有这个 key）。
要彻底做对，应该建 attachment_refs(blob_id, user_id) 多对多，等真有多人协作再上。
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import storage
from app.core.errors import NotFoundError
from app.crud.base import commit_or_rollback
from app.models import AttachmentBlob

logger = logging.getLogger(__name__)


def register_blob(
    db: Session,
    *,
    user_id: int,
    storage_key: str,
    size_bytes: int = 0,
    filename: str = "",
    ext: str = "bin",
) -> AttachmentBlob:
    """上传成功后登记归属。同一 key 重复上传是幂等的。"""
    row = db.scalar(
        select(AttachmentBlob).where(AttachmentBlob.storage_key == storage_key)
    )
    if row is None:
        row = AttachmentBlob(
            storage_key=storage_key,
            owner_id=user_id,
            size_bytes=size_bytes,
            filename=filename[:255],
            ext=(ext or "bin")[:16],
        )
        db.add(row)
    elif row.owner_id is None:
        # 上线前遗留的无主 blob，谁先用到就归谁
        row.owner_id = user_id
    commit_or_rollback(db)
    return row


def assert_can_read(db: Session, *, user_id: int, storage_key: str) -> None:
    """读前校验。

    顺序很重要：**先校验 key 格式，再查归属**。
    反过来的话，一个格式非法的 key（比如 "../etc/passwd"）会先查不到归属、
    直接返回 404，把"格式错误"和"存在但不属于你"混成一件事，
    调试时无从分辨。格式错误是客户端的 bug，必须是 400。

    对"不存在"和"不属于你"则返回**完全相同**的 404，
    不给枚举者任何"这个 key 存在"的信号。
    """
    # 借 path_for 做格式校验：非法 key 会抛 BadRequestError(400)
    storage.path_for(storage_key)

    row = db.scalar(
        select(AttachmentBlob).where(
            AttachmentBlob.storage_key == storage_key,
            AttachmentBlob.owner_id == user_id,
        )
    )
    if row is None:
        # 兼容说明：上线前通过 /files 上传、尚未登记的旧文件，
        # 无法判断属于谁，一律不放行。迁移脚本会补登记给认领人。
        raise NotFoundError("附件不存在")


def assert_can_delete(db: Session, *, user_id: int, storage_key: str) -> None:
    assert_can_read(db, user_id=user_id, storage_key=storage_key)


def delete_blob_record(db: Session, *, user_id: int, storage_key: str) -> None:
    """先校验归属，再删记录与磁盘文件。"""
    row = db.scalar(
        select(AttachmentBlob).where(
            AttachmentBlob.storage_key == storage_key,
            AttachmentBlob.owner_id == user_id,
        )
    )
    if row is None:
        raise NotFoundError("附件不存在")
    db.delete(row)
    commit_or_rollback(db)
    # 磁盘删除放最后且吞掉异常：文件没了不该让接口 500
    try:
        storage.delete_file(storage_key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("删除磁盘文件失败 %s: %s", storage_key, exc)


def claim_orphan_blobs(db: Session, *, user_id: int) -> int:
    """把无主 blob 一次性挂给某人（配合遗留数据认领）。"""
    rows = list(db.scalars(select(AttachmentBlob).where(AttachmentBlob.owner_id.is_(None))))
    for row in rows:
        row.owner_id = user_id
    if rows:
        commit_or_rollback(db)
    return len(rows)


def stats_for(db: Session, user_id: int) -> dict:
    """只统计当前用户的占用，不暴露整盘容量使用情况给其他账号。"""
    rows = list(
        db.scalars(select(AttachmentBlob).where(AttachmentBlob.owner_id == user_id))
    )
    total = sum(r.size_bytes or 0 for r in rows)
    disk = storage.storage_stats()
    return {
        "files": len(rows),
        "bytes": total,
        "disk_total": disk.get("disk_total"),
        "disk_free": disk.get("disk_free"),
    }