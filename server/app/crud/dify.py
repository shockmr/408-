"""Dify 账号绑定的数据访问层。

只有一件事需要强调：**所有写入都是 upsert，主键是 user_id**。
这样用户重复点「绑定」不会产生第二行，也不会因为唯一约束报 500。
"""

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import secretbox
from app.core.config import settings
from app.crud.base import commit_or_rollback
from app.models.dify import DifyAccount


def get_by_user(db: Session, user_id: int) -> DifyAccount | None:
    return db.get(DifyAccount, user_id)


def get_password(row: DifyAccount) -> str:
    """取出明文密码。解密失败抛 ValueError（通常是 SECRET_KEY 被改过）。"""
    return secretbox.decrypt(row.dify_password_enc, settings.SECRET_KEY)


def upsert(
    db: Session,
    *,
    user_id: int,
    email: str,
    password: str | None = None,
    account_id: str | None = None,
    tenant_id: str | None = None,
) -> DifyAccount:
    """建立或更新绑定。

    password 传 None 表示「只改邮箱、保留原密码」——避免用户在设置面板里
    只改了邮箱却把密码清空。
    """
    row = db.get(DifyAccount, user_id)
    if row is None:
        row = DifyAccount(user_id=user_id, dify_email=email, dify_password_enc="")
        db.add(row)
    else:
        row.dify_email = email

    if password is not None:
        row.dify_password_enc = secretbox.encrypt(password, settings.SECRET_KEY)

    if account_id is not None:
        row.dify_account_id = account_id
    if tenant_id is not None:
        row.dify_tenant_id = tenant_id

    row.status = "active"
    row.last_error = None

    commit_or_rollback(db)
    db.refresh(row)
    return row


def mark_login_ok(
    db: Session, row: DifyAccount, *, account_id: str | None = None, tenant_id: str | None = None
) -> None:
    row.last_login_at = dt.datetime.now()
    row.status = "active"
    row.last_error = None
    if account_id:
        row.dify_account_id = account_id
    if tenant_id:
        row.dify_tenant_id = tenant_id
    commit_or_rollback(db)


def mark_login_failed(db: Session, row: DifyAccount, reason: str) -> None:
    # 只记状态，不清密码：密码可能是临时故障（Dify 重启），不该逼用户重绑
    row.status = "broken"
    row.last_error = reason[:255]
    commit_or_rollback(db)


def delete_binding(db: Session, user_id: int) -> bool:
    row = db.get(DifyAccount, user_id)
    if row is None:
        return False
    db.delete(row)
    commit_or_rollback(db)
    return True


def email_taken_by_other(db: Session, email: str, user_id: int) -> bool:
    """同一个 Dify 邮箱是否已被别的考研账号占用。"""
    stmt = select(DifyAccount).where(
        DifyAccount.dify_email == email, DifyAccount.user_id != user_id
    )
    return db.scalars(stmt).first() is not None
