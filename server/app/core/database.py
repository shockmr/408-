"""数据库引擎与会话。

SQLAlchemy 2.0 风格：DeclarativeBase + Mapped 类型注解。
SQLite 需要两处特殊处理：
  1. connect_args check_same_thread=False —— 跳出创建线程后仍可用
  2. PRAGMA foreign_keys=ON —— SQLite 默认不校验外键，必须每连接手动打开
"""

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings


def _make_engine(url: str | None = None) -> Engine:
    target = url or settings.DATABASE_URL
    is_sqlite = target.startswith("sqlite")

    kwargs: dict = {"echo": settings.SQL_ECHO, "future": True}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs.update(pool_pre_ping=True, pool_size=5, max_overflow=10)

    engine = create_engine(target, **kwargs)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _fk_pragma(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")  # 读写并发更好
            cur.close()

    return engine


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：每个请求一个会话，结束时必定关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()