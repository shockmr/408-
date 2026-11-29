"""错题接口。"""

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import exams as crud
from app.schemas import (
    PageMeta,
    WrongQuestionCreate,
    WrongQuestionOut,
    WrongQuestionUpdate,
)

router = APIRouter()


@router.get("", summary="错题列表（可按科目/模块/状态/关键字筛选）")
def list_wrong_questions(
    subject: str | None = None,
    module: str | None = None,
    wq_status: str | None = Query(default=None, alias="status", description="待复习 / 已掌握"),
    keyword: str | None = Query(default=None, description="搜题目或原因"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = crud.list_wrong_questions(
        db,
        subject=subject,
        module=module,
        status=wq_status,
        keyword=keyword,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [WrongQuestionOut.model_validate(r) for r in rows],
        "meta": PageMeta(total=total, limit=limit, offset=offset),
    }


@router.get("/stats", summary="错题统计")
def stats(db: Session = Depends(get_db)):
    return crud.wrong_question_stats(db)


@router.get("/{wq_id}", response_model=WrongQuestionOut, summary="错题详情")
def get_wrong_question(wq_id: int, db: Session = Depends(get_db)):
    return crud.get_wrong_question(db, wq_id)


@router.post("", response_model=WrongQuestionOut, status_code=status.HTTP_201_CREATED, summary="录入错题")
def create_wrong_question(payload: WrongQuestionCreate, db: Session = Depends(get_db)):
    return crud.create_wrong_question(db, payload)


@router.patch("/{wq_id}", response_model=WrongQuestionOut, summary="修改错题（标记已掌握等）")
def update_wrong_question(wq_id: int, payload: WrongQuestionUpdate, db: Session = Depends(get_db)):
    return crud.update_wrong_question(db, wq_id, payload)


@router.delete("/{wq_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除错题")
def delete_wrong_question(wq_id: int, db: Session = Depends(get_db)):
    crud.delete_wrong_question(db, wq_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)