"""Dify 后台管理器：账号绑定 + 免密跳转。

## 为什么是「转发 Cookie」而不是「做一套 OIDC」

Dify 1.19 是 COMMUNITY 版，SSO / OIDC 是企业版功能（`system-features` 里
`deployment_edition` 返回 COMMUNITY 即可确认）。所以只能在社区版能力里找办法。

找到的关键事实（读 Dify 容器里的源码确认，不是猜的）：

1. `POST /console/api/login` 的 password 字段要做 **Base64 编码**。
   Dify 自己在 `libs/encryption.py` 里写明：*"This uses Base64 encoding for
   obfuscation, not cryptographic encryption."* 直接传明文会被拒，
   报错是 `Invalid encrypted data`，很容易被误判成 RSA 加密而绕远路。
2. 登录成功后的会话载体是 **HttpOnly Cookie**（前端 `credentials: 'include'`，
   并由 `/console/api/refresh-token` 轮换）。

关键推论：**Cookie 按主机名匹配，不区分端口**。
所以本服务（localhost:8001，经 Vite 代理表现为 localhost:5173）把 Dify 下发的
Set-Cookie 原样转发给浏览器后，浏览器访问 localhost:80 的 Dify 就会自动带上
这枚 Cookie —— 不需要改 Dify 的 nginx，不需要动它的 localStorage。

## 三个必须做的清洗

Dify 的 Set-Cookie 不能原样转发，否则会失效：

- 去掉 `Domain=`：带 Domain 时浏览器会按域名规则丢弃或下到错误域；
  去掉后变 host-only，绑定到浏览器当前主机（localhost），正是我们要的。
- 去掉 `Secure`：本地是 http://localhost，带 Secure 的 Cookie 浏览器直接丢弃，
  症状是"跳过去还是登录页"且没有任何报错。
- 补 `Path=/`：缺省时某些客户端按请求路径推断，会导致 /apps 下读不到。
"""

import base64
import json
import logging

import httpx
from fastapi import APIRouter, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import CurrentUser, DbDep
from app.core.config import settings
from app.core.errors import BadRequestError, BusinessRuleError, ConflictError
from app.crud import dify as crud
from app.schemas import DifyBindIn, DifyHandoffOut, DifyStatusOut

router = APIRouter()
logger = logging.getLogger(__name__)


# ---------------- Dify 侧调用 ----------------


def _base_url() -> str:
    return settings.DIFY_BASE_URL.rstrip("/")


def _encode_password(raw: str) -> str:
    """Dify 要求 Base64（不是加密，只是混淆），见模块顶部说明。"""
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def _login(email: str, password: str) -> tuple[httpx.Response, httpx.Client]:
    """登录 Dify，返回 (响应, 复用了登录 Cookie 的客户端)。

    Client 交回给调用方是为了紧接着查 account/profile —— 用同一个 Cookie
    上下文，省一次重复登录。
    """
    url = f"{_base_url()}/console/api/login"
    payload = {"email": email, "password": _encode_password(password), "remember_me": True}

    client = httpx.Client(timeout=settings.DIFY_TIMEOUT, follow_redirects=True)
    try:
        resp = client.post(url, json=payload)
    except httpx.HTTPError as exc:
        client.close()
        raise BusinessRuleError(
            f"连不上 Dify（{_base_url()}）：{type(exc).__name__}。"
            "确认 Dify 的 docker 容器在运行，且 DIFY_BASE_URL 配置正确。"
        ) from exc
    return resp, client


def _describe_failure(resp: httpx.Response) -> str:
    """把 Dify 的错误翻成人话。401 最常见，别直接甩 JSON 给用户。"""
    if resp.status_code == 401:
        return "Dify 账号或密码不正确"
    try:
        body = resp.json()
        msg = body.get("message") or body.get("code") or ""
    except Exception:
        msg = resp.text[:120]
    return f"Dify 返回 {resp.status_code}：{msg}"


def _account_id_from_response(resp: httpx.Response) -> str | None:
    """从登录下发的 access_token 里取 Dify 的账号 id。

    为什么不调 /console/api/account/profile：实测该接口在 1.19 的 RBAC 下
    会返回 401（即使 Cookie 有效、控制台能正常打开），拿它判断登录与否会误判。
    而 access_token 是标准 JWT，载荷里直接有 user_id，解码即可，零额外请求。
    """
    for raw in resp.headers.get_list("set-cookie"):
        if not raw.startswith("access_token="):
            continue
        try:
            token = raw.split("=", 1)[1].split(";")[0]
            payload_part = token.split(".")[1]
            # JWT 用的是 base64url，且不带 padding
            payload_part += "=" * (-len(payload_part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_part))
            return str(payload.get("user_id") or "") or None
        except Exception as exc:  # noqa: BLE001 - 纯附加信息，解不出就算了
            logger.debug("解析 access_token 失败：%s", exc)
            return None
    return None


