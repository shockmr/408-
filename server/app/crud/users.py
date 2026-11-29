"""账号：注册、登录、会话校验与吊销，以及个人信息。

会话校验是每个受保护请求都要跑的热路径，所以：
  * 用 token_hash 直接走唯一索引，不做全表扫描；
  * 过期/吊销的会话就地删除或拒绝，不让它们堆积；
  * user.token_version 用于"一键踢掉所有设备"——改密码后旧 Cookie 全部失效。

账号形态：纯用户名，不用邮箱。
  username 只是**登录凭据**；真正把数据绑在一起的是 users.id。
  所有业务表（documents / attachment_blobs / user_profiles）一律引用 user_id，
  所以改 username 不会动到任何一行关联数据。
"""

import datetime as dt
import logging
import re

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.errors import BadRequestError, ConflictError, NotFoundError, UnauthorizedError
from app.core.security import (
    hash_password,
    hash_session_token,
    needs_rehash,
    new_session_token,
    verify_password,
)
from app.crud.base import commit_or_rollback
from app.models import User, UserProfile, UserSession

logger = logging.getLogger(__name__)

# 会话有效期：30 天。自用场景够长，又不至于永久。
SESSION_TTL = dt.timedelta(days=30)

# 用户名规则：2-32 位，字母/数字/下划线/点/中划线，必须以字母或数字开头。
# 不用邮箱，所以不需要 @；但也别放开成任意字符 —— 用户名会出现在
# 界面、日志和导出文件里，限制字符集能省掉大量转义与歧义问题。
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,31}$")

MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 128

# 个人信息里可写的字段白名单：文本字段记上限，整数字段直接列出。
# 白名单而非黑名单 —— 客户端多传一个列名不该有机会落到 setattr 上。
_PROFILE_TEXT_MAX = {
    "real_name": 64,
    "target_school": 128,
    "target_major": 128,
    "phone": 32,
    "bio": 2000,
}
_PROFILE_INT_FIELDS = {"exam_year", "target_score"}


def _now() -> dt.datetime:
    """与 sync 一致：一律存 UTC 裸时间。"""
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


def _normalize_username(username: str) -> str:
    return username.strip().lower()


def _validate_username(username: str) -> str:
    """规范化并校验用户名，返回可直接入库的形式。"""
    name = _normalize_username(username)
    if not _USERNAME_RE.match(name):
        raise BadRequestError(
            "用户名需为 2-32 位字母、数字、下划线或中划线，且以字母或数字开头"
        )
    return name


def _validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LEN:
        raise BadRequestError(f"密码至少 {MIN_PASSWORD_LEN} 位")
    # 上限防 DoS：scrypt 对超长输入会白烧 CPU
    if len(password) > MAX_PASSWORD_LEN:
        raise BadRequestError(f"密码不能超过 {MAX_PASSWORD_LEN} 位")


# --------------------------------------------------------------------------- 注册 / 登录


def create_user(
    db: Session,
    *,
    username: str,
    password: str,
    display_name: str = "",
) -> User:
    username = _validate_username(username)
    _validate_password(password)

    if db.scalar(select(User).where(User.username == username)) is not None:
        # 注意：注册接口会暴露"某用户名已存在"。对个人项目这是可接受的功能性提示
        # （用户需要知道该去登录），对公开产品则应改成模糊回应。
        raise ConflictError("该用户名已被占用，请换一个或直接登录")

    user = User(
        username=username,
        display_name=(display_name or "").strip()[:64] or username,
        password_hash=hash_password(password),
    )
    db.add(user)
    commit_or_rollback(db)
    db.refresh(user)

    # 个人信息与账号一对一，建号时就建行：读取方不用处理"资料不存在"
    db.add(UserProfile(user_id=user.id))
    commit_or_rollback(db)
    return user


def authenticate(db: Session, *, username: str, password: str) -> User:
    """校验凭据。

    用户名不存在与密码错误返回**同一句话**，避免把"哪些用户名存在"泄露出去
    （枚举账号是撞库的第一步）。同时：用户名不存在时也跑一次 scrypt，
    让两条分支耗时接近，否则响应时间差本身就能被用来枚举。

    这里不做格式校验：格式不对的用户名必然查不到，走"不存在"分支即可，
    提前报「格式错误」反而等于告诉对方某种形态的用户名一定注册过。
    """
    username = _normalize_username(username)
    user = db.scalar(select(User).where(User.username == username))

    if user is None:
        hash_password(password)  # 故意消耗等量算力
        raise UnauthorizedError("用户名或密码不正确")

    if not verify_password(password, user.password_hash):
        raise UnauthorizedError("用户名或密码不正确")

    if not user.is_active:
        raise UnauthorizedError("该账号已被停用")

    # 参数升级：老哈希在本次登录时静默升到当前强度
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    user.last_login_at = _now()
    commit_or_rollback(db)
    return user


# --------------------------------------------------------------------------- 会话


