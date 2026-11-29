"""章节目录：任意深度的树。

采用邻接表（parent_id 自引用）。树深通常 3~4 层、节点数量百级，
邻接表比嵌套集/物化路径简单得多，且增删节点只动一行。
"""

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class SyllabusNode(Base, TimestampMixin):
    __tablename__ = "syllabus_nodes"
    __table_args__ = (
        # 同一父节点下标题不重复；根节点 parent_id 为 NULL，
        # SQLite/PG 都不会把两个 NULL 判为重复，需在应用层额外查重
        UniqueConstraint("subject", "parent_id", "title", name="uq_syllabus_sibling_title"),
        CheckConstraint("length(title) > 0", name="title_not_empty"),
        CheckConstraint("depth >= 0", name="depth_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject: Mapped[str] = mapped_column(
        ForeignKey("subjects.name", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("syllabus_nodes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    # 冗余存储层级，省去递归查询；写入时必须与 parent 一致
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 叶子节点的手写内容（Markdown 原文）
    content: Mapped[str | None] = mapped_column(Text, nullable=True)

    children: Mapped[list["SyllabusNode"]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="SyllabusNode.sort_order",
    )
    parent: Mapped["SyllabusNode | None"] = relationship(
        back_populates="children", remote_side="SyllabusNode.id"
    )
    attachments: Mapped[list["Attachment"]] = relationship(
        back_populates="node", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<SyllabusNode {self.subject}:{self.title} d={self.depth}>"


class Attachment(Base, TimestampMixin):
    """附件元数据。二进制不入库，只存存储键，由文件服务/对象存储托管。"""

    __tablename__ = "attachments"
    __table_args__ = (CheckConstraint("size_bytes >= 0", name="size_non_negative"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    node_id: Mapped[int] = mapped_column(
        ForeignKey("syllabus_nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 对外暴露的稳定标识，前端用它向文件接口取流
    storage_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    # 归一化后的扩展名：pdf / png / docx，便于白名单校验
    ext: Mapped[str] = mapped_column(String(16), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    node: Mapped["SyllabusNode"] = relationship(back_populates="attachments")

    def __repr__(self) -> str:
        return f"<Attachment {self.filename}>"