def _clean_cookie(raw: str) -> str:
    """去掉 Domain / Secure，补 Path=/。原因见模块顶部。"""
    kept: list[str] = []
    has_path = False
    for part in raw.split(";"):
        piece = part.strip()
        if not piece:
            continue
        lower = piece.lower()
        if lower.startswith("domain=") or lower == "secure" or lower.startswith("secure;"):
            continue
        if lower.startswith("path="):
            has_path = True
        kept.append(piece)
    if not has_path:
        kept.append("Path=/")
    return "; ".join(kept)


# ---------------- 接口 ----------------


@router.get("/status", response_model=DifyStatusOut, summary="Dify 绑定状态")
def dify_status(user: CurrentUser, db: DbDep):
    row = crud.get_by_user(db, user.id)
    return DifyStatusOut(
        dify_base_url=_base_url(),
        configured=bool(_base_url()),
        bound=row is not None,
        email=row.dify_email if row else None,
        status=row.status if row else None,
        last_login_at=row.last_login_at if row else None,
        last_error=row.last_error if row else None,
    )


@router.post("/bind", response_model=DifyStatusOut, summary="绑定 Dify 账号")
def bind_dify(body: DifyBindIn, user: CurrentUser, db: DbDep):
    """先拿这组凭据真登一次，登不上就不落库——避免存进去一堆用不了的凭据。"""
    if crud.email_taken_by_other(db, body.email, user.id):
        raise ConflictError("这个 Dify 账号已被其他考研账号绑定")

    row = crud.get_by_user(db, user.id)
    password = body.password or (crud.get_password(row) if row else "")
    if not password:
        raise BadRequestError("请填写 Dify 账号密码")

    resp, client = _login(body.email, password)
    try:
        if resp.status_code != 200:
            raise BadRequestError(_describe_failure(resp))
        account_id = _account_id_from_response(resp)
    finally:
        client.close()

    row = crud.upsert(
        db,
        user_id=user.id,
        email=body.email,
        password=password if body.password else None,
        account_id=account_id,
        tenant_id=None,
    )
    return DifyStatusOut(
        dify_base_url=_base_url(),
        configured=True,
        bound=True,
        email=row.dify_email,
        status=row.status,
        last_login_at=row.last_login_at,
        last_error=None,
    )


@router.delete("/bind", status_code=status.HTTP_204_NO_CONTENT, summary="解除绑定")
def unbind_dify(user: CurrentUser, db: DbDep):
    crud.delete_binding(db, user.id)


@router.post("/handoff", response_model=DifyHandoffOut, summary="免密跳转到 Dify")
def handoff(user: CurrentUser, db: DbDep) -> Response:
    """登录 Dify 并把 Set-Cookie 转发给浏览器，前端拿到 url 后新开标签即可。"""
    row = crud.get_by_user(db, user.id)
    if row is None or not row.dify_password_enc:
        raise BadRequestError("尚未绑定 Dify 账号，请先在后台管理器里填写 Dify 邮箱和密码")

    try:
        password = crud.get_password(row)
    except ValueError as exc:
        crud.mark_login_failed(db, row, str(exc))
        raise BusinessRuleError(
            "已保存的 Dify 密码解不开了（SECRET_KEY 被改过）。请重新绑定一次。"
        ) from exc

    resp, client = _login(row.dify_email, password)
    try:
        if resp.status_code != 200:
            reason = _describe_failure(resp)
            crud.mark_login_failed(db, row, reason)
            raise BadRequestError(reason)

        account_id = _account_id_from_response(resp)
        crud.mark_login_ok(db, row, account_id=account_id)
    finally:
        client.close()

    raw_cookies = resp.headers.get_list("set-cookie")
    payload = DifyHandoffOut(
        url=f"{_base_url()}/apps",
        email=row.dify_email,
        auto_login=bool(raw_cookies),
        message="" if raw_cookies else "Dify 未下发登录 Cookie，可能需要在 Dify 页面手动登录一次",
    )

    out = JSONResponse(content=payload.model_dump(mode="json"))
    # 逐个 append，不能用 dict —— 同名 Cookie 有多条（access/refresh/...）
    for raw in raw_cookies:
        out.headers.append("set-cookie", _clean_cookie(raw))

    logger.info("Dify 免密跳转：user=%s email=%s cookies=%d", user.id, row.dify_email, len(raw_cookies))
    return out
