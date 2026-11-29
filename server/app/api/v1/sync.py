"""文档同步接口。

与 v1.1 的差别：**去掉了 doc_key 查询参数**，改由当前登录用户派生。
这不是顺手清理，而是隔离的核心 —— 只要客户端能指定要读哪个 key，
任何鉴权都形同虚设。
"""

from fastapi import APIRouter

from app.api.deps import CurrentUser, DbDep
from app.crud import sync as crud
from app.schemas import SyncDoc, SyncPush, SyncVersion

router = APIRouter()


@router.get("", response_model=SyncDoc, summary="拉取当前账号的整份文档")
def pull(user: CurrentUser, db: DbDep):
    """返回 {version, payload}。首次调用自动建空文档，不会 404。"""
    doc = crud.read_document(db, user.id)
    return crud.document_view(doc)


@router.put("", response_model=SyncDoc, summary="推送当前账号的整份文档（乐观锁）")
def push(body: SyncPush, user: CurrentUser, db: DbDep):
    """base_version 与服务器不一致时返回 409，details 里带着服务器当前内容。"""
    doc = crud.write_document(
        db,
        user_id=user.id,
        payload=body.payload,
        base_version=body.base_version,
        device=body.device,
        force=body.force,
    )
    return crud.document_view(doc)


@router.get("/version", response_model=SyncVersion, summary="只查版本号（轻量轮询）")
def version(user: CurrentUser, db: DbDep):
    return crud.list_versions(db, user.id)