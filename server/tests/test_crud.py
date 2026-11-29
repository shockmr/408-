"""CRUD 层测试：业务规则、派生值、边界条件。"""

import datetime as dt

import pytest

from app.core.errors import BusinessRuleError, ConflictError, NotFoundError
from app.crud import daily, exams, subjects, syllabus, timeline
from app.schemas import (
    DailyLogCreate,
    DailyLogUpdate,
    DailyTaskCreate,
    DailyTaskUpdate,
    DurationIn,
    ExamCreate,
    ErrorItemIn,
    ErrorModuleIn,
    ExamErrorGroupIn,
    MilestoneCreate,
    MilestoneUpdate,
    ScoreIn,
    StageCreate,
    StageUpdate,
    SubjectCreate,
    SyllabusNodeCreate,
    SyllabusNodeUpdate,
    WrongQuestionCreate,
    WrongQuestionUpdate,
)

# ---------------------------------------------------------------------------
# 科目
# ---------------------------------------------------------------------------


def test_create_subject_and_duplicate(seeded):  # noqa: ANN001
    """科目集合固定为考研四科，重复创建应冲突。

    注意：SubjectName 是 Literal，非法科目名在 schema 层就被拦下，
    所以这里只能用合法科目名来验证 CRUD 的查重逻辑。
    """
    with pytest.raises(ConflictError):
        subjects.create_subject(seeded, SubjectCreate(name="数二", full_score=150))


def test_create_subject_on_empty_db(db):  # noqa: ANN001
    """空库场景：POST 可用来做幂等初始化。"""
    obj = subjects.create_subject(db, SubjectCreate(name="数二", full_score=150))
    assert obj.name == "数二"
    with pytest.raises(ConflictError):
        subjects.create_subject(db, SubjectCreate(name="数二", full_score=150))


def test_create_subject_rejects_unknown_name():  # noqa: ANN001
    with pytest.raises(ValueError):
        SubjectCreate(name="化学", full_score=150)


def test_get_subject_not_found(seeded):  # noqa: ANN001
    with pytest.raises(NotFoundError):
        subjects.get_subject(seeded, "化学")


def test_delete_subject_blocked_by_reference(seeded):  # noqa: ANN001
    """科目被日志引用时，外键 RESTRICT 应阻止删除。"""
    from sqlalchemy.exc import IntegrityError

    log = DailyLogCreate(
        log_date=dt.date(2026, 8, 24),
        tasks=[{"subject": "数二", "title": "做题", "stage": "基础", "status": "done"}],
    )
    daily.create_log(seeded, log)
    with pytest.raises(IntegrityError):
        subjects.delete_subject(seeded, "数二")


# ---------------------------------------------------------------------------
# 时间轴
# ---------------------------------------------------------------------------


def test_stage_date_range_inverted_rejected(seeded):  # noqa: ANN001
    with pytest.raises(ValueError):
        StageCreate(name="X", start_date=dt.date(2026, 9, 1), end_date=dt.date(2026, 8, 1))


def test_update_stage_partial_range_check(seeded):  # noqa: ANN001
    """只改开始日期也要跟库里已有的结束日期比对。"""
    stage = timeline.create_stage(
        seeded,
        StageCreate(name="阶段A", start_date=dt.date(2026, 8, 1), end_date=dt.date(2026, 8, 31)),
    )
    with pytest.raises(BusinessRuleError):
        timeline.update_stage(seeded, stage.id, StageUpdate(start_date=dt.date(2026, 9, 10)))


def test_milestone_duplicate_blocked(seeded):  # noqa: ANN001
    stage = timeline.list_stages(seeded)[0]
    timeline.create_milestone(seeded, stage.id, MilestoneCreate(subject="数二", title="新里程碑"))
    with pytest.raises(ConflictError):
        timeline.create_milestone(seeded, stage.id, MilestoneCreate(subject="数二", title="新里程碑"))


def test_milestone_toggle_done(seeded):  # noqa: ANN001
    stage = timeline.list_stages(seeded)[0]
    m = timeline.create_milestone(seeded, stage.id, MilestoneCreate(subject="数二", title="待办"))
    assert m.done is False
    updated = timeline.update_milestone(seeded, m.id, MilestoneUpdate(done=True))
    assert updated.done is True


def test_stage_milestone_counts(seeded):  # noqa: ANN001
    stages = timeline.list_stages(seeded)
    assert len(stages) == 3
    for stage in stages:
        assert stage.milestones  # 种子数据每阶段都有里程碑


# ---------------------------------------------------------------------------
# 每日日志
# ---------------------------------------------------------------------------


