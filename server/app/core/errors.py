"""统一错误处理。

约定：成功响应直接返回资源本体（不做二次包裹），失败响应统一为
    {"error": {"code": "...", "message": "...", "details": [...]}, "request_id": "..."}
这样前端只需判断 HTTP 状态码，出错时读一条固定路径，不必逐接口兼容。

同时把数据库层的 IntegrityError 翻译成 409/400：
不翻译的话 FastAPI 只会抛 500，前端看到的是"服务器内部错误"，
真正原因（唯一键冲突、外键不存在）被完全吞掉。
"""

import logging
import uuid
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("kaoyan.api")

# 422 的常量名在 Starlette 版本间改过（ENTITY -> CONTENT），
# 直接用数字避免跟着三方库改名而报 DeprecationWarning。
HTTP_422 = 422


class AppError(Exception):
    """业务异常基类。子类只需给出 code / status_code 的默认值。"""

    code: str = "internal_error"
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    message: str = "服务器内部错误"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
    ) -> None:
        self.message = message or self.__class__.message
        self.code = code or self.__class__.code
        self.status_code = status_code or self.__class__.status_code
        self.details = details
        super().__init__(self.message)


class NotFoundError(AppError):
    code = "not_found"
    status_code = status.HTTP_404_NOT_FOUND
    message = "资源不存在"


class ConflictError(AppError):
    """唯一键冲突、重复录入、状态前置条件不满足。"""

    code = "conflict"
    status_code = status.HTTP_409_CONFLICT
    message = "资源冲突"


class BusinessRuleError(AppError):
    """业务规则校验失败（如分数超过满分、时长超 24 小时）。"""

    code = "business_rule_violation"
    status_code = HTTP_422
    message = "业务规则校验失败"


class BadRequestError(AppError):
    code = "bad_request"
    status_code = status.HTTP_400_BAD_REQUEST
    message = "请求参数不合法"


class UnauthorizedError(AppError):
    """未登录 / 令牌失效。前端见到 401 就跳登录面板。

    文案刻意含糊（"登录已失效"），不区分"没带 Cookie""令牌不存在"
    "令牌过期"——否则攻击者能靠错误信息判断令牌是否曾经有效。
    """

    code = "unauthorized"
    status_code = status.HTTP_401_UNAUTHORIZED
    message = "请先登录"


class ForbiddenError(AppError):
    """已登录但无权访问该资源。

    与 404 的分工：资源确实存在但属于别人，用 404 更安全（不泄露存在性）；
    这里留给"操作被策略禁止"（如停用账号写数据）。
    """

    code = "forbidden"
    status_code = status.HTTP_403_FORBIDDEN
    message = "无权访问该资源"


# --------------------------------------------------------------------------
# IntegrityError 的翻译表：把驱动的原始报错映射成能读懂的业务错误
# --------------------------------------------------------------------------

_INTEGRITY_RULES: list[tuple[tuple[str, ...], str, int, str]] = [
    # (报错里必现的关键字, 错误码, HTTP 状态, 用户可读文案)
    (("UNIQUE constraint failed", "duplicate key value", "unique constraint"),
     "duplicate_entry", 409, "记录已存在，不能重复创建"),
    (("FOREIGN KEY constraint failed", "violates foreign key constraint"),
     "invalid_reference", 422, "引用的关联记录不存在"),
    (("CHECK constraint failed", "violates check constraint"),
     "constraint_violation", 422, "数据不满足约束条件"),
    (("NOT NULL constraint failed", "not-null constraint"),
     "missing_required_field", 422, "必填字段缺失"),
]


def _translate_integrity(exc: IntegrityError) -> tuple[str, int, str, str]:
    """返回 (code, status_code, message, 原始详情)。匹配不到一律走 409。"""
    raw = str(exc.orig if exc.orig is not None else exc)
    lowered = raw.lower()
    for keywords, code, status_code, message in _INTEGRITY_RULES:
        if any(k.lower() in lowered for k in keywords):
            return code, status_code, message, raw
    return "integrity_error", status.HTTP_409_CONFLICT, "数据完整性校验失败", raw


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or "-"


def _envelope(
    request: Request, code: str, message: str, details: Any = None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "error": {"code": code, "message": message},
        "request_id": _request_id(request),
    }
    if details:
        body["error"]["details"] = details
    return body


def register_exception_handlers(app: FastAPI) -> None:
    """一次性把全部异常处理器挂到 app 上。"""

    @app.middleware("http")
    async def _attach_request_id(request: Request, call_next):  # noqa: ANN001
        # 每个请求一个短 id，出错时返回给前端，便于在日志里精确检索
        request.state.request_id = uuid.uuid4().hex[:12]
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        if exc.status_code >= 500:
            logger.exception("业务异常(5xx) %s: %s", exc.code, exc.message)
        else:
            logger.info("业务异常 %s: %s", exc.code, exc.message)
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(request, exc.code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        # 把 Pydantic 的 loc/msg 摊平成前端好展示的列表
        details = [
            {
                "field": ".".join(str(p) for p in err.get("loc", ()) if p != "body"),
                "message": err.get("msg", ""),
                "type": err.get("type", ""),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=HTTP_422,
            content=_envelope(
                request, "validation_error", "输入校验未通过", details
            ),
        )

    @app.exception_handler(IntegrityError)
    async def _integrity_error(request: Request, exc: IntegrityError):
        code, status_code, message, raw = _translate_integrity(exc)
        logger.warning("数据库约束冲突 %s: %s", code, raw)
        return JSONResponse(
            status_code=status_code,
            content=_envelope(request, code, message),
        )

    @app.exception_handler(SQLAlchemyError)
    async def _sqlalchemy_error(request: Request, exc: SQLAlchemyError):
        logger.exception("数据库错误: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_envelope(request, "database_error", "数据库操作失败"),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content=_envelope(
                request, f"http_{exc.status_code}", str(exc.detail)
            ),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        # 兜底：不把堆栈泄露给客户端，但完整写日志
        logger.exception("未捕获异常: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_envelope(request, "internal_error", "服务器内部错误"),
        )