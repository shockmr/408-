"""Alembic 环境配置。

关键两点：
  1. 从 app.core.config 读 DATABASE_URL，不在 alembic.ini 里写死连接串
  2. 目标是 app.models.Base.metadata，且必须先 import app.models（填充 metadata）
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import settings

# 导入全部模型以注册到 Base.metadata；漏导入会导致 autogenerate 生成 DROP TABLE
import app.models  # noqa: F401
from app.models import Base

config = context.config

# 用运行时的配置覆盖 INI 里的空值（密码等敏感信息只在环境变量里）
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _include_object(object_, name, type_, reflected, compare_to):  # noqa: ANN001
    """SQLite 内部表不参与迁移比对。"""
    if type_ == "table" and name in ("sqlite_sequence",):
        return False
    return True


def _render_item(type_, obj, autogen_context):  # noqa: ANN001
    """让 autogenerate 把 Numeric/Date 等类型写成可读形式。"""
    return False


def run_migrations_offline() -> None:
    context.configure(
        url=settings.DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=_include_object,
        render_as_batch=settings.is_sqlite,  # SQLite 改列必须 batch 模式
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        # 注意：这里不要执行 PRAGMA foreign_keys=OFF。
        # SQLAlchemy 2.0 里 exec_driver_sql 会隐式开启事务，而 Alembic 在
        # SQLite 下又假定 DDL 非事务，两者叠加会让 alembic_version 的写入
        # 落在一个始终不回滚也不提交的事务里 —— 表现为"表建好了但
        # 版本表为空"，downgrade 找不到起点直接空跑。
        # autogenerate 出的 drop_table 顺序已按依赖倒序排列，不需要关外键。

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=_include_object,
            # SQLite 不支持 ALTER COLUMN，batch 模式靠建临时表+拷贝实现
            render_as_batch=settings.is_sqlite,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()