def test_create_log_generates_task_codes(seeded):  # noqa: ANN001
    log, day = daily.create_log(
        seeded,
        DailyLogCreate(
            log_date=dt.date(2026, 8, 24),
            tasks=[
                {"subject": "数二", "title": "任务一", "stage": "基础", "status": "done"},
                {"subject": "英二", "title": "任务二", "stage": "基础", "status": "pending"},
            ],
        ),
    )
    codes = [t.code for t in log.tasks]
    assert codes == ["T-0824-01", "T-0824-02"]
    assert day == 1


def test_task_code_continues_after_delete(seeded):  # noqa: ANN001
    """删掉中间任务后，新编号要接最大值而不是接条数，避免撞号。"""
    log, _ = daily.create_log(
        seeded,
        DailyLogCreate(
            log_date=dt.date(2026, 8, 24),
            tasks=[
                {"subject": "数二", "title": "A", "stage": "基础", "status": "done"},
                {"subject": "数二", "title": "B", "stage": "基础", "status": "done"},
            ],
        ),
    )
    first = log.tasks[0]
    daily.delete_task(seeded, first.id)

    new_task = daily.create_task(
        seeded, log.id, DailyTaskCreate(subject="408", title="C", stage="强化", status="pending")
    )
    assert new_task.code == "T-0824-03"


def test_day_index_increments_across_dates(seeded):  # noqa: ANN001
    _, d1 = daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 24)))
    _, d2 = daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 25)))
    # 补一条更早的，原有两条的 day 应顺延（派生值，不落库所以自动正确）
    _, d0 = daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 20)))

    assert (d1, d2, d0) == (1, 2, 1)
    _, d1_after = daily.get_log_detail(seeded, _first_log_id(seeded, dt.date(2026, 8, 24)))
    assert d1_after == 2  # 插了 8-20 之后，8-24 变成第 2 天


def _first_log_id(db, log_date):  # noqa: ANN001
    from sqlalchemy import select

    from app.models import DailyLog

    return db.scalar(select(DailyLog.id).where(DailyLog.log_date == log_date))


def test_duplicate_log_date_rejected(seeded):  # noqa: ANN001
    daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 24)))
    with pytest.raises(ConflictError):
        daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 24)))


def test_undone_requires_reason(seeded):  # noqa: ANN001
    with pytest.raises(ValueError):
        DailyTaskCreate(subject="数二", title="未完成", status="undone")


def test_update_task_to_undone_without_reason_rejected(seeded):  # noqa: ANN001
    log, _ = daily.create_log(
        seeded,
        DailyLogCreate(
            log_date=dt.date(2026, 8, 24),
            tasks=[{"subject": "数二", "title": "任务", "stage": "基础", "status": "pending"}],
        ),
    )
    task_id = log.tasks[0].id
    with pytest.raises(BusinessRuleError):
        daily.update_task(seeded, task_id, DailyTaskUpdate(status="undone"))


def test_update_task_leaving_undone_clears_reason(seeded):  # noqa: ANN001
    log, _ = daily.create_log(
        seeded,
        DailyLogCreate(
            log_date=dt.date(2026, 8, 24),
            tasks=[
                {"subject": "数二", "title": "任务", "stage": "基础", "status": "undone", "reason": "时间不足"}
            ],
        ),
    )
    task = log.tasks[0]
    updated = daily.update_task(seeded, task.id, DailyTaskUpdate(status="done"))
    assert updated.status == "done"
    assert updated.reason is None  # 原因应被清掉，不留脏数据


def test_set_duration_upsert(seeded):  # noqa: ANN001
    log, _ = daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 24)))
    first = daily.set_duration(seeded, log.id, "数二", 2.5)
    assert float(first.hours) == 2.5

    second = daily.set_duration(seeded, log.id, "数二", 3.5)  # 同键应更新而非新增
    assert second.id == first.id
    assert float(second.hours) == 3.5

    from sqlalchemy import select

    from app.models import StudyDuration

    rows = seeded.scalars(select(StudyDuration).where(StudyDuration.log_id == log.id)).all()
    assert len(rows) == 1


def test_set_duration_out_of_range(seeded):  # noqa: ANN001
    log, _ = daily.create_log(seeded, DailyLogCreate(log_date=dt.date(2026, 8, 24)))
    with pytest.raises(BusinessRuleError):
        daily.set_duration(seeded, log.id, "数二", 25)


def test_replace_durations(seeded):  # noqa: ANN001
    log, _ = daily.create_log(
        seeded,
        DailyLogCreate(
            log_date=dt.date(2026, 8, 24),
            durations=[DurationIn(subject="数二", hours=2), DurationIn(subject="英二", hours=1)],
        ),
    )
    updated, _ = daily.update_log(
        seeded,
        log.id,
        DailyLogUpdate(durations=[DurationIn(subject="数二", hours=4)]),
    )
    assert len(updated.durations) == 1
    assert float(updated.durations[0].hours) == 4


