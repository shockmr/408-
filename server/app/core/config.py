"""应用配置：全部从环境变量读取，代码里不出现任何密钥明文。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    APP_NAME: str = "kaoyan-progress-api"
    APP_VERSION: str = "1.3.0"
    ENV: Literal["dev", "test", "prod"] = "dev"

    # SQLite 默认落在 server/data/ 下；换成 PostgreSQL 只需改这一行
    # postgresql+psycopg://user:pass@host:5432/dbname
    DATABASE_URL: str = f"sqlite:///{BASE_DIR / 'data' / 'app.db'}"

    # SQLite 在多线程下需要放开 check_same_thread
    SQL_ECHO: bool = False

    # CORS：前端部署在 /kaoyan/ 子路径，同源时其实用不到，留着方便本地联调
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:4173"

    # 附件二进制落盘目录。与数据库分开：数据库备份不用带上几十 MB 的图
    FILES_DIR: str = str(BASE_DIR / "data" / "files")

    # 附件对外访问前缀；反向代理挂子路径时由前端把基址拼上
    API_PREFIX: str = "/api/v1"

    # 会话 Cookie 是否只在 HTTPS 下发。
    # 当前部署是 http://124.221.222.190/kaoyan/，**必须为 False**：
    # 开了 secure 浏览器会直接丢 Cookie，表现为"登录成功但所有接口 401"，
    # 而且没有任何报错，是最难排查的一类。等上了 HTTPS 再改 True。
    COOKIE_SECURE: bool = False

    # 是否开放自助注册。自用场景建议 True；只想给自己用时设 False，
    # 然后用 cli.py create-user 手工建账号。
    ALLOW_REGISTER: bool = True

    # ---------------- Dify 打通（后台管理器） ----------------
    # Dify 的对外地址。本机自建时就是 http://localhost（nginx 80 端口）。
    # 注意：Cookie 不区分端口，所以这里用 localhost 还是 localhost:80 都行，
    # 但**主机名**必须和前端访问 Dify 时一致（localhost ≠ 127.0.0.1）。
    DIFY_BASE_URL: str = "http://localhost"

    # 调 Dify Console API 的超时（秒）。Dify 冷启动时首次登录会比较慢。
    DIFY_TIMEOUT: int = 20

    # 可逆加密用的主密钥（core/secretbox.py）。**必须改掉默认值**，
    # 换了它已存的 Dify 密码就解不开了（需要重新绑定）。
    SECRET_KEY: str = "dev-insecure-secret-change-me"

    @field_validator("DATABASE_URL")
    @classmethod
    def _ensure_sqlite_dir(cls, v: str) -> str:
        # SQLite 的目录不存在时会报 "unable to open database file",启动即失败
        if v.startswith("sqlite"):
            raw = v.split("///", 1)[-1]
            Path(raw).parent.mkdir(parents=True, exist_ok=True)
        return v

    @field_validator("FILES_DIR")
    @classmethod
    def _ensure_files_dir(cls, v: str) -> str:
        Path(v).mkdir(parents=True, exist_ok=True)
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()