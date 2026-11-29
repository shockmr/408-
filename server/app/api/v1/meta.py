"""健康检查与看板汇总。"""

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.crud import daily, exams
from app.schemas import StatsSummary

router = APIRouter()


@router.get("/health", summary="健康检查")
def health(db: Session = Depends(get_db)) -> dict:
    """真的去 ping 一次库，而不是只回 200——只回 200 的探针查不出库挂了。"""
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/stats", response_model=StatsSummary, summary="看板汇总")
def stats(db: Session = Depends(get_db)) -> dict:
    base = daily.summary(db)
    wrong = exams.wrong_question_stats(db)
    return {
        **base,
        "wrong_total": wrong["total"],
        "wrong_pending": wrong["pending"],
    }