"""认证依赖：把 Cookie 里的会话令牌解析成当前用户。

三条设计决定：

1. **只用 HttpOnly Cookie，不读 Authorization 头**。
   支持两种方式意味着两套失效路径；Cookie 是同源部署下最省事的方案，
   脚本读不到（XSS 拿不走）。前端 fetch 只需 `credentials: 'include'`，
   同源时连这个都不用写。

2. **缺失/失效一律 401，不重定向**。
   这是纯 API，重定向逻辑属于前端路由。前端收到 401 就渲染登录面板。

3. **提供 `optional_user`**。
   少数接口（如健康检查、版本号）不需要登录也能通；
   另一些（如"是否有遗留数据可认领"）在有登录时返回更多信息。
"""

from typing import Annotated

from fastapi import Cookie, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import UnauthorizedError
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