def test_summary_aggregates(seeded):  # noqa: ANN001
    daily.create_log(
        seeded,
        DailyLogCreate(
            log_date=dt.date(2026, 8, 24),
            tasks=[
                {"subject": "数二", "title": "A", "stage": "基础", "status": "done"},
                {"subject": "数二", "title": "B", "stage": "基础", "status": "pending"},
            ],
            durations=[DurationIn(subject="数二", hours=2), DurationIn(subject="英二", hours=3)],
        ),
    )
    s = daily.summary(seeded)
    assert s["total_days"] == 1
    assert s["total_hours"] == 5.0
    assert s["tasks_total"] == 2
    assert s["tasks_done"] == 1
    assert s["tasks_done_rate"] == 50.0
    assert s["hours_by_subject"] == {"数二": 2.0, "英二": 3.0}


# ---------------------------------------------------------------------------
# 章节树
# ---------------------------------------------------------------------------


def test_build_tree_nesting(seeded):  # noqa: ANN001
    root = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="第一章"))
    child = syllabus.create_node(
        seeded, SyllabusNodeCreate(subject="数二", title="1.1 极限", parent_id=root.id)
    )
    syllabus.create_node(
        seeded, SyllabusNodeCreate(subject="数二", title="1.1.1 定义", parent_id=child.id)
    )

    rows = syllabus.list_nodes(seeded, "数二")
    tree = syllabus.build_tree(rows)
    assert len(tree) == 1
    assert tree[0]["title"] == "第一章"
    assert tree[0]["children"][0]["title"] == "1.1 极限"
    assert tree[0]["children"][0]["children"][0]["depth"] == 2


def test_depth_auto_computed(seeded):  # noqa: ANN001
    root = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="根"))
    child = syllabus.create_node(
        seeded, SyllabusNodeCreate(subject="数二", title="子", parent_id=root.id)
    )
    assert root.depth == 0
    assert child.depth == 1  # 客户端没传 depth，服务端算的


def test_move_node_rejects_cycle(seeded):  # noqa: ANN001
    root = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="根"))
    child = syllabus.create_node(
        seeded, SyllabusNodeCreate(subject="数二", title="子", parent_id=root.id)
    )
    with pytest.raises(BusinessRuleError) as exc:
        syllabus.update_node(seeded, root.id, SyllabusNodeUpdate(parent_id=child.id))
    assert "子孙" in str(exc.value)


def test_move_node_updates_subtree_depth(seeded):  # noqa: ANN001
    a = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="A"))
    b = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="B", parent_id=a.id))
    c = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="C", parent_id=b.id))

    new_root = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="新根"))
    syllabus.update_node(seeded, a.id, SyllabusNodeUpdate(parent_id=new_root.id))

    seeded.refresh(b)
    seeded.refresh(c)
    assert seeded.get(type(a), a.id).depth == 1
    assert b.depth == 2  # 子树 depth 应整体 +1
    assert c.depth == 3


def test_delete_node_cascades_subtree(seeded):  # noqa: ANN001
    root = syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="根"))
    child = syllabus.create_node(
        seeded, SyllabusNodeCreate(subject="数二", title="子", parent_id=root.id)
    )
    syllabus.create_node(
        seeded, SyllabusNodeCreate(subject="数二", title="孙", parent_id=child.id)
    )
    deleted = syllabus.delete_node(seeded, root.id)
    assert deleted == 3
    assert syllabus.list_nodes(seeded, "数二") == []


def test_sibling_duplicate_on_root_checked_in_app(seeded):  # noqa: ANN001
    """根节点 parent_id 为 NULL，UNIQUE 约束失效，必须靠应用层查重。"""
    syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="第一章"))
    with pytest.raises(ConflictError):
        syllabus.create_node(seeded, SyllabusNodeCreate(subject="数二", title="第一章"))


# ---------------------------------------------------------------------------
# 错题
# ---------------------------------------------------------------------------


def test_wrong_question_code_sequence(seeded):  # noqa: ANN001
    a = exams.create_wrong_question(
        seeded, WrongQuestionCreate(subject="数二", module="高数", topic="极限")
    )
    b = exams.create_wrong_question(
        seeded, WrongQuestionCreate(subject="数二", module="高数", topic="导数")
    )
    assert a.code == "C-数二-001"
    assert b.code == "C-数二-002"


def test_wrong_question_filter_by_keyword(seeded):  # noqa: ANN001
    exams.create_wrong_question(
        seeded, WrongQuestionCreate(subject="数二", module="高数", topic="换元积分", reason="计算失误")
    )
    rows, total = exams.list_wrong_questions(seeded, keyword="换元")
    assert total == 1
    rows2, total2 = exams.list_wrong_questions(seeded, keyword="计算失误")
    assert total2 == 1


