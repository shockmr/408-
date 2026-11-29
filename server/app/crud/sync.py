"""文档同步 CRUD（按账号隔离）。

同步语义（乐观锁 / CAS）：
  1. 客户端先 GET /sync 拿到 {version, payload}
  2. 本地改动后 PUT /sync {base_version, payload, device}
  3. 服务端在同一个事务里校验 base_version == 当前 version
     - 相等 → version+1 写入，返回新版本
     - 不等 → 409，并回传服务器的当前版本与 payload

**隔离的关键改动**：doc_key 不再由客户端传入。
v1.1 的接口有 `?doc_key=xxx` 查询参数，等于让调用方自己挑要读谁的数据 ——
加了账号体系还留着它，隔离就是纸糊的。现在一律由当前登录用户的 id 派生：

    doc_key = f"u:{user_id}"

服务端不再接受任何"我要读哪个 key"的输入，想越权也无从表达。
"""

import datetime as dt
import json
import logging

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.crud.base import commit_or_rollback
from app.models import Document

logger = logging.getLogger(__name__)

MAX_PAYLOAD_BYTES = 8 * 1024 * 1024  # 8MB：整份文档（不含附件二进制）远小于此

# 上线账号体系前那份无归属的数据，仅用于认领，不参与正常读写
LEGACY_DOC_KEY = "default"


def doc_key_for(user_id: int) -> str:
    """账号 → 文档键。集中一处派生，避免各路由各写一份从而写歪。"""
    return f"u:{user_id}"


def _get_or_create(db: Session, user_id: int) -> Document:
    key = doc_key_for(user_id)
    doc = db.scalar(select(Document).where(Document.doc_key == key))
    if doc is None:
        doc = Document(doc_key=key, user_id=user_id, version=0, payload="{}", synced_at=None)
        db.add(doc)
        db.flush()
    return doc


def read_document(db: Session, user_id: int) -> Document:
    """首次调用自动建该账号的空文档，避免前端第一次拉取就 404。"""
    doc = _get_or_create(db, user_id)
    commit_or_rollback(db)
    db.refresh(doc)
    return doc


def document_view(doc: Document) -> dict:
    """出参：payload 解析成对象返回，前端拿到就能直接用。

    不回 user_id / doc_key —— 客户端不需要，也没必要暴露内部命名规则。
    """
    try:
        payload = json.loads(doc.payload) if doc.payload else None
    except json.JSONDecodeError:
        # 库里的 JSON 坏掉不能让整个接口 500，返回 None 让前端走初始化流程
        logger.error("文档 %s 的 payload 不是合法 JSON，按空文档返回", doc.doc_key)
        payload = None
    return {
        "version": doc.version,
        "payload": payload,
        "updated_by": doc.updated_by,
        "synced_at": doc.synced_at,
        "updated_at": doc.updated_at,
    }


