"""API Key 的签发、校验与吊销。

设计要点：
  * 明文 key 只在签发的那一次返回，之后库里只有哈希——用户丢了就得重建
  * 校验失败一律返回 None，不区分"不存在"和"已过期"——避免探测
  * last_used_at 每次校验成功都更新，但节流到 1 分钟一次，
    否则每个请求都写库，SQLite 上会明显拖慢
"""

import datetime as dt
import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ApiKey, User

KEY_PREFIX = "ky_"
KEY_BYTES = 32          # 32 字节 → 256 bit 熵
KEY_HEAD_LEN = 10       # 明文前缀展示长度（含 ky_）
LAST_USED_THROTTLE = dt.timedelta(minutes=1)

VALID_SCOPES = ("read", "write")


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _now() -> dt.datetime:
    # 与项目其他部分保持一致：naive UTC
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


def create_key(
    db: Session,
    user: User,
    name: str = "",
    scope: str = "read",
    expires_at: dt.datetime | None = None,
) -> tuple[ApiKey, str]:
    """签发一把新 key。返回 (ORM 对象, 明文 key)。

    **明文只在这里返回一次**，调用方必须立刻展示给用户；之后无法再取回。
    """
    if scope not in VALID_SCOPES:
        raise ValueError(f"不支持的 scope: {scope}")

    plain = KEY_PREFIX + secrets.token_urlsafe(KEY_BYTES)
    row = ApiKey(
        user_id=user.id,
        name=name or "",
        key_hash=_hash(plain),
        key_prefix=plain[:KEY_HEAD_LEN],
        scope=scope,
        expires_at=expires_at,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, plain


def resolve_key(db: Session, plain: str) -> ApiKey | None:
    """用明文 key 换出 ApiKey 记录。无效/过期/吊销一律返回 None。"""
    if not plain or not plain.startswith(KEY_PREFIX):
        return None

    row = db.execute(
        select(ApiKey).where(ApiKey.key_hash == _hash(plain))
    ).scalar_one_or_none()

    if row is None:
        return None
    if row.revoked_at is not None:
        return None
    if row.expires_at is not None and row.expires_at <= _now():
        return None

    # 节流更新 last_used_at
    now = _now()
    if row.last_used_at is None or (now - row.last_used_at) > LAST_USED_THROTTLE:
        row.last_used_at = now
        db.commit()

    return row


def list_keys(db: Session, user_id: int) -> list[ApiKey]:
    """列出某账号的所有有效 key（不含已吊销）。"""
    return list(
        db.execute(
            select(ApiKey)
            .where(ApiKey.user_id == user_id, ApiKey.revoked_at.is_(None))
            .order_by(ApiKey.id.desc())
        ).scalars()
    )


def revoke_key(db: Session, user_id: int, key_id: int) -> bool:
    """吊销一把 key。只能吊销自己的。返回是否真的吊销了。"""
    row = db.execute(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user_id)
    ).scalar_one_or_none()

    if row is None or row.revoked_at is not None:
        return False

    row.revoked_at = _now()
    db.commit()
    return True