"""账号接口：注册 / 登录 / 登出 / 当前用户 / 改密 / 注销。

Cookie 的三个属性都不能少：
  httponly=True   —— JS 读不到，XSS 偷不走。这是选 Cookie 而非 localStorage 的全部理由。
  samesite=lax    —— 防 CSRF。跨站 POST 不会带上它，浏览器自己挡。
  secure          —— 只在 HTTPS 下发。但当前部署在 http://IP/kaoyan/，
                    设置 secure=True 会让 Cookie 完全发不出去，登录看起来"没成功"。
                    因此按 ENV 决定：prod 且确实上了 HTTPS 才开。

前端 fetch 必须带 credentials: 'include'（同源时也建议显式写），
否则浏览器不会把 Cookie 带上，表现为"登录成功但下一个请求就 401"。
"""

import datetime as dt
import logging

from fastapi import APIRouter, Request, Response, status

from app.api.deps import CurrentUser, DbDep, SESSION_COOKIE
from app.core.config import settings
from app.crud import files as files_crud
from app.crud import sync as sync_crud
from app.crud import users as crud
from app.schemas import LoginIn, ProfileIn, ProfileOut, RegisterIn, UserOut

router = APIRouter()
logger = logging.getLogger(__name__)

# 与 crud.users.SESSION_TTL 保持一致；Cookie 的 max_age 秒数要单独算
_COOKIE_MAX_AGE = int(crud.SESSION_TTL.total_seconds())


def _set_session_cookie(response: Response, token: str) -> None:
    # 只有明确跑在 HTTPS 后面才加 secure。当前是 http://IP，加了就发不出去。
    secure = settings.ENV == "prod" and settings.COOKIE_SECURE
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE, path="/")


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    summary="注册并直接登录",
)
def register(body: RegisterIn, request: Request, response: Response, db: DbDep):
    """注册即建会话，省掉"注册完再登录一次"的往返。"""
    user = crud.create_user(
        db, username=body.username, password=body.password, display_name=body.display_name or ""
    )
    token = crud.open_session(
        db,
        user,
        device_id=None,  # 注册请求不带 device id，留给后续同步请求记录
        user_agent=request.headers.get("user-agent"),
    )
    _set_session_cookie(response, token)

    # 新账号还没文档：顺手建一份空的，前端首次 GET 就不会 404
    sync_crud.read_document(db, user.id)
    logger.info("新账号注册: %s (id=%s)", user.username, user.id)
    return user


@router.post("/login", response_model=UserOut, summary="登录")
def login(body: LoginIn, request: Request, response: Response, db: DbDep):
    user = crud.authenticate(db, username=body.username, password=body.password)
    token = crud.open_session(
        db,
        user,
        device_id=body.device_id,
        user_agent=request.headers.get("user-agent"),
    )
    _set_session_cookie(response, token)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="登出")
def logout(request: Request, response: Response, db: DbDep):
    token = request.cookies.get(SESSION_COOKIE) or ""
    crud.revoke_session(db, token)
    _clear_session_cookie(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut, summary="当前登录用户")
def me(user: CurrentUser):
    """前端启动时先打这个：200 就进主界面，401 就渲染登录面板。"""
    return user


# ---------------------------------------------------------------------------
# 个人信息（与账号一对一，永远只作用于当前登录用户）
# ---------------------------------------------------------------------------


@router.get("/profile", response_model=ProfileOut, summary="我的个人信息")
def get_profile(user: CurrentUser, db: DbDep):
    """只回自己的资料：user_id 取自登录态，没有任何参数能指定别人。"""
    return crud.get_profile(db, user.id)


@router.patch("/profile", response_model=ProfileOut, summary="修改个人信息")
def patch_profile(body: ProfileIn, user: CurrentUser, db: DbDep):
    # exclude_unset 是 PATCH 的关键：只处理客户端真正传了的字段，
    # 否则一次只改手机号会把没传的字段全部清空。
    fields = body.model_dump(exclude_unset=True)
    return crud.update_profile(db, user.id, fields=fields)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT, summary="修改密码")
def change_password(user: CurrentUser, db: DbDep, old_password: str, new_password: str):
    crud.change_password(db, user, old_password=old_password, new_password=new_password)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions", summary="我的登录设备")
def sessions(user: CurrentUser, db: DbDep):
    rows = crud.list_sessions(db, user.id)
    return [
        {
            "id": r.id,
            "device_id": r.device_id,
            "user_agent": r.user_agent,
            "created_at": r.created_at,
            "expires_at": r.expires_at,
            "last_seen_at": r.updated_at,
        }
        for r in rows
    ]


@router.post("/sessions/revoke-all", summary="踢掉所有设备")
def revoke_all(user: CurrentUser, response: Response, db: DbDep):
    count = crud.revoke_all_sessions(db, user.id)
    _clear_session_cookie(response)
    return {"revoked": count, "note": "所有设备已退出，请重新登录"}


# ---------------------------------------------------------------------------
# 遗留数据认领（上线账号前的 'default' 文档）
# ---------------------------------------------------------------------------


@router.get("/legacy", summary="是否有可认领的遗留数据")
def legacy_status(user: CurrentUser, db: DbDep):
    exists = sync_crud.legacy_document_exists(db)
    return {
        "available": exists,
        "note": "上线账号体系前保存的数据，可一次性认领到你名下" if exists else None,
    }


@router.post("/legacy/claim", summary="认领遗留数据")
def legacy_claim(user: CurrentUser, db: DbDep):
    doc = sync_crud.claim_legacy_document(db, user.id)
    blobs = files_crud.claim_orphan_blobs(db, user_id=user.id)
    return {
        "claimed_version": doc.version,
        "attachments_claimed": blobs,
    }