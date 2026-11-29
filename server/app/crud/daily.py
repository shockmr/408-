"""每日日志 CRUD。

两个派生逻辑集中在这里：
  1. day（第几天）—— 按 log_date 升序的序号，不落库
  2. task code（T-MMDD-NN）—— 同一天内递增，跨天重新计数

为什么 day 不落库：补录一条更早日期的日志时，后面所有日志的 day 都要 +1。
存字段就得批量 UPDATE 且并发下极易错位；算出来永远是对的。
"""

import datetime as dt
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import (
    BadRequestError,
    BusinessRuleError,
    ConflictError,
    NotFoundError,
)
from app.crud.base import commit_or_rollback, paginate
from app.models import DailyLog, DailyTask, StudyDuration, Subject
from app.schemas import DailyLogCreate, DailyLogUpdate, DailyTaskCreate, DailyTaskUpdate

TASK_CODE_RE = re.compile(r"^T-(\d{4})-(\d{2,3})$")


# ---------------------------------------------------------------------------
# 派生辅助
# ---------------------------------------------------------------------------


def _day_index(db: Session, log_date: dt.date) -> int:
    """第几天 = 该日期之前（含）的日志条数。

    用 count 而不是 row_number 窗口函数：SQLite 3.25+ 才支持窗口函数，
    count 在两种数据库上都是同一份 SQL。
    """
    total = db.scalar(
        select(func.count()).select_from(DailyLog).where(DailyLog.log_date <= log_date)
    )
    return int(total or 0)


def _next_task_code(db: Session, log_date: dt.date, log_id: int) -> str:
    """生成 T-MMDD-NN。NN 在同一天已有任务的基础上 +1。"""
    prefix = f"T-{log_date.month:02d}{log_date.day:02d}-"
    existing = db.scalars(
        select(DailyTask.code).where(DailyTask.log_id == log_id, DailyTask.code.like(f"{prefix}%"))
    ).all()
    max_seq = 0
    for code in existing:
        m = TASK_CODE_RE.match(code)
        if m:
            max_seq = max(max_seq, int(m.group(2)))
    return f"{prefix}{max_seq + 1:02d}"


def _get_log_by_date(db: Session, log_date: dt.date) -> DailyLog | None:
    return db.scalar(select(DailyLog).where(DailyLog.log_date == log_date))


def get_log(db: Session, log_id: int) -> DailyLog:
    obj = db.get(DailyLog, log_id)
    if obj is None:
        raise NotFoundError(f"日志 {log_id} 不存在")
    return obj


def _ensure_subjects(db: Session, names: list[str]) -> None:
    """一次性校验科目都存在，省得逐条等外键报错。"""
    if not names:
        return
    found = set(db.scalars(select(Subject.name).where(Subject.name.in_(set(names)))).all())
    missing = set(names) - found
    if missing:
        raise BusinessRuleError(f"科目不存在：{', '.join(sorted(missing))}")


# ---------------------------------------------------------------------------
# 日志查询
# ---------------------------------------------------------------------------


def list_logs(
    db: Session,
    *,
    start: dt.date | None = None,
    end: dt.date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[tuple[DailyLog, int]], int]:
    """返回 [(日志, day序号)] 与总数。day 用整体序号而不是页内序号。"""
    stmt = select(DailyLog).order_by(DailyLog.log_date.desc())
    if start:
        stmt = stmt.where(DailyLog.log_date >= start)
    if end:
        stmt = stmt.where(DailyLog.log_date <= end)

    rows, total = paginate(db, stmt, limit=limit, offset=offset)
    # 当前页每条都单独算 day：day 是全量序号，不能只按页内偏移推算（跨页会错）
    marked = [(log, _day_index(db, log.log_date)) for log in rows]
    return marked, total


def get_log_detail(db: Session, log_id: int) -> tuple[DailyLog, int]:
    obj = db.get(DailyLog, log_id)
    if obj is None:
        raise NotFoundError(f"日志 {log_id} 不存在")
    return obj, _day_index(db, obj.log_date)


# ---------------------------------------------------------------------------
# 日志写入
# ---------------------------------------------------------------------------


def create_log(db: Session, payload: DailyLogCreate) -> tuple[DailyLog, int]:
    if _get_log_by_date(db, payload.log_date) is not None:
        raise ConflictError(f"{payload.log_date} 的日志已存在")

    _ensure_subjects(db, [t.subject for t in payload.tasks] + [d.subject for d in payload.durations])

    log = DailyLog(log_date=payload.log_date, reflection=payload.reflection)
    db.add(log)
    db.flush()  # 拿 log.id 才能建子记录

    for task in payload.tasks:
        db.add(
            DailyTask(
                log_id=log.id,
                code=task.code or _next_task_code(db, payload.log_date, log.id),
                subject=task.subject,
                title=task.title,
                stage=task.stage,
                status=task.status,
                reason=(task.reason or None) if task.status == "undone" else None,
            )
        )
        db.flush()

    for dur in payload.durations:
        db.add(StudyDuration(log_id=log.id, subject=dur.subject, hours=dur.hours))

    commit_or_rollback(db)
    db.refresh(log)
    return log, _day_index(db, log.log_date)


