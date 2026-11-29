"""数据访问层公共工具。

这一层是唯一直接写 SQL / 操作 Session 的地方：
  * API 路由不出现 select()，只调用 crud 函数
  * crud 不做 HTTP 语义（不返回状态码），失败抛 AppError 子类
好处是换存储、写批处理脚本、写测试都能直接复用同一份逻辑。
"""

from typing import Any, TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.errors import BadRequestError

T = TypeVar("T")

MAX_LIMIT = 200
DEFAULT_LIMIT = 50


def paginate(
    db: Session, stmt: Select, *, limit: int = DEFAULT_LIMIT, offset: int = 0
) -> tuple[list[Any], int]:
    """返回 (当前页数据, 总数)。

    limit 上限卡在 200：不加限制的话前端一次拉全表，
    日历页几千条日志会直接把响应撑到几十 MB。
    """
    if limit < 1 or limit > MAX_LIMIT:
        raise BadRequestError(f"limit 必须在 1~{MAX_LIMIT} 之间")
    if offset < 0:
        raise BadRequestError("offset 不能为负数")

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.limit(limit).offset(offset)).all()
    return list(rows), total


def commit_or_rollback(db: Session) -> None:
    """统一提交点。出错时回滚并原样抛出，由全局处理器翻译成业务错误。"""
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def refresh_all(db: Session, *objs: Any) -> None:
    for obj in objs:
        if obj is not None:
            db.refresh(obj)