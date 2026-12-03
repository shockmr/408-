"""考研助手账号 ↔ Dify 账号的绑定关系。

**主键就是考研助手的 users.id**——这是本表唯一的设计重点。

为什么不用自增 id 当主键：
  需求是「Dify 的账号数据以考研助手的 userid 为主键」。把 user_id 直接做
  主键，能从结构上保证「一个考研账号最多对应一个 Dify 账号」，
  不需要靠额外唯一索引 + 应用层判重去维持。写入用 upsert 天然幂等。

为什么不存 Dify 的 access_token：
  它是短命的（Dify 默认 30 分钟），存了要处理刷新、多端并发竞争、
  失效后静默失败。存密码虽然更"敏感"，但每次跳转都是现场换一张新票据，
  不存在过期问题。密码用 secretbox 加密后落库，见 core/secretbox.py。

为什么存 dify_email 而不是 dify_username：
  Dify 的登录凭据是邮箱（账号表 accounts.email 唯一），用户名不是登录名。
"""

import datetime as dt

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class DifyAccount(Base, TimestampMixin):
    """一行 = 一个考研账号绑定的 Dify 账号。"""

    __tablename__ = "dify_accounts"

    # 主键就是 users.id：一对一，删用户时级联删绑定
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )

    # Dify 侧的登录邮箱。全表唯一：同一个 Dify 账号不能被两个考研账号绑定，
    # 否则两个人的数据会互相串。
    dify_email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True, index=True)

    # secretbox 加密后的密码。空串 = 只登记了邮箱、还没绑定密码
    dify_password_enc: Mapped[str] = mapped_column(String(512), nullable=False, default="")

    # Dify 侧的账号 id / 工作空间 id，登录成功后回填，用于排查和展示
    dify_account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dify_tenant_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # active = 可正常跳转；broken = 密码失效或账号被删，需重新绑定
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")

    last_login_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    # 最近一次失败原因，直接展示给用户看，避免"点不动但不知道为什么"
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)

    user: Mapped["User"] = relationship()

    def __repr__(self) -> str:
        return f"<DifyAccount user={self.user_id} email={self.dify_email}>"