def update_log(db: Session, log_id: int, payload: DailyLogUpdate) -> tuple[DailyLog, int]:
    log = get_log(db, log_id)
    data = payload.model_dump(exclude_unset=True)

    if "reflection" in data:
        log.reflection = data["reflection"] or ""

    if "durations" in data and data["durations"] is not None:
        _ensure_subjects(db, [d.subject for d in payload.durations])
        # 整体替换：先清空再插入，前端提交的是当天完整数组
        for old in list(log.durations):
            db.delete(old)
        db.flush()
        for dur in payload.durations:
            db.add(StudyDuration(log_id=log.id, subject=dur.subject, hours=dur.hours))

    commit_or_rollback(db)
    db.refresh(log)
    return log, _day_index(db, log.log_date)


def delete_log(db: Session, log_id: int) -> None:
    """删除日志会连带删掉当天全部任务与时长（模型 cascade）。"""
    log = get_log(db, log_id)
    db.delete(log)
    commit_or_rollback(db)


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------


def get_task(db: Session, task_id: int) -> DailyTask:
    obj = db.get(DailyTask, task_id)
    if obj is None:
        raise NotFoundError(f"任务 {task_id} 不存在")
    return obj


def create_task(db: Session, log_id: int, payload: DailyTaskCreate) -> DailyTask:
    log = get_log(db, log_id)
    _ensure_subjects(db, [payload.subject])

    code = payload.code
    if code:
        if TASK_CODE_RE.match(code) is None:
            raise BadRequestError("任务编号格式应为 T-MMDD-NN，例如 T-0824-01")
        if db.scalar(select(DailyTask).where(DailyTask.code == code)) is not None:
            raise ConflictError(f"任务编号 {code} 已存在")
    else:
        code = _next_task_code(db, log.log_date, log.id)

    task = DailyTask(
        log_id=log.id,
        code=code,
        subject=payload.subject,
        title=payload.title,
        stage=payload.stage,
        status=payload.status,
        reason=(payload.reason or None) if payload.status == "undone" else None,
    )
    db.add(task)
    commit_or_rollback(db)
    db.refresh(task)
    return task


def update_task(db: Session, task_id: int, payload: DailyTaskUpdate) -> DailyTask:
    task = get_task(db, task_id)
    data = payload.model_dump(exclude_unset=True)

    if "subject" in data:
        _ensure_subjects(db, [data["subject"]])

    new_status = data.get("status", task.status)
    if new_status == "undone":
        # 切换到 undone 时必须已有原因，或本次一并带上
        reason = data.get("reason", task.reason)
        if not (reason or "").strip():
            raise BusinessRuleError("状态改为 undone 时必须填写未完成原因")
    elif "status" in data:
        # 从 undone 改回其他状态时清掉原因，避免脏数据残留在详情页
        data["reason"] = None

    for field, value in data.items():
        setattr(task, field, value)
    commit_or_rollback(db)
    db.refresh(task)
    return task


def delete_task(db: Session, task_id: int) -> None:
    task = get_task(db, task_id)
    db.delete(task)
    commit_or_rollback(db)


# ---------------------------------------------------------------------------
# 时长
# ---------------------------------------------------------------------------


def set_duration(db: Session, log_id: int, subject: str, hours: float) -> StudyDuration:
    """录入/更新某天某科时长（upsert 语义，前端只调一个接口）。"""
    if hours < 0 or hours > 24:
        raise BusinessRuleError("学习时长必须在 0~24 小时之间")
    log = get_log(db, log_id)
    _ensure_subjects(db, [subject])

    obj = db.scalar(
        select(StudyDuration).where(
            StudyDuration.log_id == log.id, StudyDuration.subject == subject
        )
    )
    if obj is None:
        obj = StudyDuration(log_id=log.id, subject=subject, hours=hours)
        db.add(obj)
    else:
        obj.hours = hours

    commit_or_rollback(db)
    db.refresh(obj)
    return obj


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


def summary(db: Session) -> dict:
    """看板汇总。全部实时聚合，不做冗余计数表。"""
    total_days = db.scalar(select(func.count()).select_from(DailyLog)) or 0
    total_hours = db.scalar(select(func.coalesce(func.sum(StudyDuration.hours), 0))) or 0

    tasks_total = db.scalar(select(func.count()).select_from(DailyTask)) or 0
    tasks_done = (
        db.scalar(select(func.count()).select_from(DailyTask).where(DailyTask.status == "done"))
        or 0
    )

    hours_rows = db.execute(
        select(StudyDuration.subject, func.coalesce(func.sum(StudyDuration.hours), 0))
        .group_by(StudyDuration.subject)
        .order_by(StudyDuration.subject)
    ).all()

    return {
        "total_days": int(total_days),
        "total_hours": round(float(total_hours), 2),
        "tasks_total": int(tasks_total),
        "tasks_done": int(tasks_done),
        "tasks_done_rate": round(tasks_done / tasks_total * 100, 1) if tasks_total else 0.0,
        "hours_by_subject": {subj: round(float(h), 2) for subj, h in hours_rows},
    }


__all__ = [
    "list_logs",
    "get_log_detail",
    "create_log",
    "update_log",
    "delete_log",
    "create_task",
    "update_task",
    "delete_task",
    "set_duration",
    "summary",
    "get_log",
    "get_task",
]

# 供 selectinload 预加载关系使用
EAGER_LOG = (selectinload(DailyLog.tasks), selectinload(DailyLog.durations))