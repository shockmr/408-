"""错题档案与月考分析。

错题：科目 + 章节 + 题目；状态只有待复习/已掌握。
月考：一场考试 → 各科分数 + 模块化错误明细（三层嵌套）。
得分率与涨跌趋势都是派生值，不落库。
"""

import datetime as dt

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class WrongQuestion(Base, TimestampMixin):
    __tablename__ = "wrong_questions"
    __table_args__ = (
        CheckConstraint("status IN ('待复习','已掌握')", name="status_valid"),
        CheckConstraint("length(topic) > 0", name="topic_not_empty"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # 业务编号，如 C-数二-001，全局唯一
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    subject: Mapped[str] = mapped_column(
        ForeignKey("subjects.name", ondelete="CASCADE"), nullable=False, index=True
    )
    module: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    topic: Mapped[str] = mapped_column(String(300), nullable=False)
    reason: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    img_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="待复习")

    def __repr__(self) -> str:
        return f"<WrongQuestion {self.code} {self.status}>"


class Exam(Base, TimestampMixin):
    """一场月考。date 可为 NULL（前端占位符 ____ 表示日期待定）。"""

    __tablename__ = "exams"
    __table_args__ = (
        # 同名 + 同日期视为同一场；date 为 NULL 时由应用层查重
        UniqueConstraint("name", "date", name="uq_exam_name_date"),
        CheckConstraint("length(name) > 0", name="name_not_empty"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    date: Mapped[dt.date | None] = mapped_column(Date, nullable=True, index=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    scores: Mapped[list["ExamSubjectScore"]] = relationship(
        back_populates="exam", cascade="all, delete-orphan", order_by="ExamSubjectScore.subject"
    )
    error_modules: Mapped[list["ExamErrorModule"]] = relationship(
        back_populates="exam", cascade="all, delete-orphan", order_by="ExamErrorModule.sort_order"
    )

    def __repr__(self) -> str:
        return f"<Exam {self.name} {self.date}>"


class ExamSubjectScore(Base, TimestampMixin):
    """单科得分。分数不得超过科目满分，由触发器外的应用层 + CHECK 双重保证。"""

    __tablename__ = "exam_subject_scores"
    __table_args__ = (
        UniqueConstraint("exam_id", "subject", name="uq_score_exam_subject"),
        CheckConstraint("score >= 0", name="score_non_negative"),
        CheckConstraint("full_score > 0", name="full_score_positive"),
        CheckConstraint("score <= full_score", name="score_within_full"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(
        ForeignKey("exams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(
        ForeignKey("subjects.name", ondelete="CASCADE"), nullable=False, index=True
    )
    full_score: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    exam: Mapped["Exam"] = relationship(back_populates="scores")
    subject_ref: Mapped["Subject"] = relationship(back_populates="scores")  # noqa: F821

    def __repr__(self) -> str:
        return f"<Score {self.subject} {self.score}/{self.full_score}>"


class ExamErrorModule(Base, TimestampMixin):
    """错误明细第一层：某科目下的模块。"""

    __tablename__ = "exam_error_modules"
    __table_args__ = (
        UniqueConstraint("exam_id", "subject", "module", name="uq_err_module"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    exam_id: Mapped[int] = mapped_column(
        ForeignKey("exams.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    module: Mapped[str] = mapped_column(String(200), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    exam: Mapped["Exam"] = relationship(back_populates="error_modules")
    items: Mapped[list["ExamErrorItem"]] = relationship(
        back_populates="module_ref", cascade="all, delete-orphan", order_by="ExamErrorItem.id"
    )

    def __repr__(self) -> str:
        return f"<ErrModule {self.subject}/{self.module}>"


class ExamErrorItem(Base, TimestampMixin):
    """错误明细第二层：具体知识点 + 错题数 + 失分 + 原因。"""

    __tablename__ = "exam_error_items"
    __table_args__ = (
        CheckConstraint("count > 0", name="count_positive"),
        CheckConstraint("lost_points >= 0", name="lost_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    module_id: Mapped[int] = mapped_column(
        ForeignKey("exam_error_modules.id", ondelete="CASCADE"), nullable=False, index=True
    )
    topic: Mapped[str] = mapped_column(String(300), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    lost_points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reason: Mapped[str] = mapped_column(String(200), nullable=False, default="")

    module_ref: Mapped["ExamErrorModule"] = relationship(back_populates="items")

    def __repr__(self) -> str:
        return f"<ErrItem {self.topic} x{self.count} -{self.lost_points}>"