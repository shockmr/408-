"""账号、会话、个人信息与附件归属。

为什么用服务端 Session 表而不是 JWT：
  1. 前端部署在 /kaoyan/、后端在 /kaoyan-api/，**同源**，Cookie 不需要跨域协商，
     不引入 CORS + credentials 的一堆坑。
  2. JWT 存 localStorage 会被任何一次 XSS 整份偷走，且偷走后无法吊销；
     HttpOnly Cookie 脚本读不到，Session 又能随时在库里删掉——"改密码后
     所有设备失效"这种需求，用 JWT 得额外维护黑名单，反而更复杂。
  3. 单机 SQLite 场景下查一次 session 表就是一次主键索引命中，开销可忽略。

为什么账号是纯用户名而不是邮箱：
  这个系统是单人/小范围自用，没有找回密码、"改邮箱"这类需求，邮箱反而成了
  额外负担（要收信、要验证、要防伪造）。username 只作**登录凭据**，
  真正把数据绑在一起的是 users.id —— 所有业务表、文档、附件一律引用
  user_id，改用户名不影响任何一行关联数据。

密码用 hashlib.scrypt（Python 标准库）而非 bcrypt：
  scrypt 是内存硬函数，抗 GPU 暴力破解，参数可调；零第三方依赖意味着
  部署时不会因为装不上 wheel 而卡住。password_hash 里带算法前缀与参数，
  将来换算法可以在登录成功时原地升级，不用强制用户改密码。
"""

import datetime as dt

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # 登录名。统一小写存储（注册、登录时都 lower 一次），
    # 否则 MrShock 和 mrshock 会变成两个账号。
    # 唯一索引建在这一列上：这是唯一的登录入口，也是唯一性约束。
    username: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)

    # 显示名可改、可重复，不参与登录。留空时回落到 username。
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    # 形如 "scrypt$n=16384,r=8,p=1$<salt_hex>$<hash_hex>"，
    # 自带算法与参数，换算法时旧密码仍能验证。
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    # 旧版本（邮箱账号时期）遗留的列。保留可空列而不是删列，
    # 是为了让 v1.2 → v1.3 的降级路径不丢数据；新账号一律为 NULL。
    legacy_email: Mapped[str | None] = mapped_column(
        String(254), nullable=True, unique=True, index=True
    )

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")

    # 密码或权限变更时抬高，旧会话凭此失效（见 core/security.py）
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    last_login_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    profile: Mapped["UserProfile | None"] = relationship(
        back_populates="user", cascade="all, delete-orphan", uselist=False
    )

    def __repr__(self) -> str:
        return f"<User {self.username}>"


class UserSession(Base, TimestampMixin):
    """登录会话。一行 = 一台设备的登录状态。

    只存 token 的 sha256，不存 token 明文：数据库被拖走时，
    攻击者也无法用表里的值伪造 Cookie（和"密码只存哈希"同一个道理）。
    """

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)

    # 设备标识来自前端生成的 device id，便于用户看到"哪些设备登录着"
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)

    expires_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, index=True)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped["User"] = relationship(back_populates="sessions")

    def __repr__(self) -> str:
        return f"<UserSession user={self.user_id}>"


class UserProfile(Base, TimestampMixin):
    """个人信息表：user_id 一对一。

    为什么单独一张表而不是往 users 上加列：
      * users 是**凭据表**，只该放登录必需的东西。个人信息属于业务数据，
        读写频率、审计要求、可导出范围都不同，混在一起会让凭据表越来越胖。
      * 一对一表可以「按需创建」：老账号没有资料行时不必回填，
        读取时返回默认值即可，不用为了加一列而给所有行写 NULL。
      * 个人资料将来大概率还要长（头像、院校列表、备考目标…），
        单独一张表加列不影响登录热路径。

    **user_id 是唯一外键**，也是本表与账号的唯一连接方式 ——
    个人信息不参与任何鉴权判断，只属于 user_id 指向的那个人。
    """

    __tablename__ = "user_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # 一对一：unique 保证一个账号只有一份资料
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )

    # 真实姓名（显示名可以随便起，这里登记真名，用于导出/打印）
    real_name: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")

    # 报考信息：这是考研场景最核心的四个字段
    target_school: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    target_major: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    exam_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_score: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # 联系方式
    phone: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")

    # 备考宣言 / 备注
    bio: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")

    user: Mapped["User"] = relationship(back_populates="profile")

    def __repr__(self) -> str:
        return f"<UserProfile user={self.user_id}>"


class AttachmentBlob(Base, TimestampMixin):
    """附件二进制与「谁可以读」的登记表。

    为什么必须有这张表：
      原先附件按 sha256 全局寻址、没有任何归属，这意味着只要知道（或猜到）
      一个 storage_key，任何人 GET /files/<key> 就能下载别人的错题截图。
      content-addressed 存储本身没错，错的是"没有引用方"。

    设计：
      * 一个 blob 一行，按 storage_key 唯一。
      * 同一份内容被多个用户引用时（天然去重），owner 只记首个上传者，
        但**读取权限按「是否存在引用」判断**，见 crud/files.py。
      * ON DELETE CASCADE 到 user：删账号时其 blob 记录一起走，
        磁盘文件由清理任务（cli.py prune）兜底删除。
    """

    __tablename__ = "attachment_blobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    storage_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )

    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filename: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    ext: Mapped[str] = mapped_column(String(16), nullable=False, default="bin")

    def __repr__(self) -> str:
        return f"<AttachmentBlob {self.storage_key[:12]}…>"


class DocumentOwner(Base, TimestampMixin):
    """旧数据的认领凭证。

    上线账号体系前，服务器上那份 documents 的 doc_key 是 'default'，没有归属。
    直接把它归给"第一个注册的人"是危险的（万一是别人先注册）。
    所以单独记一条认领记录：谁点了认领，就把那份数据挂到谁名下，
    一次性的，认领后本表留着做审计。
    """

    __tablename__ = "document_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    claimed_by: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    claimed_at: Mapped[dt.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)