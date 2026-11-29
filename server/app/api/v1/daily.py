"""每日日志接口。

列表接口返回 day（第几天），所以响应不是纯 ORM 序列化，
而是手工组装 dict —— 派生字段无法从 ORM 对象上直接读到。
"""

import datetime as dt

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import daily as crud
from app.schemas import (
    DailyLogCreate,
    DailyLogOut,
    DailyLogPage,
    DailyLogUpdate,
    DailyTaskCreate,
    DailyTaskOut,
    DailyTaskUpdate,
    DurationIn,
    DurationOut,
)

router = APIRouter()


def _serialize(log, day: int) -> dict:
    """ORM 日志 → 响应 dict，补上 day 与 total_hours 两个派生字段。"""
    durations = [
        {"subject": d.subject, "hours": float(d.hours)} for d in log.durations
    ]
    return {
        "id": log.id,
        "log_date": log.log_date,
        "reflection": log.reflection,
        "day": day,
        "tasks": [
            {
                "id": t.id,
                "log_id": t.log_id,
                "code": t.code,
                "subject": t.subject,
                "title": t.title,
                "stage": t.stage,
                "status": t.status,
                "reason": t.reason,
            }
            for t in log.tasks
        ],
        "durations": durations,
        "total_hours": round(sum(d["hours"] for d in durations), 2),
    }


@router.get("", response_model=DailyLogPage, summary="日志列表（按日期倒序）")
def list_logs(
    start: dt.date | None = Query(default=None, description="起始日期，含"),
    end: dt.date | None = Query(default=None, description="结束日期，含"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = crud.list_logs(db, start=start, end=end, limit=limit, offset=offset)
    return {
        "items": [_serialize(log, day) for log, day in rows],
        "meta": {"total": total, "limit": limit, "offset": offset},
    }


@router.get("/by-date/{log_date}", response_model=DailyLogOut, summary="按日期查日志")
def get_by_date(log_date: dt.date, db: Session = Depends(get_db)):
    from app.core.errors import NotFoundError
    from app.crud.daily import _get_log_by_date  # 内部函数，仅此处复用

    log = _get_log_by_date(db, log_date)
    if log is None:
        raise NotFoundError(f"{log_date} 没有日志记录")
    return _serialize(log, crud._day_index(db, log_date))


@router.get("/{log_id}", response_model=DailyLogOut, summary="日志详情")
def get_log(log_id: int, db: Session = Depends(get_db)):
    log, day = crud.get_log_detail(db, log_id)
    return _serialize(log, day)


@router.post("", response_model=DailyLogOut, status_code=status.HTTP_201_CREATED, summary="新建日志")
def create_log(payload: DailyLogCreate, db: Session = Depends(get_db)):
    log, day = crud.create_log(db, payload)
    return _serialize(log, day)


@router.patch("/{log_id}", response_model=DailyLogOut, summary="修改日志（反思/时长）")
def update_log(log_id: int, payload: DailyLogUpdate, db: Session = Depends(get_db)):
    log, day = crud.update_log(db, log_id, payload)
    return _serialize(log, day)


@router.delete("/{log_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除日志")
def delete_log(log_id: int, db: Session = Depends(get_db)):
    crud.delete_log(db, log_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 任务 -------------------------------------------------------------------


@router.post(
    "/{log_id}/tasks",
    response_model=DailyTaskOut,
    status_code=status.HTTP_201_CREATED,
    summary="给日志加任务",
)
def create_task(log_id: int, payload: DailyTaskCreate, db: Session = Depends(get_db)):
    return crud.create_task(db, log_id, payload)


@router.patch("/tasks/{task_id}", response_model=DailyTaskOut, summary="修改任务（勾选/改状态）")
def update_task(task_id: int, payload: DailyTaskUpdate, db: Session = Depends(get_db)):
    return crud.update_task(db, task_id, payload)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除任务")
def delete_task(task_id: int, db: Session = Depends(get_db)):
    crud.delete_task(db, task_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- 时长 -------------------------------------------------------------------


@router.put("/{log_id}/durations/{subject}", response_model=DurationOut, summary="录入/更新某科时长")
def set_duration(
    log_id: int,
    subject: str,
    payload: DurationIn,
    db: Session = Depends(get_db),
):
    obj = crud.set_duration(db, log_id, subject, payload.hours)
    return {"subject": obj.subject, "hours": float(obj.hours)}