"""API Key 管理接口：签发 / 列表 / 吊销。

三条安全规则，也是这个文件存在的理由：

1. **签发只认浏览器会话**
   用 SessionUser（只接受 Cookie）而非 ApiUser 保护。否则一把泄露的 key
   能自己再签新 key，吊销就永远追不上——这等于把后门做成自动续期。
   SessionUser 会在最前面就把 Authorization 头挡掉，
   所以"key + 浏览器也登录着"这种组合同样被拒。

2. **明文只返回一次**
   POST 的响应里带 plaintext，之后库里只有 sha256。
   丢了就让用户重建，不提供"再显示一次"接口。

3. **只能操作自己的 key**
   revoke 的 where 条件同时带 key_id 和 user_id，
   拿到别人的 key_id 也是 404，不泄露"这个 id 存在"。
"""

import datetime as dt

from fastapi import APIRouter, status

from app.api.deps import DbDep, SessionUser
from app.core.errors import BadRequestError, NotFoundError
from app.crud import apikeys as crud
from app.schemas import ApiKeyCreate, ApiKeyCreatedOut, ApiKeyOut

router = APIRouter()


@router.post(
    "",
    response_model=ApiKeyCreatedOut,
    status_code=status.HTTP_201_CREATED,
    summary="签发一把新 API Key（明文只返回这一次）",
)
def create_key(body: ApiKeyCreate, user: SessionUser, db: DbDep):
    # expires_at 若带时区，统一换成 naive UTC —— 库里存的是 naive
    expires = body.expires_at
    if expires is not None:
        if expires.tzinfo is not None:
            expires = expires.astimezone(dt.UTC).replace(tzinfo=None)
        if expires <= dt.datetime.now(dt.UTC).replace(tzinfo=None):
            raise BadRequestError("过期时间必须晚于当前时间")

    row, plain = crud.create_key(
        db,
        user,
        name=body.name,
        scope=body.scope,
        expires_at=expires,
    )
    return ApiKeyCreatedOut(
        id=row.id,
        name=row.name,
        key_prefix=row.key_prefix,
        scope=row.scope,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        last_used_at=row.last_used_at,
        created_at=row.created_at,
        plaintext=plain,
    )


@router.get("", response_model=list[ApiKeyOut], summary="列出本账号的有效 API Key")
def list_keys(user: SessionUser, db: DbDep):
    return crud.list_keys(db, user.id)


@router.delete(
    "/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="吊销一把 API Key（不可恢复）",
)
def revoke_key(key_id: int, user: SessionUser, db: DbDep):
    if not crud.revoke_key(db, user.id, key_id):
        # 不存在 / 不是自己的 / 已吊销，三种情况同一个响应，不区分
        raise NotFoundError("API Key 不存在或已吊销")