"""错题与月考 CRUD。

月考的趋势（↑5分 / ↓3分 / —）必须跟"上一场考试"比，
所以读取时要把所有考试按顺序排好、取前一场同科目分数。
这里是唯一需要跨记录算派生值的地方。
"""

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, selectinload

from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.crud.base import commit_or_rollback, paginate
from app.models import (
    Exam,
    ExamErrorItem,
    ExamErrorModule,
    ExamSubjectScore,
    Subject,
    WrongQuestion,
)
from app.schemas import (
    ExamCreate,
    ExamUpdate,
    WrongQuestionCreate,
    WrongQuestionUpdate,
)

# ---------------------------------------------------------------------------
# 错题
# ---------------------------------------------------------------------------


def list_wrong_questions(
    db: Session,
    *,
    subject: str | None = None,
    module: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[WrongQuestion], int]:
    stmt = select(WrongQuestion).order_by(WrongQuestion.subject, WrongQuestion.module, WrongQuestion.code)
    if subject:
        stmt = stmt.where(WrongQuestion.subject == subject)
    if module:
        stmt = stmt.where(WrongQuestion.module == module)
    if status:
        stmt = stmt.where(WrongQuestion.status == status)
    if keyword:
        # 题目/原因都搜，前端只有一个搜索框
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            WrongQuestion.topic.like(pattern) | WrongQuestion.reason.like(pattern)
        )
    return paginate(db, stmt, limit=limit, offset=offset)


def get_wrong_question(db: Session, wq_id: int) -> WrongQuestion:
    obj = db.get(WrongQuestion, wq_id)
    if obj is None:
        raise NotFoundError(f"错题 {wq_id} 不存在")
    return obj


def _next_wrong_code(db: Session, subject: str) -> str:
    """生成 C-{科目}-{序号}，序号在本科目内递增。"""
    prefix = f"C-{subject}-"
    codes = db.scalars(
        select(WrongQuestion.code).where(WrongQuestion.code.like(f"{prefix}%"))
    ).all()
    max_seq = 0
    for code in codes:
        tail = code[len(prefix):]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"{prefix}{max_seq + 1:03d}"


