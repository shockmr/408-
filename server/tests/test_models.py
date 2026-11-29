"""模型层测试：约束是否真的生效。

这类测试比 CRUD 测试更重要——CRUD 写错了容易发现，
约束没落到库上却会静默放行脏数据。
"""

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    DailyLog,
    DailyTask,
    Exam,
    ExamSubjectScore,
    StudyDuration,
    Subject,
    SyllabusNode,
    WrongQuestion,
)


def test_subject_full_score_positive_but_not_enforced_by_check(db):  # noqa: ANN001
    """科目表没加 CHECK，靠 schema 层校验（记录这个设计选择）。"""
    db.add(Subject(name="数二", full_score=150, color="#3b82f6", sort_order=1))
    db.commit()
    assert db.get(Subject, "数二").full_score == 150


def test_task_status_check_constraint(seeded):  # noqa: ANN001
    log = DailyLog(log_date=dt.date(2026, 8, 24), reflection="")
    seeded.add(log)
    seeded.flush()

    seeded.add(
        DailyTask(
            log_id=log.id,
            code="T-0824-99",
            subject="数二",
            title="非法状态",
            stage="基础",
            status="unknown",  # 不在 done/undone/pending 内
        )
    )
    with pytest.raises(IntegrityError) as exc:
        seeded.commit()
    assert "CHECK constraint failed" in str(exc.value)


def test_task_stage_check_constraint(seeded):  # noqa: ANN001
    log = DailyLog(log_date=dt.date(2026, 8, 24), reflection="")
    seeded.add(log)
    seeded.flush()
    seeded.add(
        DailyTask(
            log_id=log.id,
            code="T-0824-98",
            subject="数二",
            title="非法阶段",
            stage="提高",  # 只有 基础/强化/冲刺/复习
            status="pending",
        )
    )
    with pytest.raises(IntegrityError):
        seeded.commit()


def test_duration_unique_per_day_subject(seeded):  # noqa: ANN001
    log = DailyLog(log_date=dt.date(2026, 8, 24), reflection="")
    seeded.add(log)
    seeded.flush()

    seeded.add(StudyDuration(log_id=log.id, subject="数二", hours=2))
    seeded.commit()

    seeded.add(StudyDuration(log_id=log.id, subject="数二", hours=3))
    with pytest.raises(IntegrityError) as exc:
        seeded.commit()
    assert "UNIQUE constraint failed" in str(exc.value)


def test_duration_hours_range_check(seeded):  # noqa: ANN001
    log = DailyLog(log_date=dt.date(2026, 8, 24), reflection="")
    seeded.add(log)
    seeded.flush()
    seeded.add(StudyDuration(log_id=log.id, subject="数二", hours=25))  # 超过 24
    with pytest.raises(IntegrityError):
        seeded.commit()


def test_foreign_key_rejects_unknown_subject(seeded):  # noqa: ANN001
    """PRAGMA foreign_keys=ON 是否真的打开——不打开这条会静默通过。"""
    log = DailyLog(log_date=dt.date(2026, 8, 24), reflection="")
    seeded.add(log)
    seeded.flush()
    seeded.add(StudyDuration(log_id=log.id, subject="化学", hours=1))
    with pytest.raises(IntegrityError) as exc:
        seeded.commit()
    assert "FOREIGN KEY constraint failed" in str(exc.value)


def test_cascade_delete_log_removes_children(seeded):  # noqa: ANN001
    log = DailyLog(log_date=dt.date(2026, 8, 24), reflection="")
    seeded.add(log)
    seeded.flush()
    seeded.add(
        DailyTask(log_id=log.id, code="T-0824-01", subject="数二", title="任务", stage="基础", status="pending")
    )
    seeded.add(StudyDuration(log_id=log.id, subject="数二", hours=1))
    seeded.commit()

    seeded.delete(log)
    seeded.commit()

    assert seeded.scalars(select(DailyTask)).all() == []
    assert seeded.scalars(select(StudyDuration)).all() == []


def test_score_cannot_exceed_full(seeded):  # noqa: ANN001
    exam = Exam(name="月考①", date=None)
    seeded.add(exam)
    seeded.flush()
    seeded.add(
        ExamSubjectScore(exam_id=exam.id, subject="数二", full_score=150, score=151)
    )
    with pytest.raises(IntegrityError) as exc:
        seeded.commit()
    assert "CHECK constraint failed" in str(exc.value)


def test_wrong_question_status_check(seeded):  # noqa: ANN001
    seeded.add(
        WrongQuestion(
            code="C-数二-001",
            subject="数二",
            module="高数",
            topic="极限",
            status="半掌握",  # 只有 待复习/已掌握
        )
    )
    with pytest.raises(IntegrityError):
        seeded.commit()


def test_syllabus_parent_fk_and_cascade(seeded):  # noqa: ANN001
    parent = SyllabusNode(subject="数二", title="第一章", depth=0)
    seeded.add(parent)
    seeded.flush()
    child = SyllabusNode(subject="数二", title="1.1 极限", parent_id=parent.id, depth=1)
    seeded.add(child)
    seeded.commit()

    seeded.delete(parent)
    seeded.commit()
    assert seeded.scalars(select(SyllabusNode)).all() == []  # 子树一起删


def test_syllabus_sibling_title_unique(seeded):  # noqa: ANN001
    parent = SyllabusNode(subject="数二", title="第一章", depth=0)
    seeded.add(parent)
    seeded.flush()
    seeded.add(SyllabusNode(subject="数二", title="1.1", parent_id=parent.id, depth=1))
    seeded.add(SyllabusNode(subject="数二", title="1.1", parent_id=parent.id, depth=1))
    with pytest.raises(IntegrityError):
        seeded.commit()


def test_daily_log_date_unique(seeded):  # noqa: ANN001
    seeded.add(DailyLog(log_date=dt.date(2026, 8, 24), reflection=""))
    seeded.commit()
    seeded.add(DailyLog(log_date=dt.date(2026, 8, 24), reflection="重复"))
    with pytest.raises(IntegrityError):
        seeded.commit()