"""初始化数据：把前端 src/data.js 里的静态配置搬进数据库。

只种"配置类"数据（科目 / 三阶段 / 里程碑 / 关键日期），
不种示例日志和示例月考——那些是用户自己的记录，造进去反而要手工清理。

幂等：按业务键先查后插，重复执行不会产生重复行，也不会覆盖用户已改过的值。
"""

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import KeyDate, Milestone, Stage, Subject

logger = logging.getLogger(__name__)

# 与 src/data.js 的 SUBJECTS 一一对应。full_score 取自 EXAMS[0].subjects（考研公共课标准分值）
SUBJECT_SEED: list[dict] = [
    {"name": "数二", "full_score": 150, "color": "#3b82f6", "sort_order": 1},
    {"name": "英二", "full_score": 100, "color": "#10b981", "sort_order": 2},
    {"name": "408", "full_score": 150, "color": "#8b5cf6", "sort_order": 3},
    {"name": "政治", "full_score": 100, "color": "#f59e0b", "sort_order": 4},
]

# 阶段起止日期在前端是 '____'（待填），入库转成 NULL
STAGE_SEED: list[dict] = [
    {"name": "基础阶段", "start_date": None, "end_date": None, "sort_order": 1},
    {"name": "强化阶段", "start_date": None, "end_date": None, "sort_order": 2},
    {"name": "冲刺阶段", "start_date": None, "end_date": None, "sort_order": 3},
]

# (阶段, 科目, [里程碑标题])，顺序即 sort_order
MILESTONE_SEED: list[tuple[str, str, list[str]]] = [
    ("基础阶段", "数二", ["高数基础", "线代基础"]),
    ("基础阶段", "英二", ["词汇一轮", "长难句", "阅读入门"]),
    ("基础阶段", "408", ["数据结构", "组成原理", "操作系统", "计算机网络"]),
    ("基础阶段", "政治", ["基础阶段暂缓"]),
    ("强化阶段", "数二", ["强化刷题", "真题一轮"]),
    ("强化阶段", "英二", ["阅读精刷", "写作模板", "翻译"]),
    ("强化阶段", "408", ["四子科强化", "真题/模拟"]),
    ("强化阶段", "政治", ["1000题", "背诵手册一轮"]),
    ("冲刺阶段", "数二", ["真题二轮", "错题复盘", "模拟卷"]),
    ("冲刺阶段", "英二", ["套卷模考", "作文押题"]),
    ("冲刺阶段", "408", ["全真模拟", "高频考点"]),
    ("冲刺阶段", "政治", ["肖四肖八", "时政", "大题背诵"]),
]

# data.js 里已经标记为完成的基础阶段里程碑
MILESTONE_DONE_SEED: set[tuple[str, str]] = {
    ("基础阶段", "高数基础"),
    ("基础阶段", "词汇一轮"),
    ("基础阶段", "长难句"),
}

KEY_DATE_SEED: list[str] = ["报名", "现场确认", "初试", "月考①", "月考②", "月考③"]


def seed_all(db: Session) -> dict[str, int]:
    """返回本次实际新增的行数，便于脚本打印结果。"""
    created = {"subjects": 0, "stages": 0, "milestones": 0, "key_dates": 0}

    for row in SUBJECT_SEED:
        if db.get(Subject, row["name"]) is None:
            db.add(Subject(**row))
            created["subjects"] += 1

    for row in STAGE_SEED:
        exists = db.scalar(select(Stage).where(Stage.name == row["name"]))
        if exists is None:
            db.add(Stage(**row))
            created["stages"] += 1

    # 先 flush 让 stages/subjects 落到库里，后面查外键才有对象
    db.flush()

    stage_by_name = {s.name: s for s in db.scalars(select(Stage)).all()}

    for stage_name, subject_name, titles in MILESTONE_SEED:
        stage = stage_by_name.get(stage_name)
        if stage is None:  # 用户删过阶段，跳过而不是报错
            logger.warning("跳过里程碑：阶段 %s 不存在", stage_name)
            continue
        for idx, title in enumerate(titles, start=1):
            exists = db.scalar(
                select(Milestone).where(
                    Milestone.stage_id == stage.id,
                    Milestone.subject == subject_name,
                    Milestone.title == title,
                )
            )
            if exists is None:
                db.add(
                    Milestone(
                        stage_id=stage.id,
                        subject=subject_name,
                        title=title,
                        done=(stage_name, title) in MILESTONE_DONE_SEED,
                        sort_order=idx,
                    )
                )
                created["milestones"] += 1

    for idx, label in enumerate(KEY_DATE_SEED, start=1):
        exists = db.scalar(select(KeyDate).where(KeyDate.label == label))
        if exists is None:
            db.add(KeyDate(label=label, date=None, sort_order=idx))
            created["key_dates"] += 1

    db.commit()
    return created


def subject_full_score(db: Session, subject_name: str) -> int:
    """取科目满分；科目不存在时退回 150，避免月考录入直接 500。"""
    subject = db.get(Subject, subject_name)
    return subject.full_score if subject else 150


DEFAULT_EXAM_DATE = None  # 明确写出：月考日期允许为空，前端用 ____ 占位
TODAY = dt.date.today