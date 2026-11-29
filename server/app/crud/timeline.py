"""时间轴 CRUD：阶段、里程碑、关键日期。"""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.crud.base import commit_or_rollback
from app.models import KeyDate, Milestone, Stage
from app.schemas import (
    KeyDateCreate,
    KeyDateUpdate,
    MilestoneCreate,
    MilestoneUpdate,
    StageCreate,
    StageUpdate,
)


# ---------------------------------------------------------------------------
# 阶段
# ---------------------------------------------------------------------------


def list_stages(db: Session) -> list[Stage]:
    # selectinload 一次把里程碑捞回来，避免每个阶段再查一次（N+1）
    stmt = (
        select(Stage)
        .options(selectinload(Stage.milestones))
        .order_by(Stage.sort_order, Stage.id)
    )
    return list(db.scalars(stmt).all())


def get_stage(db: Session, stage_id: int) -> Stage:
    obj = db.get(Stage, stage_id)
    if obj is None:
        raise NotFoundError(f"阶段 {stage_id} 不存在")
    return obj


def create_stage(db: Session, payload: StageCreate) -> Stage:
    if db.scalar(select(Stage).where(Stage.name == payload.name)) is not None:
        raise ConflictError(f"阶段 {payload.name} 已存在")
    obj = Stage(**payload.model_dump())
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def update_stage(db: Session, stage_id: int, payload: StageUpdate) -> Stage:
    obj = get_stage(db, stage_id)
    data = payload.model_dump(exclude_unset=True)

    # 只改一端时，要用库里的另一段做区间校验，否则 5/1~5/10 改成 6/1 起会漏检
    start = data.get("start_date", obj.start_date)
    end = data.get("end_date", obj.end_date)
    if start and end and start > end:
        raise BusinessRuleError("阶段开始日期不能晚于结束日期")

    if "name" in data and data["name"] != obj.name:
        if db.scalar(select(Stage).where(Stage.name == data["name"])) is not None:
            raise ConflictError(f"阶段 {data['name']} 已存在")

    for field, value in data.items():
        setattr(obj, field, value)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def delete_stage(db: Session, stage_id: int) -> None:
    """级联删除该阶段下全部里程碑（模型上声明了 cascade）。"""
    obj = get_stage(db, stage_id)
    db.delete(obj)
    commit_or_rollback(db)


# ---------------------------------------------------------------------------
# 里程碑
# ---------------------------------------------------------------------------


def list_milestones(db: Session, stage_id: int | None = None) -> list[Milestone]:
    stmt = select(Milestone).order_by(Milestone.stage_id, Milestone.sort_order, Milestone.id)
    if stage_id is not None:
        stmt = stmt.where(Milestone.stage_id == stage_id)
    return list(db.scalars(stmt).all())


def get_milestone(db: Session, milestone_id: int) -> Milestone:
    obj = db.get(Milestone, milestone_id)
    if obj is None:
        raise NotFoundError(f"里程碑 {milestone_id} 不存在")
    return obj


def create_milestone(db: Session, stage_id: int, payload: MilestoneCreate) -> Milestone:
    get_stage(db, stage_id)  # 阶段不存在就直接 404，而不是等外键报错
    dup = select(Milestone).where(
        Milestone.stage_id == stage_id,
        Milestone.subject == payload.subject,
        Milestone.title == payload.title,
    )
    if db.scalar(dup) is not None:
        raise ConflictError(
            f"阶段 {stage_id} 下 {payload.subject} 已有同名里程碑「{payload.title}」"
        )
    obj = Milestone(stage_id=stage_id, **payload.model_dump())
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def update_milestone(db: Session, milestone_id: int, payload: MilestoneUpdate) -> Milestone:
    obj = get_milestone(db, milestone_id)
    data = payload.model_dump(exclude_unset=True)

    if "title" in data and data["title"] != obj.title:
        dup = select(Milestone).where(
            Milestone.stage_id == obj.stage_id,
            Milestone.subject == obj.subject,
            Milestone.title == data["title"],
            Milestone.id != obj.id,
        )
        if db.scalar(dup) is not None:
            raise ConflictError(f"同阶段同科目下已存在「{data['title']}」")

    for field, value in data.items():
        setattr(obj, field, value)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def delete_milestone(db: Session, milestone_id: int) -> None:
    obj = get_milestone(db, milestone_id)
    db.delete(obj)
    commit_or_rollback(db)


# ---------------------------------------------------------------------------
# 关键日期
# ---------------------------------------------------------------------------


def list_key_dates(db: Session) -> list[KeyDate]:
    return list(db.scalars(select(KeyDate).order_by(KeyDate.sort_order, KeyDate.id)).all())


def get_key_date(db: Session, key_date_id: int) -> KeyDate:
    obj = db.get(KeyDate, key_date_id)
    if obj is None:
        raise NotFoundError(f"关键日期 {key_date_id} 不存在")
    return obj


def create_key_date(db: Session, payload: KeyDateCreate) -> KeyDate:
    if db.scalar(select(KeyDate).where(KeyDate.label == payload.label)) is not None:
        raise ConflictError(f"关键日期「{payload.label}」已存在")
    obj = KeyDate(**payload.model_dump())
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def update_key_date(db: Session, key_date_id: int, payload: KeyDateUpdate) -> KeyDate:
    obj = get_key_date(db, key_date_id)
    data = payload.model_dump(exclude_unset=True)
    if "label" in data and data["label"] != obj.label:
        if db.scalar(select(KeyDate).where(KeyDate.label == data["label"])) is not None:
            raise ConflictError(f"关键日期「{data['label']}」已存在")
    for field, value in data.items():
        setattr(obj, field, value)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def delete_key_date(db: Session, key_date_id: int) -> None:
    obj = get_key_date(db, key_date_id)
    db.delete(obj)
    commit_or_rollback(db)