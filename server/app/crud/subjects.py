"""科目 CRUD。科目是引用维度，删除会被外键 RESTRICT 拦住。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.crud.base import commit_or_rollback
from app.models import Subject
from app.schemas import SubjectCreate, SubjectUpdate


def list_subjects(db: Session) -> list[Subject]:
    return list(db.scalars(select(Subject).order_by(Subject.sort_order, Subject.name)).all())


def get_subject(db: Session, name: str) -> Subject:
    obj = db.get(Subject, name)
    if obj is None:
        raise NotFoundError(f"科目 {name} 不存在")
    return obj


def create_subject(db: Session, payload: SubjectCreate) -> Subject:
    if db.get(Subject, payload.name) is not None:
        raise ConflictError(f"科目 {payload.name} 已存在")
    obj = Subject(**payload.model_dump())
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def update_subject(db: Session, name: str, payload: SubjectUpdate) -> Subject:
    obj = get_subject(db, name)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def delete_subject(db: Session, name: str) -> None:
    """科目被日志/错题/月考引用时，外键 RESTRICT 会阻止删除（→409）。"""
    obj = get_subject(db, name)
    db.delete(obj)
    commit_or_rollback(db)