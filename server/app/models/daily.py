"""每日日志：一天 → 多条任务 + 各科时长 + 一段复盘。

day（第几天）不落库：它是按日期排序算出来的序号，补录旧日期时若存成字段
必然与已有序号冲突。这里交给查询端用窗口函数/排序实时计算。
"""

import datetime as dt

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class DailyLog(Base, TimestampMixin):
    __tablename__ = "daily_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    log_date: Mapped[dt.date] = mapped_column(Date, nullable=False, unique=True, index=True)
    reflection: Mapped[str] = mapped_column(Text, nullable=False, default="")

    tasks: Mapped[list["DailyTask"]] = relationship(
        back_populates="log", cascade="all, delete-orphan", order_by="DailyTask.id"
    )
    durations: Mapped[list["StudyDuration"]] = relationship(
        back_populates="log", cascade="all, delete-orphan", order_by="StudyDuration.subject"
    )

    def __repr__(self) -> str:
        return f"<DailyLog {self.log_date}>"


class DailyTask(Base, TimestampMixin):
    """当天的学习任务。status 只有 done/undone/pending 三种，用 CHECK 约束卡死。"""

    __tablename__ = "daily_tasks"
    __table_args__ = (
        CheckConstraint("status IN ('done','undone','pending')", name="status_valid"),
        CheckConstraint("stage IN ('基础','强化','冲刺','复习')", name="stage_valid"),
        CheckConstraint("length(title) > 0", name="title_not_empty"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    log_id: Mapped[int] = mapped_column(
        ForeignKey("daily_logs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 对外可见的业务编号，如 T-0824-01；唯一约束保证不重复
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    subject: Mapped[str] = mapped_column(
        ForeignKey("subjects.name", ondelete="RESTRICT"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    stage: Mapped[str] = mapped_column(String(16), nullable=False, default="基础")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    # 仅在 status='undone' 时有意义：未完成原因
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    log: Mapped["DailyLog"] = relationship(back_populates="tasks")

    def __repr__(self) -> str:
        return f"<DailyTask {self.code} {self.status}>"


class StudyDuration(Base, TimestampMixin):
    """某天某科目的学习时长（小时）。一天一科只允许一条。"""

    __tablename__ = "study_durations"
    __table_args__ = (
        UniqueConstraint("log_id", "subject", name="uq_duration_log_subject"),
        # 0~24 小时，且允许 0.5 这种半小时间隔
        CheckConstraint("hours >= 0 AND hours <= 24", name="hours_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    log_id: Mapped[int] = mapped_column(
        ForeignKey("daily_logs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(
        ForeignKey("subjects.name", ondelete="RESTRICT"), nullable=False, index=True
    )
    hours: Mapped[float] = mapped_column(Numeric(4, 2), nullable=False, default=0)

    log: Mapped["DailyLog"] = relationship(back_populates="durations")
    subject_ref: Mapped["Subject"] = relationship(back_populates="durations")  # noqa: F821

    def __repr__(self) -> str:
        return f"<StudyDuration {self.subject} {self.hours}h>"