"""pytest 公共夹具。

每个测试用独立的临时 SQLite 文件，而不是 :memory:：
  * :memory: 在 SQLAlchemy 连接池下每条连接是独立库，跨连接看不到表
  * 文件库还能顺带验证 WAL / PRAGMA 的处理
用 tmp_path 保证跑完即弃，测试之间零污染。
"""

import datetime as dt
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import get_db
from app.core.seed import seed_all
from app.crud import users as crud_users
from app.main import create_app
from app.models import Base, User


@pytest.fixture()
def engine(tmp_path):  # noqa: ANN001
    db_file = tmp_path / "test.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})

    # 与生产一致：每连接开外键校验，否则 CHECK / FK 约束测试全部无效
    @event.listens_for(eng, "connect")
    def _fk(dbapi_conn, _rec):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine) -> Generator[Session, None, None]:  # noqa: ANN001
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def seeded(db: Session) -> Session:
    """已灌种子数据的会话：科目/阶段/里程碑/关键日期齐备。"""
    seed_all(db)
    return db


@pytest.fixture()
def client(engine) -> Generator[TestClient, None, None]:  # noqa: ANN001
    """走 HTTP 的客户端。get_db 被替换到测试库上，不打生产库。"""
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _override() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded_client(engine) -> Generator[TestClient, None, None]:  # noqa: ANN001
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        seed_all(session)

    def _override() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c


DEMO_DATE = dt.date(2026, 8, 24)


@pytest.fixture()
def files_dir(tmp_path, monkeypatch):
    """把附件落盘目录指到临时路径。

    必须 monkeypatch settings.FILES_DIR 而不是 storage 里的常量：
    storage.base_dir() 每次调用都读 settings，没有缓存，
    所以这里改完立即对所有后续调用生效，也不会污染真实 data/files。
    """
    from app.core.config import settings

    target = tmp_path / "files"
    monkeypatch.setattr(settings, "FILES_DIR", str(target))
    return target


# ---------------------------------------------------------------------------
# 账号相关夹具
# ---------------------------------------------------------------------------

# 与 crud.users.SESSION_COOKIE 保持一致；这里直接写字面量是刻意的：
# 测试若跟着实现改名而自动改名，就永远测不出"Cookie 名变了导致老客户端失效"。
SID = "kaoyan_sid"

USER_A = {"username": "alice", "password": "password-a", "display_name": "甲"}
USER_B = {"username": "bob", "password": "password-b", "display_name": "乙"}


def _client_with_override(engine):  # noqa: ANN001
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _override() -> Generator[Session, None, None]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override
    return TestClient(app), factory


@pytest.fixture()
def fresh_client(engine):  # noqa: ANN001
    """空库客户端：没有种子业务数据，只有账号体系。
    用于隔离测试——种子数据会干扰"能不能看到别人的东西"的判断。
    """
    c, _ = _client_with_override(engine)
    with c as client:
        yield client


def register(client, *, username: str, password: str, name: str = "") -> dict:  # noqa: ANN001
    r = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": password, "display_name": name or None},
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture()
def client_a(engine):  # noqa: ANN001
    """已注册并登录的客户端 A（Cookie 已种进该 TestClient）。"""
    c, _ = _client_with_override(engine)
    with c as client:
        register(client, username=USER_A["username"], password=USER_A["password"],
                 name=USER_A["display_name"])
        yield client


@pytest.fixture()
def client_b(engine):  # noqa: ANN001
    """同一数据库上的第二个独立客户端 B —— 两者 Cookie 互不相通。

    共用 engine 才有意义：隔离测试要验证的是"同库里 A 的东西 B 看不到"，
    而不是"两个库各自独立"。
    """
    c, _ = _client_with_override(engine)
    with c as client:
        register(client, username=USER_B["username"], password=USER_B["password"],
                 name=USER_B["display_name"])
        yield client


@pytest.fixture()
def user_a(db: Session) -> User:
    """CRUD 层用的账号对象。不建会话（不走 HTTP），直接给 user_id。"""
    return crud_users.create_user(
        db, username=USER_A["username"], password=USER_A["password"],
        display_name=USER_A["display_name"],
    )


@pytest.fixture()
def user_b(db: Session) -> User:
    return crud_users.create_user(
        db, username=USER_B["username"], password=USER_B["password"],
        display_name=USER_B["display_name"],
    )