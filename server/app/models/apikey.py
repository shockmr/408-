"""机器可调用的 API Key。

为什么需要它：
  现有鉴权只有 HttpOnly Cookie（见 api/deps.py）。这个方案对浏览器是
  最优解，但 Dify 这类工作流引擎做不到——它没有 Cookie jar，
  每次 HTTP 节点都是独立请求，也不该去模拟一遍"登录→存 Cookie"。

  另一种常见做法是让 Dify 先 POST /auth/login 拿 Cookie 再复用，
  但那样 Dify 里就得存明文密码，且会话 30 天过期后工作流会静默失败。

  API Key 解决的是"长期、可撤销、只读"这三个诉求：
    * 长期——不随登录会话过期，除非显式设置 expires_at
    * 可撤销——删一行就失效，不用改密码、不影响其他设备
    * 只读——scope 字段限制权限，泄露了也改不了数据

为什么 key 只存哈希：
  与 UserSession 同理。数据库被拖走时，表里的值无法反推出可用的 key。
  格式 `ky_<32位base64url>` 前缀 `ky_` 用于日志脱敏识别（grep 得到即报警）。
"""

import datetime as dt

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class ApiKey(Base, TimestampMixin):
    """API Key。一行 = 一个可长期使用的调用凭据。"""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # 人类可读的名字，用于在列表中区分"给 Dify 的"和"给脚本的"
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    # 只存 sha256 十六进制，长度固定 64
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)

    # 前 10 位明文，仅用于界面展示时让用户认出是哪一把（如 ky_AbCdEf...）
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False, default="")

    # 权限范围。当前只有两种：
    #   read  —— 仅 GET（Dify 分析场景够用，最安全）
    #   write —— 读写（前端脚本、数据迁移用）
    # 用字符串而不是位标志：值少、可读、加新值时不用改位运算
    scope: Mapped[str] = mapped_column(String(16), nullable=False, default="read")

    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    # 最后一次使用时间。用于清理长期不用的 key，也是排查"谁在调接口"的线索
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped["User"] = relationship()

    @property
    def is_readonly(self) -> bool:
        return self.scope == "read"

    def __repr__(self) -> str:
        return f"<ApiKey {self.key_prefix}... user={self.user_id} scope={self.scope}>"