"""认证依赖：把凭据解析成当前用户。

支持**两套并行的凭据**，各管一摊：

1. **HttpOnly Cookie**（`kaoyan_sid`）—— 给浏览器用。
   同源部署下最省事，脚本读不到（XSS 拿不走）。
   前端 fetch 只需 `credentials: 'include'`，同源时连这个都不用写。

2. **API Key**（`Authorization: Bearer ky_...`）—— 给机器用。
   Dify 工作流、定时脚本、数据迁移。长期有效、可单独吊销、
   可限制只读，不随登录会话过期。

缺失/失效一律 401，不重定向 —— 这是纯 API，重定向属于前端路由。
前端收到 401 就渲染登录面板。

另提供 `optional_user`：少数接口（健康检查、版本号）不需要登录也能通。
"""

from typing import Annotated

from fastapi import Cookie, Depends, Header
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ForbiddenError, UnauthorizedError
from app.crud import apikeys as apikey_crud
from app.crud import users as crud
from app.models import User

# Cookie 名带前缀，避免与同域其他系统（股票系统也在这个 IP 上）撞名
SESSION_COOKIE = "kaoyan_sid"

DbDep = Annotated[Session, Depends(get_db)]


def _token_from_cookie(sid: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None) -> str:
    return sid or ""


TokenDep = Annotated[str, Depends(_token_from_cookie)]


def current_user(db: DbDep, token: TokenDep) -> User:
    """受保护接口的标准依赖。任何异常都转成 401。"""
    if not token:
        raise UnauthorizedError("请先登录")
    return crud.resolve_session(db, token)


CurrentUser = Annotated[User, Depends(current_user)]


def optional_user(db: DbDep, token: TokenDep) -> User | None:
    """可选登录。令牌无效就当匿名，不报错——用于公开但可个性化的接口。"""
    if not token:
        return None
    try:
        return crud.resolve_session(db, token)
    except UnauthorizedError:
        return None


OptionalUser = Annotated[User | None, Depends(optional_user)]


# --------------------------------------------------------------------------
# API Key 通道
# --------------------------------------------------------------------------
# 给机器（Dify 工作流、脚本、定时任务）用的第二套凭据。
#
# 为什么不用 Cookie：工作流引擎没有 Cookie jar，每次 HTTP 节点都是独立请求。
# 让它先登录再复用 Cookie，等于把明文密码塞进工作流配置里，
# 而且会话 30 天到期后工作流会静默失败——排查起来极痛苦。
#
# 为什么走 Authorization: Bearer 而不是新的自定义头：
# 这是 HTTP 标准做法，Dify 的 HTTP 节点、curl、Postman 全都原生支持，
# 不需要额外解释"把 key 放哪个字段"。
#
# 与 Cookie 的优先级：只要带了 Authorization 头就**只认它**，
# 不回落 Cookie。否则会出现"key 过期了但恰好浏览器登录着，
# 于是拿着过期 key 的脚本继续能用"的诡异状态。

def _bearer_token(authorization: Annotated[str | None, Header()] = None) -> str:
    """从 Authorization: Bearer <key> 里取出 key。"""
    if not authorization:
        return ""
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return ""
    return parts[1].strip()


BearerDep = Annotated[str, Depends(_bearer_token)]


def bearer_user(db: DbDep, key: BearerDep) -> User | None:
    """解析 Bearer key。无效时返回 None（由调用方决定是否报错）。"""
    if not key:
        return None
    row = apikey_crud.resolve_key(db, key)
    if row is None:
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    # 把 scope 挂在 user 上供权限判断；用 setattr 挂临时属性，
    # 不落库、不影响 ORM 状态
    setattr(user, "_api_key_scope", row.scope)
    return user


def api_user(db: DbDep, key: BearerDep, token: TokenDep) -> User:
    """同时接受 Cookie 和 Bearer 的通用鉴权。

    规则：
      1. 带了 Authorization 头 → 只认 key，失败即 401（不回落 Cookie）
      2. 否则用 Cookie 会话
      3. 都没有 → 401
    """
    if key:
        user = bearer_user(db, key)
        if user is None:
            raise UnauthorizedError("API Key 无效或已过期")
        return user
    if not token:
        raise UnauthorizedError("请先登录")
    user = crud.resolve_session(db, token)
    setattr(user, "_api_key_scope", "write")  # 浏览器会话视为完全权限
    return user


ApiUser = Annotated[User, Depends(api_user)]


def readonly_guard(user: ApiUser) -> User:
    """写在只读 key 上的接口用这个依赖：read scope 直接 403。"""
    scope = getattr(user, "_api_key_scope", "write")
    if scope == "read":
        raise ForbiddenError("该 API Key 为只读权限，不能执行写操作")
    return user


ApiWriteUser = Annotated[User, Depends(readonly_guard)]


def session_only_user(db: DbDep, key: BearerDep, token: TokenDep) -> User:
    """**只接受浏览器会话**的接口用这个依赖。

    只要请求带了 Authorization 头就一律 401，哪怕那是一个完全有效的 key。

    为什么必须这样：签发/吊销 API Key 这类操作只能由人来做。
    如果允许 key 调用，一把泄露的 key 就能自己签新 key，
    吊销永远追不上——等于把后门做成了自动续期。

    注意这里不能图省事直接复用 current_user：它只读 Cookie，
    于是"key + 浏览器恰好登录着"这种组合会绕过限制。
    必须在最前面就把 Authorization 头挡掉。
    """
    if key:
        raise UnauthorizedError(
            "此接口只接受浏览器登录，不能用 API Key 调用"
        )
    if not token:
        raise UnauthorizedError("请先登录")
    return crud.resolve_session(db, token)


SessionUser = Annotated[User, Depends(session_only_user)]