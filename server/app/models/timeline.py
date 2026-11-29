"""总时间轴：阶段 → 里程碑。关键日期单独一张表。"""

import datetime as dt

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Stage(Base, TimestampMixin):
    """基础 / 强化 / 冲刺三个阶段。起止日期可为空（前端用 ____ 表示待填）。"""

    __tablename__ = "stages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    start_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    milestones: Mapped[list["Milestone"]] = relationship(
        back_populates="stage", cascade="all, delete-orphan", order_by="Milestone.sort_order"
    )

    def __repr__(self) -> str:
        return f"<Stage {self.name}>"


class Milestone(Base, TimestampMixin):
    """某阶段下某科目的里程碑任务。"""

    __tablename__ = "milestones"
    __table_args__ = (
        # 同一阶段 + 同一科目下任务名唯一，避免重复录入
        UniqueConstraint("stage_id", "subject", "title", name="uq_milestone_stage_subject_title"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stage_id: Mapped[int] = mapped_column(
        ForeignKey("stages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(
        ForeignKey("subjects.name", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    done: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    stage: Mapped["Stage"] = relationship(back_populates="milestones")
    subject_ref: Mapped["Subject"] = relationship(back_populates="milestones")  # noqa: F821

    def __repr__(self) -> str:
        return f"<Milestone {self.title} done={self.done}>"


class KeyDate(Base, TimestampMixin):
    """报名 / 现场确认 / 初试 / 历次月考等关键节点。"""

    __tablename__ = "key_dates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return f"<KeyDate {self.label}>"