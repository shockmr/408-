"""科目：四科的静态配置，作为其他表的引用维度。"""

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Subject(Base, TimestampMixin):
    __tablename__ = "subjects"

    # 用业务键（数二/英二/408/政治）当主键：前端所有数据都以科目名关联，
    # 用自增 id 反而要在每处做一次映射，容易出错。
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    full_score: Mapped[int] = mapped_column(Integer, nullable=False)
    color: Mapped[str] = mapped_column(String(16), nullable=False, default="#64748b")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    milestones: Mapped[list["Milestone"]] = relationship(  # noqa: F821
        back_populates="subject_ref", cascade="all, delete-orphan"
    )
    durations: Mapped[list["StudyDuration"]] = relationship(  # noqa: F821
        back_populates="subject_ref", cascade="all, delete-orphan"
    )
    scores: Mapped[list["ExamSubjectScore"]] = relationship(  # noqa: F821
        back_populates="subject_ref", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Subject {self.name}>"