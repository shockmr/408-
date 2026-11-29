"""月考接口。

详情走 crud.exam_detail（带派生得分率与趋势），列表走精简版。
"""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import exams as crud
from app.schemas import ExamCreate, ExamUpdate

router = APIRouter()


@router.get("", summary="考试列表（含得分率与趋势）")
def list_exams(db: Session = Depends(get_db)):
    exams = crud.list_exams(db)
    return [crud.exam_detail(db, e.id) for e in exams]


@router.get("/{exam_id}", summary="考试详情")
def get_exam(exam_id: int, db: Session = Depends(get_db)):
    return crud.exam_detail(db, exam_id)


@router.post("", status_code=status.HTTP_201_CREATED, summary="新建考试")
def create_exam(payload: ExamCreate, db: Session = Depends(get_db)):
    exam = crud.create_exam(db, payload)
    return crud.exam_detail(db, exam.id)


@router.patch("/{exam_id}", summary="修改考试（分数与明细整体替换）")
def update_exam(exam_id: int, payload: ExamUpdate, db: Session = Depends(get_db)):
    crud.update_exam(db, exam_id, payload)
    return crud.exam_detail(db, exam_id)


@router.delete("/{exam_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除考试")
def delete_exam(exam_id: int, db: Session = Depends(get_db)):
    crud.delete_exam(db, exam_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)