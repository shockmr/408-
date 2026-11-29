"""数据库初始化/维护 CLI。

用法（在 server/ 目录下）：
    python -m app.cli init        # 建表 + 灌种子数据（幂等）
    python -m app.cli seed        # 只灌种子
    python -m app.cli demo        # 灌一条示例日志 + 一场月考，便于看接口效果
    python -m app.cli drop        # 删全部表（会二次确认）
    python -m app.cli check       # 自检：表数、外键、约束是否生效
    python -m app.cli create-user  # 手工建账号（关闭自助注册时用）
    python -m app.cli list-users   # 列出账号与其数据规模
    python -m app.cli reset-password  # 忘记密码时重置
"""

import argparse
import getpass
import sys

from sqlalchemy import inspect, text

from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.seed import seed_all
from app.models import Base


def cmd_init() -> None:
    Base.metadata.create_all(engine)
    print(f"[ok] 建表完成，共 {len(Base.metadata.tables)} 张")
    with SessionLocal() as db:
        created = seed_all(db)
    print(f"[ok] 种子数据：{created}")


def cmd_seed() -> None:
    with SessionLocal() as db:
        created = seed_all(db)
    print(f"[ok] 种子数据：{created}")


def cmd_demo() -> None:
    """灌示例数据，让 /stats 和 /daily 一上来就有东西可看。"""
    import datetime as dt

    from sqlalchemy import select

    from app.models import DailyLog
    from app.schemas import DailyLogCreate, DurationIn, ExamCreate, ErrorItemIn, ErrorModuleIn, ExamErrorGroupIn, ScoreIn

    from app.crud.daily import create_log
    from app.crud.exams import create_exam
    from app.core.errors import ConflictError

    demo_date = dt.date(2026, 8, 24)
    with SessionLocal() as db:
        exists = db.scalar(select(DailyLog).where(DailyLog.log_date == demo_date))
        if exists is None:
            payload = DailyLogCreate(
                log_date=demo_date,
                reflection="今日卡点：定积分换元法容易漏掉上下限变换。明日计划：补数据结构·树。",
                tasks=[
                    {"subject": "数二", "title": "高数·定积分 刷 20 题", "stage": "强化", "status": "done"},
                    {"subject": "408", "title": "数据结构·树 过一遍", "stage": "基础", "status": "undone", "reason": "时间不足，顺延"},
                    {"subject": "英二", "title": "阅读 2 篇精读", "stage": "基础", "status": "done"},
                    {"subject": "数二", "title": "复习：微分中值定理", "stage": "复习", "status": "pending"},
                ],
                durations=[
                    DurationIn(subject="数二", hours=2.5),
                    DurationIn(subject="英二", hours=1),
                    DurationIn(subject="408", hours=1),
                    DurationIn(subject="政治", hours=0),
                ],
            )
            create_log(db, payload)
            print(f"[ok] 示例日志 {demo_date} 已创建")
        else:
            print(f"[skip] 示例日志 {demo_date} 已存在")

        try:
            create_exam(
                db,
                ExamCreate(
                    name="月考①",
                    date=None,
                    note="示例数据",
                    subjects=[
                        ScoreIn(subject="数二", score=90),
                        ScoreIn(subject="英二", score=72),
                        ScoreIn(subject="408", score=85),
                        ScoreIn(subject="政治", score=65),
                    ],
                    errors=[
                        ExamErrorGroupIn(
                            subject="数二",
                            modules=[
                                ErrorModuleIn(
                                    module="高数·定积分",
                                    items=[ErrorItemIn(topic="换元积分", count=2, lost_points=8, reason="计算失误")],
                                ),
                                ErrorModuleIn(
                                    module="线代·特征值",
                                    items=[ErrorItemIn(topic="特征值求解", count=1, lost_points=5, reason="概念不清")],
                                ),
                            ],
                        ),
                        ExamErrorGroupIn(
                            subject="408",
                            modules=[
                                ErrorModuleIn(
                                    module="数据结构·树",
                                    items=[ErrorItemIn(topic="二叉树遍历", count=3, lost_points=12, reason="遍历顺序混淆")],
                                ),
                            ],
                        ),
                    ],
                ),
            )
            print("[ok] 示例月考 月考① 已创建")
        except ConflictError as exc:
            print(f"[skip] 示例月考已存在：{exc.message}")


def cmd_drop() -> None:
    if "--yes" not in sys.argv:
        print("这会删除全部表和数据，且不可恢复。确认请加 --yes")
        return
    Base.metadata.drop_all(engine)
    print("[ok] 全部表已删除")


