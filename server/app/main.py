"""FastAPI 应用工厂。

启动顺序刻意如此：
  1. 建表（create_all 只补缺失的表，不动已有数据）
  2. 灌种子数据（幂等，重复启动不会重复插）
生产环境把 AUTO_MIGRATE/AUTO_SEED 关掉，改由 `alembic upgrade head` 接管，
否则应用启动会绕过迁移记录，导致 Alembic 的版本表与实际结构脱节。
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.errors import register_exception_handlers
from app.core.seed import seed_all
from app.models import Base

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
)
logger = logging.getLogger("kaoyan")


def init_database(*, create: bool = True, seed: bool = True) -> None:
    if create:
        Base.metadata.create_all(engine)
        logger.info("数据表已就绪（共 %d 张）", len(Base.metadata.tables))
    if seed:
        with SessionLocal() as db:
            created = seed_all(db)
            logger.info("种子数据：%s", created)


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN201
    # dev/test 下自动建表灌数据；prod 交给 Alembic
    auto = settings.ENV in ("dev", "test")
    init_database(create=auto, seed=auto)
    logger.info("%s v%s 启动完毕 (env=%s)", settings.APP_NAME, settings.APP_VERSION, settings.ENV)
    yield
    engine.dispose()
    logger.info("数据库连接池已释放")


def create_app() -> FastAPI:
    app = FastAPI(
        title="考研进度追踪 API",
        version=settings.APP_VERSION,
        description=(
            "study-progress-app 的后端数据库模块。\n\n"
            "错误统一返回 `{\"error\": {\"code\", \"message\", \"details\"}, \"request_id\"}`。"
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_PREFIX)
    return app


app = create_app()