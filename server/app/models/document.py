"""文档快照：多设备同步的核心表。

为什么用「整文档 + 版本号」而不是把 14 张业务表逐条同步：

前端的数据形状是一份嵌套文档（timeline / keyDates / dailyLogs /
wrongQuestions / exams / syllabus 树），不是扁平实体集合。逐条同步要把
607 行的 store 全部改写成 REST 调用，还会丢掉离线能力。

整文档快照 + 乐观锁的代价只是"整包上传"，收益是：
  * 前端改动最小，离线照旧可用
  * 同步语义清晰：要么这份文档整体生效，要么整包冲突
  * 冲突可精确检测（版本号 CAS），不会出现"我的三行和你四行都写上去了"
单用户多设备场景下这是最合适的粒度；真要多人协作再换行级同步也不迟。
"""

import datetime as dt

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Document(Base, TimestampMixin):
    """一个账号一份文档，doc_key 用 user_id 派生。

    历史说明：v1.1 之前 doc_key 固定为 'default'，服务端没有账号概念。
    引入 users 后改为「每个账号一份」，doc_key 形如 'u:<user_id>'，
    旧的那份 'default' 通过 document_claims 表由用户显式认领（见 crud/users.py）。
    不再用 Query 参数让客户端自报 doc_key —— 那等于让客户端选别人的数据。
    """

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    doc_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)

    # 归属账号。可空**仅为**容纳上线前遗留的 'default' 那份数据（user_id 为空，
    # 谁都读不到，等认领）。新写入的文档一定带 user_id —— 由接口层保证，
    # 所以这里不加 NOT NULL，避免迁移时因历史行而失败。
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # 版本号每次成功写入 +1。客户端提交时带上自己读到的版本，
    # 服务端比对不一致就回 409，避免后者静默覆盖前者。
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # 整份文档的 JSON 文本。SQLite 没有原生 JSON 类型，
    # 用 Text 存并由应用层序列化，切 PostgreSQL 也不用改（可换 JSONB）。
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")

    # 最后一次写入来自哪台设备，前端据此判断"刚才是谁改的"
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 写入时间戳单独存：updated_at 用 onupdate 会被所有 UPDATE 触发，
    # 而这里是"业务意义上的最后同步时间"，只在 payload 变更时才该变。
    synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    def __repr__(self) -> str:
        return f"<Document {self.doc_key} v{self.version}>"


DEFAULT_DOC_KEY = "default"