def cmd_check() -> None:
    insp = inspect(engine)
    tables = [t for t in insp.get_table_names() if t != "sqlite_sequence"]
    print(f"数据库: {settings.DATABASE_URL}")
    print(f"表数量: {len(tables)}")
    for t in sorted(tables):
        fks = insp.get_foreign_keys(t)
        idx = insp.get_indexes(t)
        print(f"  {t:22s} 外键={len(fks)} 索引={len(idx)}")

    if settings.is_sqlite:
        with engine.connect() as conn:
            fk_on = conn.execute(text("PRAGMA foreign_keys")).scalar()
            journal = conn.execute(text("PRAGMA journal_mode")).scalar()
        print(f"PRAGMA foreign_keys = {fk_on} (应为 1)")
        print(f"PRAGMA journal_mode = {journal}")

    # 逐张表核对 ORM 声明的表都在库里
    declared = set(Base.metadata.tables)
    missing = declared - set(tables)
    extra = set(tables) - declared - {"alembic_version"}
    if missing:
        print(f"[warn] 库中缺失表: {sorted(missing)}")
    if extra:
        print(f"[info] 库中多出的表（如 alembic_version）: {sorted(extra)}")
    if not missing:
        print("[ok] ORM 声明的表与库中结构一致")


def cmd_create_user() -> None:
    """手工建账号。

    用途：把 ALLOW_REGISTER 设为 False 后（只给自己用），没有界面入口了，
    只能靠这条命令建号。密码走 getpass 交互输入，不出现在 shell history 里。
    """
    username = input("用户名（2-32 位字母/数字/下划线）: ").strip()
    if not username:
        print("[err] 用户名不能为空")
        return
    name = input("显示名（可留空）: ").strip()

    password = getpass.getpass("密码（至少 8 位，输入时不显示）: ")
    confirm = getpass.getpass("再输一次: ")
    if password != confirm:
        print("[err] 两次输入不一致")
        return

    from app.crud import users as crud_users
    from app.crud import sync as crud_sync

    with SessionLocal() as db:
        try:
            user = crud_users.create_user(
                db, username=username, password=password, display_name=name
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[err] {exc}")
            return
        # 建一份空文档，前端首次拉取不会 404
        crud_sync.read_document(db, user.id)
        print(f"[ok] 已创建账号 id={user.id} {user.username}")


def cmd_list_users() -> None:
    """列出所有账号，附带数据规模——排查"谁的文档在哪"时用得上。"""
    from sqlalchemy import func, select

    from app.crud.sync import doc_key_for
    from app.models import AttachmentBlob, Document, User

    with SessionLocal() as db:
        users = list(db.scalars(select(User).order_by(User.id)))
        if not users:
            print("（还没有账号）")
            return

        print(f"{'id':>4}  {'用户名':24s} {'版本':>5}  {'附件':>4}  {'最近登录':19s}  显示名")
        print("-" * 90)
        for u in users:
            doc = db.scalar(select(Document).where(Document.doc_key == doc_key_for(u.id)))
            blobs = db.scalar(
                select(func.count()).select_from(AttachmentBlob).where(
                    AttachmentBlob.owner_id == u.id
                )
            ) or 0
            version = doc.version if doc else "-"
            last = u.last_login_at.strftime("%Y-%m-%d %H:%M") if u.last_login_at else "从未"
            print(
                f"{u.id:>4}  {u.username:24s} {str(version):>5}  {blobs:>4}  {last:19s}  "
                f"{u.display_name}"
            )

        # 有没有待认领的遗留数据
        legacy = db.scalar(
            select(Document).where(Document.doc_key == "default", Document.user_id.is_(None))
        )
        if legacy:
            print(
                f"\n[info] 存在待认领的遗留数据：version={legacy.version}"
                f"（登录后在界面上认领即可）"
            )


def cmd_reset_password() -> None:
    """重置某账号密码。忘记密码时唯一出路（没有邮件服务）。

    同时吊销该账号全部会话——重置密码意味着"可能被别人用过"，
    不踢掉旧会话等于没重置。
    """
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.crud import users as crud_users
    from app.models import User

    username = input("要重置的用户名: ").strip().lower()
    password = getpass.getpass("新密码（至少 8 位）: ")
    confirm = getpass.getpass("再输一次: ")
    if password != confirm:
        print("[err] 两次输入不一致")
        return

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            print("[err] 没有这个账号")
            return
        try:
            crud_users._validate_password(password)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            print(f"[err] {exc}")
            return
        user.password_hash = hash_password(password)
        user.token_version += 1
        db.commit()
        killed = crud_users.revoke_all_sessions(db, user.id)
        print(f"[ok] 已重置 {username} 的密码，并踢掉 {killed} 个登录会话")


def main() -> None:
    parser = argparse.ArgumentParser(description="考研进度追踪 - 数据库管理")
    parser.add_argument(
        "command",
        choices=[
            "init", "seed", "demo", "drop", "check",
            "create-user", "list-users", "reset-password",
        ],
        help="要执行的命令",
    )
    args = parser.parse_args()

    handlers = {
        "init": cmd_init,
        "seed": cmd_seed,
        "demo": cmd_demo,
        "drop": cmd_drop,
        "check": cmd_check,
        "create-user": cmd_create_user,
        "list-users": cmd_list_users,
        "reset-password": cmd_reset_password,
    }
    handlers[args.command]()


if __name__ == "__main__":
    main()