def write_document(
    db: Session,
    *,
    user_id: int,
    payload: dict,
    base_version: int,
    device: str | None = None,
    force: bool = False,
) -> Document:
    """写入当前账号的整份文档。

    force=True 用于"我确认用我这台设备的版本覆盖服务器"（冲突弹窗里选了覆盖）。
    此时忽略 base_version，直接把 version 抬到 current+1。
    """
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    size = len(text.encode("utf-8"))
    if size > MAX_PAYLOAD_BYTES:
        from app.core.errors import BusinessRuleError

        raise BusinessRuleError(f"文档体积 {size / 1024 / 1024:.1f}MB 超过 8MB 上限")

    doc = _get_or_create(db, user_id)
    db.flush()

    # 兜底：万一历史遗留行没带 user_id，这里补上，防止别的账号读到
    if doc.user_id != user_id:
        doc.user_id = user_id

    if not force and base_version != doc.version:
        raise ConflictError(
            f"文档已被其他设备更新（服务器 v{doc.version}，你提交的基于 v{base_version}）",
            details={
                "server_version": doc.version,
                "base_version": base_version,
                "server_payload": json.loads(doc.payload) if doc.payload else None,
                "updated_by": doc.updated_by,
                "synced_at": doc.synced_at.isoformat() if doc.synced_at else None,
            },
        )

    # 时间一律存 UTC：建表的 server_default=func.now() 在 SQLite 下是 UTC，
    # 若这里用 datetime.now()（本地时间），同一条记录里 created_at 与
    # synced_at 会差出时区偏移，前端"最后同步于…"就会错几小时。
    now = dt.datetime.now(dt.UTC).replace(tzinfo=None)

    target_version = doc.version if force else base_version

    # 条件 UPDATE：WHERE 里带 version，并发下只有一个能拿到 rowcount=1。
    # 再加 user_id 条件，杜绝"同一个 key 被别人写"的极端情况。
    result = db.execute(
        update(Document)
        .where(
            Document.id == doc.id,
            Document.version == target_version,
            Document.user_id == user_id,
        )
        .values(
            payload=text,
            version=target_version + 1,
            updated_by=device,
            synced_at=now,
        )
    )

    if result.rowcount == 0:
        db.rollback()
        fresh = db.scalar(select(Document).where(Document.doc_key == doc_key_for(user_id)))
        raise ConflictError(
            "写入冲突：你读取之后文档又被改动了，请重新拉取后再提交",
            details={
                "server_version": fresh.version if fresh else None,
                "base_version": base_version,
                "server_payload": json.loads(fresh.payload) if fresh and fresh.payload else None,
            },
        )

    commit_or_rollback(db)
    return db.scalar(select(Document).where(Document.doc_key == doc_key_for(user_id)))


def list_versions(db: Session, user_id: int) -> dict:
    """轻量探测：只回版本号和时间，供前端轮询判断"要不要拉全量"。"""
    doc = db.scalar(select(Document).where(Document.doc_key == doc_key_for(user_id)))
    if doc is None:
        raise NotFoundError("文档尚未初始化")
    return {
        "version": doc.version,
        "updated_by": doc.updated_by,
        "synced_at": doc.synced_at,
    }


# ---------------------------------------------------------------------------
# 遗留数据认领
# ---------------------------------------------------------------------------


def legacy_document_exists(db: Session) -> bool:
    """是否还存在无归属的旧文档（前端据此显示"认领"入口）。"""
    row = db.scalar(
        select(Document).where(
            Document.doc_key == LEGACY_DOC_KEY, Document.user_id.is_(None)
        )
    )
    return row is not None


def claim_legacy_document(db: Session, user_id: int) -> Document:
    """把旧的 'default' 文档改挂到当前账号名下。

    只允许认领一次：改完 doc_key 就变了，第二次调用自然找不到。
    """
    from app.models import DocumentOwner

    claimed = db.scalar(select(DocumentOwner).where(DocumentOwner.doc_key == LEGACY_DOC_KEY))
    if claimed is not None:
        raise ConflictError(
            "这份遗留数据已被认领过了",
            details={"claimed_by_email": None if claimed.claimed_by else None},
        )

    doc = db.scalar(
        select(Document).where(
            Document.doc_key == LEGACY_DOC_KEY, Document.user_id.is_(None)
        )
    )
    if doc is None:
        raise NotFoundError("没有可认领的遗留数据")

    # 目标账号可能已经用过（先登录写了自己的数据）。不覆盖：直接丢掉更危险，
    # 所以明确报错，让用户先导出自己那份再决定。
    existing = db.scalar(select(Document).where(Document.doc_key == doc_key_for(user_id)))
    if existing is not None and existing.version > 0:
        raise ConflictError(
            "你的账号已有数据，无法直接认领遗留数据。请先导出当前数据再试。",
        )

    if existing is not None:
        db.delete(existing)
        db.flush()

    doc.doc_key = doc_key_for(user_id)
    doc.user_id = user_id
    db.add(DocumentOwner(doc_key=LEGACY_DOC_KEY, claimed_by=user_id, note="首次认领"))
    commit_or_rollback(db)
    return doc