def test_wrong_question_stats(seeded):  # noqa: ANN001
    exams.create_wrong_question(seeded, WrongQuestionCreate(subject="数二", module="高数", topic="A"))
    exams.create_wrong_question(
        seeded, WrongQuestionCreate(subject="数二", module="高数", topic="B", status="已掌握")
    )
    s = exams.wrong_question_stats(seeded)
    assert s["total"] == 2
    assert s["pending"] == 1
    assert s["by_subject"]["数二"]["待复习"] == 1


def test_unknown_subject_rejected_by_schema(seeded):  # noqa: ANN001
    """科目名是 Literal，非法值在 schema 层就被拦下（早于数据库外键）。"""
    with pytest.raises(ValueError):
        WrongQuestionCreate(subject="化学", module="x", topic="y")


# ---------------------------------------------------------------------------
# 月考
# ---------------------------------------------------------------------------


def _exam_payload(name="月考①", date=None, **kw):  # noqa: ANN001
    return ExamCreate(
        name=name,
        date=date,
        subjects=[
            ScoreIn(subject="数二", score=90),
            ScoreIn(subject="英二", score=72),
            ScoreIn(subject="408", score=85),
            ScoreIn(subject="政治", score=65),
        ],
        **kw,
    )


def test_exam_full_score_defaults_from_subject(seeded):  # noqa: ANN001
    exam = exams.create_exam(seeded, _exam_payload())
    detail = exams.exam_detail(seeded, exam.id)
    by_subject = {s["subject"]: s for s in detail["subjects"]}
    assert by_subject["数二"]["full_score"] == 150  # 取自 subjects 表
    assert by_subject["英二"]["full_score"] == 100
    assert detail["total_full"] == 500
    assert detail["total_score"] == 312
    assert detail["total_rate"] == 62.4


def test_exam_score_over_full_rejected_in_schema(seeded):  # noqa: ANN001
    with pytest.raises(ValueError):
        ScoreIn(subject="数二", score=200, full_score=150)


def test_exam_trend_first_exam_is_dash(seeded):  # noqa: ANN001
    exam = exams.create_exam(seeded, _exam_payload())
    detail = exams.exam_detail(seeded, exam.id)
    assert all(s["trend"] == "—" for s in detail["subjects"])  # 没有上一场


def test_exam_trend_up_and_down(seeded):  # noqa: ANN001
    """回归测试：第一场日期为空（占位符）、第二场有日期时，趋势仍应正确。

    早期实现按 date 排序，有日期的会排到 NULL 前面，
    导致第二场被当成"第一场"，趋势全显示 '—'。
    """
    exams.create_exam(seeded, _exam_payload(), )
    second = exams.create_exam(
        seeded,
        ExamCreate(
            name="月考②",
            date=dt.date(2026, 9, 25),
            subjects=[
                ScoreIn(subject="数二", score=95),  # +5
                ScoreIn(subject="英二", score=69),  # -3
                ScoreIn(subject="408", score=85),  # 持平
                ScoreIn(subject="政治", score=70),  # +5
            ],
        ),
    )
    detail = exams.exam_detail(seeded, second.id)
    trends = {s["subject"]: s["trend"] for s in detail["subjects"]}
    assert trends["数二"] == "↑ 5 分"
    assert trends["英二"] == "↓ 3 分"
    assert trends["408"] == "—"


def test_exam_errors_nested_structure(seeded):  # noqa: ANN001
    exam = exams.create_exam(
        seeded,
        _exam_payload(
            errors=[
                ExamErrorGroupIn(
                    subject="数二",
                    modules=[
                        ErrorModuleIn(
                            module="高数·定积分",
                            items=[ErrorItemIn(topic="换元积分", count=2, lost_points=8, reason="计算失误")],
                        )
                    ],
                )
            ]
        ),
    )
    detail = exams.exam_detail(seeded, exam.id)
    assert detail["errors"][0]["subject"] == "数二"
    item = detail["errors"][0]["modules"][0]["items"][0]
    assert item["topic"] == "换元积分"
    assert item["count"] == 2
    assert item["lost_points"] == 8


def test_exam_replace_scores_wipes_old(seeded):  # noqa: ANN001
    exam = exams.create_exam(seeded, _exam_payload())
    from app.crud.exams import update_exam
    from app.schemas import ExamUpdate

    update_exam(
        seeded,
        exam.id,
        ExamUpdate(subjects=[ScoreIn(subject="数二", score=100), ScoreIn(subject="英二", score=80)]),
    )
    detail = exams.exam_detail(seeded, exam.id)
    assert len(detail["subjects"]) == 2  # 旧的 408/政治 记录被清掉
    assert detail["total_score"] == 180


def test_exam_duplicate_name_date_rejected(seeded):  # noqa: ANN001
    exams.create_exam(seeded, _exam_payload(date=dt.date(2026, 9, 1)))
    with pytest.raises(ConflictError):
        exams.create_exam(seeded, _exam_payload(date=dt.date(2026, 9, 1)))