def create_wrong_question(db: Session, payload: WrongQuestionCreate) -> WrongQuestion:
    if db.get(Subject, payload.subject) is None:
        raise BusinessRuleError(f"科目 {payload.subject} 不存在")

    code = payload.code or _next_wrong_code(db, payload.subject)
    if db.scalar(select(WrongQuestion).where(WrongQuestion.code == code)) is not None:
        raise ConflictError(f"错题编号 {code} 已存在")

    obj = WrongQuestion(
        code=code,
        subject=payload.subject,
        module=payload.module,
        topic=payload.topic,
        reason=payload.reason or "",
        status=payload.status,
        img_key=payload.img_key,
    )
    db.add(obj)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def update_wrong_question(db: Session, wq_id: int, payload: WrongQuestionUpdate) -> WrongQuestion:
    obj = get_wrong_question(db, wq_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    commit_or_rollback(db)
    db.refresh(obj)
    return obj


def delete_wrong_question(db: Session, wq_id: int) -> None:
    obj = get_wrong_question(db, wq_id)
    db.delete(obj)
    commit_or_rollback(db)


def wrong_question_stats(db: Session) -> dict:
    """按科目 × 状态计数，错题本首屏用。"""
    rows = db.execute(
        select(WrongQuestion.subject, WrongQuestion.status, func.count())
        .group_by(WrongQuestion.subject, WrongQuestion.status)
        .order_by(WrongQuestion.subject)
    ).all()
    by_subject: dict[str, dict[str, int]] = {}
    for subject, status, cnt in rows:
        by_subject.setdefault(subject, {})[status] = int(cnt)
    total = sum(sum(v.values()) for v in by_subject.values())
    pending = sum(v.get("待复习", 0) for v in by_subject.values())
    return {"total": total, "pending": pending, "by_subject": by_subject}


# ---------------------------------------------------------------------------
# 月考
# ---------------------------------------------------------------------------


def _exam_order_key(exam: Exam) -> tuple:
    """展示排序键：有日期的按日期升序，无日期的按录入顺序排最后。"""
    return (exam.date is None, exam.date or dt.date.min, exam.id)


def list_exams(db: Session) -> list[Exam]:
    stmt = (
        select(Exam)
        .options(
            selectinload(Exam.scores),
            selectinload(Exam.error_modules).selectinload(ExamErrorModule.items),
        )
        .order_by(Exam.date.is_(None), Exam.date, Exam.id)
    )
    return list(db.scalars(stmt).all())


def get_exam(db: Session, exam_id: int) -> Exam:
    obj = db.get(Exam, exam_id)
    if obj is None:
        raise NotFoundError(f"考试 {exam_id} 不存在")
    return obj


def _trend_map(db: Session) -> dict[tuple[int, str], str]:
    """(exam_id, subject) → '↑ 5 分' / '↓ 3 分' / '—'。

    一次扫全表算出，避免每条分数都去查一次上一场。

    按 id（录入顺序）而不是按 date 排：月考日期在录入时通常还是占位符（NULL），
    若按 date 排序，有日期的场次会排到无日期的前面，"上一场"就找错了
    —— 表现为趋势永远显示 '—'。录入顺序才是可靠的时间线。
    """
    exams = list(db.scalars(select(Exam).order_by(Exam.id)).all())
    score_rows = db.execute(
        select(ExamSubjectScore.exam_id, ExamSubjectScore.subject, ExamSubjectScore.score)
    ).all()
    by_exam: dict[int, dict[str, int]] = {}
    for exam_id, subject, score in score_rows:
        by_exam.setdefault(exam_id, {})[subject] = score

    result: dict[tuple[int, str], str] = {}
    for idx, exam in enumerate(exams):
        current = by_exam.get(exam.id, {})
        prev = by_exam.get(exams[idx - 1].id, {}) if idx > 0 else {}
        for subject, score in current.items():
            if subject not in prev:
                result[(exam.id, subject)] = "—"
                continue
            delta = score - prev[subject]
            # 中国习惯：涨用 ↑，跌用 ↓，持平用 —
            result[(exam.id, subject)] = (
                f"↑ {delta} 分" if delta > 0 else (f"↓ {abs(delta)} 分" if delta < 0 else "—")
            )
    return result


def _decide_full_score(db: Session, subject: str, given: int | None) -> int:
    """满分优先级：请求显式给 > 科目表配置 > 150。"""
    if given is not None:
        return given
    subject_obj = db.get(Subject, subject)
    return subject_obj.full_score if subject_obj else 150


def _replace_children(db: Session, exam: Exam, payload: ExamCreate | ExamUpdate) -> None:
    """整场考试的分数与错题明细都是整体替换，避免逐条 diff 的复杂度。"""
    data = payload.model_dump(exclude_unset=True)

    if "subjects" in data and data["subjects"] is not None:
        db.execute(delete(ExamSubjectScore).where(ExamSubjectScore.exam_id == exam.id))
        db.flush()
        for item in payload.subjects or []:
            full = _decide_full_score(db, item.subject, item.full_score)
            if item.score > full:
                # details 用与 validation_error 相同的 {field, message} 结构，
                # 前端只写一套错误渲染逻辑就能同时处理两类 422
                raise BusinessRuleError(
                    f"{item.subject} 得分 {item.score} 超过满分 {full}",
                    details=[
                        {
                            "field": f"subjects.{item.subject}.score",
                            "message": f"得分不能超过满分 {full}",
                            "type": "value_error",
                        }
                    ],
                )
            db.add(
                ExamSubjectScore(
                    exam_id=exam.id,
                    subject=item.subject,
                    full_score=full,
                    score=item.score,
                )
            )

    if "errors" in data and data["errors"] is not None:
        # 明细两级都用 CASCADE 删，但先删 module 更省事（item 会跟着走）
        db.execute(delete(ExamErrorModule).where(ExamErrorModule.exam_id == exam.id))
        db.flush()
        for group in payload.errors or []:
            for m_idx, module in enumerate(group.modules):
                module_obj = ExamErrorModule(
                    exam_id=exam.id,
                    subject=group.subject,
                    module=module.module,
                    sort_order=m_idx,
                )
                db.add(module_obj)
                db.flush()
                for item in module.items:
                    db.add(
                        ExamErrorItem(
                            module_id=module_obj.id,
                            topic=item.topic,
                            count=item.count,
                            lost_points=item.lost_points,
                            reason=item.reason or "",
                        )
                    )


def create_exam(db: Session, payload: ExamCreate) -> Exam:
    if db.scalar(
        select(Exam).where(Exam.name == payload.name, Exam.date == payload.date)
    ) is not None:
        raise ConflictError(f"考试「{payload.name}」在 {payload.date} 已存在")

    exam = Exam(name=payload.name, date=payload.date, note=payload.note)
    db.add(exam)
    db.flush()
    _replace_children(db, exam, payload)
    commit_or_rollback(db)
    db.refresh(exam)
    return exam


def update_exam(db: Session, exam_id: int, payload: ExamUpdate) -> Exam:
    exam = get_exam(db, exam_id)
    data = payload.model_dump(exclude_unset=True)

    new_name = data.get("name", exam.name)
    new_date = data.get("date", exam.date)
    if ("name" in data or "date" in data) and (new_name != exam.name or new_date != exam.date):
        dup = select(Exam).where(Exam.name == new_name, Exam.date == new_date, Exam.id != exam.id)
        if db.scalar(dup) is not None:
            raise ConflictError(f"考试「{new_name}」在 {new_date} 已存在")

    for field in ("name", "date", "note"):
        if field in data:
            setattr(exam, field, data[field])

    _replace_children(db, exam, payload)
    commit_or_rollback(db)
    db.refresh(exam)
    return exam


def delete_exam(db: Session, exam_id: int) -> None:
    exam = get_exam(db, exam_id)
    db.delete(exam)
    commit_or_rollback(db)


def exam_detail(db: Session, exam_id: int) -> dict:
    """单场考试 + 派生得分率 + 涨跌趋势。"""
    exam = get_exam(db, exam_id)
    trend = _trend_map(db)

    scores = []
    for s in sorted(exam.scores, key=lambda x: x.subject):
        scores.append(
            {
                "subject": s.subject,
                "full_score": s.full_score,
                "score": s.score,
                "rate": round(s.score / s.full_score * 100, 1) if s.full_score else 0.0,
                "trend": trend.get((exam.id, s.subject), "—"),
            }
        )

    groups: dict[str, list[dict]] = {}
    for module in sorted(exam.error_modules, key=lambda m: (m.sort_order, m.id)):
        groups.setdefault(module.subject, []).append(
            {
                "module": module.module,
                "items": [
                    {
                        "topic": i.topic,
                        "count": i.count,
                        "lost_points": i.lost_points,
                        "reason": i.reason,
                    }
                    for i in sorted(module.items, key=lambda x: x.id)
                ],
            }
        )

    total_full = sum(s["full_score"] for s in scores)
    total_score = sum(s["score"] for s in scores)

    return {
        "id": exam.id,
        "name": exam.name,
        "date": exam.date,
        "note": exam.note,
        "subjects": scores,
        "errors": [{"subject": k, "modules": v} for k, v in groups.items()],
        "total_full": total_full,
        "total_score": total_score,
        "total_rate": round(total_score / total_full * 100, 1) if total_full else 0.0,
    }


__all__ = [
    "list_wrong_questions",
    "get_wrong_question",
    "create_wrong_question",
    "update_wrong_question",
    "delete_wrong_question",
    "wrong_question_stats",
    "list_exams",
    "get_exam",
    "create_exam",
    "update_exam",
    "delete_exam",
    "exam_detail",
]