def open_session(
    db: Session,
    user: User,
    *,
    device_id: str | None = None,
    user_agent: str | None = None,
) -> str:
    """建会话并返回**明文令牌**（只此一次，之后库里只有哈希）。"""
    token = new_session_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_session_token(token),
            device_id=(device_id or None),
            user_agent=(user_agent or "")[:255] or None,
            expires_at=_now() + SESSION_TTL,
        )
    )
    commit_or_rollback(db)
    return token


def resolve_session(db: Session, token: str) -> User:
    """令牌 → 用户。任何一步不满足都 401，且不区分原因。"""
    if not token:
        raise UnauthorizedError("请先登录")

    row = db.scalar(
        select(UserSession).where(UserSession.token_hash == hash_session_token(token))
    )
    if row is None:
        raise UnauthorizedError("登录已失效，请重新登录")

    now = _now()
    if row.revoked_at is not None:
        raise UnauthorizedError("登录已失效，请重新登录")
    if row.expires_at <= now:
        # 过期就顺手删掉，避免表无限增长
        db.delete(row)
        commit_or_rollback(db)
        raise UnauthorizedError("登录已过期，请重新登录")

    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("账号不可用")

    # 滚动续期：只要还在用，就把有效期往后推，但每天最多写一次库，
    # 不然每个请求一条 UPDATE，SQLite 写锁会被打满。
    if row.expires_at - now < SESSION_TTL - dt.timedelta(days=1):
        row.expires_at = now + SESSION_TTL
        commit_or_rollback(db)

    return user


def revoke_session(db: Session, token: str) -> None:
    """登出：删掉这一行。用 delete 而非标记 revoked_at，表更干净。"""
    if not token:
        return
    db.execute(delete(UserSession).where(UserSession.token_hash == hash_session_token(token)))
    commit_or_rollback(db)


def revoke_all_sessions(db: Session, user_id: int) -> int:
    """踢掉该账号所有设备，并抬高 token_version 作为第二道保险。"""
    result = db.execute(delete(UserSession).where(UserSession.user_id == user_id))
    db.execute(update(User).where(User.id == user_id).values(token_version=User.token_version + 1))
    commit_or_rollback(db)
    return result.rowcount or 0


def list_sessions(db: Session, user_id: int) -> list[UserSession]:
    return list(
        db.scalars(
            select(UserSession)
            .where(UserSession.user_id == user_id, UserSession.expires_at > _now())
            .order_by(UserSession.created_at.desc())
        )
    )


# --------------------------------------------------------------------------- 资料


def get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("账号不存在")
    return user


def get_profile(db: Session, user_id: int) -> UserProfile:
    """读取个人信息。老账号可能没有资料行，这里按需补一条空的。"""
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if profile is None:
        profile = UserProfile(user_id=user_id)
        db.add(profile)
        commit_or_rollback(db)
        db.refresh(profile)
    return profile


def update_profile(db: Session, user_id: int, *, fields: dict) -> UserProfile:
    """局部更新个人信息。只认白名单字段，避免客户端往表里塞任意列。"""
    profile = get_profile(db, user_id)

    for key, value in fields.items():
        if key in _PROFILE_INT_FIELDS:
            # 允许显式传 None 表示"清空"
            if value is None:
                setattr(profile, key, None)
                continue
            if not isinstance(value, int):
                raise BadRequestError(f"{key} 必须是整数")
            low, high = (2000, 2100) if key == "exam_year" else (0, 1000)
            if not low <= value <= high:
                raise BadRequestError(f"{key} 应在 {low}-{high} 之间")
            setattr(profile, key, value)
            continue

        if key not in _PROFILE_TEXT_MAX:
            raise BadRequestError(f"不支持修改字段：{key}")

        text = "" if value is None else str(value).strip()
        limit = _PROFILE_TEXT_MAX[key]
        if len(text) > limit:
            raise BadRequestError(f"{key} 不能超过 {limit} 个字符")
        setattr(profile, key, text)

    commit_or_rollback(db)
    db.refresh(profile)
    return profile


def change_password(db: Session, user: User, *, old_password: str, new_password: str) -> None:
    if not verify_password(old_password, user.password_hash):
        raise UnauthorizedError("原密码不正确")
    _validate_password(new_password)
    if old_password == new_password:
        raise BadRequestError("新密码不能与原密码相同")

    user.password_hash = hash_password(new_password)
    user.token_version += 1
    commit_or_rollback(db)

    # 改完密码让所有设备重新登录：这是安全默认值。
    # 想保留当前设备可以在前端登录后重新建立会话。
    revoke_all_sessions(db, user.id)


def delete_account(db: Session, user: User, *, password: str) -> None:
    """注销：必须再验一次密码，防止别人拿到你未锁屏的电脑就删号。"""
    if not verify_password(password, user.password_hash):
        raise UnauthorizedError("密码不正确")
    db.delete(user)  # sessions / documents / blobs / profiles 都是 CASCADE
    commit_or_rollback(db)
    logger.info("账号已注销: %s", user.username)