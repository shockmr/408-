"""请求/响应模型。

分层原则：
  *Create  —— 只包含客户端可以传的字段，必填项明确
  *Update  —— 全部可选，用 model_dump(exclude_unset=True) 实现局部更新
  *Out     —— 包含服务端生成的 id/时间戳，以及派生字段（得分率等）

跨字段校验放在 schema，不放 CRUD：
schema 层能一次返回全部字段错误，而 CRUD 层报错只能报第一个。
"""

import datetime as dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# 公共类型
# ---------------------------------------------------------------------------

# 三个阶段与四种任务状态，与数据库 CHECK 约束保持同一份口径
StageName = Literal["基础", "强化", "冲刺", "复习"]
TaskStatus = Literal["done", "undone", "pending"]
WrongStatus = Literal["待复习", "已掌握"]
SubjectName = Literal["数二", "英二", "408", "政治"]

NonEmptyStr = Annotated[str, Field(min_length=1)]
ShortText = Annotated[str, Field(max_length=200)]
TitleStr = Annotated[str, Field(min_length=1, max_length=300)]


def _strip(v: str) -> str:
    return v.strip()


class ORMBase(BaseModel):
    """所有出参的基类，要求能直接从 ORM 对象序列化。"""

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# 科目
# ---------------------------------------------------------------------------


class SubjectCreate(BaseModel):
    """科目集合是业务常量（考研四科），此处 POST 用于幂等初始化；
    日常调整走 PATCH（改满分/颜色/排序），不支持新增第五科。"""

    name: SubjectName
    full_score: int = Field(gt=0, le=1000)
    color: str = Field(default="#64748b", pattern=r"^#[0-9a-fA-F]{6}$")
    sort_order: int = Field(default=0, ge=0)

    @field_validator("name", "color", mode="before")
    @classmethod
    def _clean(cls, v: str) -> str:
        return _strip(v) if isinstance(v, str) else v


class SubjectUpdate(BaseModel):
    full_score: int | None = Field(default=None, gt=0, le=1000)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    sort_order: int | None = Field(default=None, ge=0)


class SubjectOut(ORMBase):
    name: str
    full_score: int
    color: str
    sort_order: int


# ---------------------------------------------------------------------------
# 时间轴
# ---------------------------------------------------------------------------


class StageCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=32)]
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    sort_order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check_range(self) -> "StageCreate":
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("阶段开始日期不能晚于结束日期")
        return self


class StageUpdate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    sort_order: int | None = Field(default=None, ge=0)


class MilestoneCreate(BaseModel):
    subject: SubjectName
    title: TitleStr
    done: bool = False
    sort_order: int = Field(default=0, ge=0)

    @field_validator("title", mode="before")
    @classmethod
    def _clean(cls, v: str) -> str:
        return _strip(v) if isinstance(v, str) else v


class MilestoneUpdate(BaseModel):
    """改标题 / 勾选完成 / 调顺序。科目不可改（会破坏唯一约束语义）。"""

    title: TitleStr | None = None
    done: bool | None = None
    sort_order: int | None = Field(default=None, ge=0)


class MilestoneOut(ORMBase):
    id: int
    stage_id: int
    subject: str
    title: str
    done: bool
    sort_order: int


class StageOut(ORMBase):
    id: int
    name: str
    start_date: dt.date | None
    end_date: dt.date | None
    sort_order: int
    milestones: list[MilestoneOut] = Field(default_factory=list)
    # 派生：完成率，避免前端各算一遍
    done_count: int = 0
    total_count: int = 0


class KeyDateCreate(BaseModel):
    label: Annotated[str, Field(min_length=1, max_length=64)]
    date: dt.date | None = None
    sort_order: int = Field(default=0, ge=0)


class KeyDateUpdate(BaseModel):
    label: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    date: dt.date | None = None
    sort_order: int | None = Field(default=None, ge=0)


class KeyDateOut(ORMBase):
    id: int
    label: str
    date: dt.date | None
    sort_order: int


# ---------------------------------------------------------------------------
# 每日日志
# ---------------------------------------------------------------------------


class DailyTaskCreate(BaseModel):
    subject: SubjectName
    title: TitleStr
    stage: StageName = "基础"
    status: TaskStatus = "pending"
    reason: ShortText | None = None
    # 不传时服务端按日期生成 T-MMDD-NN
    code: Annotated[str, Field(max_length=32)] | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        return _strip(v) if isinstance(v, str) else v

    @model_validator(mode="after")
    def _reason_required_when_undone(self) -> "DailyTaskCreate":
        # undone 必须填原因，否则复盘时看不到"为什么没做"
        if self.status == "undone" and not (self.reason or "").strip():
            raise ValueError("状态为 undone 时必须填写未完成原因")
        return self


class DailyTaskUpdate(BaseModel):
    subject: SubjectName | None = None
    title: TitleStr | None = None
    stage: StageName | None = None
    status: TaskStatus | None = None
    reason: ShortText | None = None


class DailyTaskOut(ORMBase):
    id: int
    log_id: int
    code: str
    subject: str
    title: str
    stage: str
    status: str
    reason: str | None


class DurationIn(BaseModel):
    subject: SubjectName
    hours: float = Field(ge=0, le=24, description="0~24 小时，可带两位小数")


class DurationOut(ORMBase):
    subject: str
    hours: float

    @field_validator("hours", mode="before")
    @classmethod
    def _decimal_to_float(cls, v):  # noqa: ANN001
        # SQLite 的 Numeric 取回来是 Decimal，JSON 里必须转成 float
        return float(v) if v is not None else 0.0


class DailyLogCreate(BaseModel):
    log_date: dt.date
    reflection: str = ""
    tasks: list[DailyTaskCreate] = Field(default_factory=list)
    durations: list[DurationIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _no_duplicate_duration(self) -> "DailyLogCreate":
        seen = [d.subject for d in self.durations]
        if len(seen) != len(set(seen)):
            raise ValueError("同一科目一天只能有一条时长记录")
        return self


class DailyLogUpdate(BaseModel):
    reflection: str | None = None
    # 整日替换：传了就以新数组为准（前端编辑时是整体提交）
    durations: list[DurationIn] | None = None


class DailyLogOut(ORMBase):
    id: int
    log_date: dt.date
    reflection: str
    day: int = 0  # 派生的"第几天"，按日期升序
    tasks: list[DailyTaskOut] = Field(default_factory=list)
    durations: list[DurationOut] = Field(default_factory=list)
    total_hours: float = 0.0


# ---------------------------------------------------------------------------
# 章节目录
# ---------------------------------------------------------------------------


class SyllabusNodeCreate(BaseModel):
    subject: SubjectName
    title: TitleStr
    parent_id: int | None = None
    sort_order: int = Field(default=0, ge=0)
    content: str | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _clean(cls, v: str) -> str:
        return _strip(v) if isinstance(v, str) else v


class SyllabusNodeUpdate(BaseModel):
    title: TitleStr | None = None
    sort_order: int | None = Field(default=None, ge=0)
    content: str | None = None
    parent_id: int | None = None


class AttachmentOut(ORMBase):
    id: int
    storage_key: str
    filename: str
    ext: str
    size_bytes: int


class SyllabusNodeOut(ORMBase):
    id: int
    subject: str
    parent_id: int | None
    title: str
    depth: int
    sort_order: int
    content: str | None
    attachments: list[AttachmentOut] = Field(default_factory=list)


class SyllabusTreeOut(SyllabusNodeOut):
    children: list["SyllabusTreeOut"] = Field(default_factory=list)


class AttachmentCreate(BaseModel):
    filename: Annotated[str, Field(min_length=1, max_length=255)]
    ext: Annotated[str, Field(min_length=1, max_length=16)]
    size_bytes: int = Field(ge=0)
    storage_key: Annotated[str, Field(min_length=1, max_length=200)] | None = None

    @field_validator("ext", mode="before")
    @classmethod
    def _normalize_ext(cls, v: str) -> str:
        # .PDF / PDF / pdf 统一成 pdf
        return str(v).lower().lstrip(".")


# ---------------------------------------------------------------------------
# 错题
# ---------------------------------------------------------------------------


class WrongQuestionCreate(BaseModel):
    subject: SubjectName
    module: Annotated[str, Field(min_length=1, max_length=200)]
    topic: TitleStr
    reason: ShortText = ""
    status: WrongStatus = "待复习"
    img_key: Annotated[str, Field(max_length=200)] | None = None
    code: Annotated[str, Field(max_length=32)] | None = None


class WrongQuestionUpdate(BaseModel):
    module: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    topic: TitleStr | None = None
    reason: ShortText | None = None
    status: WrongStatus | None = None
    img_key: Annotated[str, Field(max_length=200)] | None = None


class WrongQuestionOut(ORMBase):
    id: int
    code: str
    subject: str
    module: str
    topic: str
    reason: str
    img_key: str | None
    status: str


# ---------------------------------------------------------------------------
# 月考
# ---------------------------------------------------------------------------


class ScoreIn(BaseModel):
    subject: SubjectName
    score: int = Field(ge=0)
    # 不传则用科目的 full_score 兜底
    full_score: int | None = Field(default=None, gt=0, le=1000)

    @model_validator(mode="after")
    def _score_within_full(self) -> "ScoreIn":
        if self.full_score is not None and self.score > self.full_score:
            raise ValueError(
                f"{self.subject} 得分 {self.score} 不能超过满分 {self.full_score}"
            )
        return self


class ErrorItemIn(BaseModel):
    topic: TitleStr
    count: int = Field(default=1, ge=1)
    lost_points: int = Field(default=0, ge=0)
    reason: ShortText = ""


class ErrorModuleIn(BaseModel):
    module: Annotated[str, Field(min_length=1, max_length=200)]
    items: list[ErrorItemIn] = Field(default_factory=list)


class ExamErrorGroupIn(BaseModel):
    subject: SubjectName
    modules: list[ErrorModuleIn] = Field(default_factory=list)


class ExamCreate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=64)]
    date: dt.date | None = None
    note: str | None = None
    subjects: list[ScoreIn] = Field(default_factory=list)
    errors: list[ExamErrorGroupIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _no_duplicate_subject(self) -> "ExamCreate":
        names = [s.subject for s in self.subjects]
        if len(names) != len(set(names)):
            raise ValueError("同一场考试中科目不能重复")
        return self


class ExamUpdate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    date: dt.date | None = None
    note: str | None = None
    # 传了才整体替换
    subjects: list[ScoreIn] | None = None
    errors: list[ExamErrorGroupIn] | None = None


class ScoreOut(ORMBase):
    subject: str
    full_score: int
    score: int
    rate: float = 0.0  # 派生：得分率，百分比保留一位小数

    @model_validator(mode="after")
    def _calc_rate(self) -> "ScoreOut":
        if self.full_score > 0:
            object.__setattr__(self, "rate", round(self.score / self.full_score * 100, 1))
        return self


class ExamErrorItemOut(ORMBase):
    topic: str
    count: int
    lost_points: int
    reason: str


class ExamErrorModuleOut(ORMBase):
    module: str
    items: list[ExamErrorItemOut] = Field(default_factory=list)


class ExamErrorGroupOut(BaseModel):
    subject: str
    modules: list[ExamErrorModuleOut] = Field(default_factory=list)


class ExamOut(ORMBase):
    id: int
    name: str
    date: dt.date | None
    note: str | None
    subjects: list[ScoreOut] = Field(default_factory=list)
    errors: list[ExamErrorGroupOut] = Field(default_factory=list)
    # 派生：总分
    total_full: int = 0
    total_score: int = 0
    total_rate: float = 0.0


# ---------------------------------------------------------------------------
# 分页与统计
# ---------------------------------------------------------------------------


class PageMeta(BaseModel):
    total: int
    limit: int
    offset: int


class DailyLogPage(BaseModel):
    items: list[DailyLogOut]
    meta: PageMeta


class StatsSummary(BaseModel):
    """看板顶部的汇总数字。全部由查询实时聚合，不落库。"""

    total_days: int = 0
    total_hours: float = 0.0
    tasks_total: int = 0
    tasks_done: int = 0
    tasks_done_rate: float = 0.0
    wrong_total: int = 0
    wrong_pending: int = 0
    hours_by_subject: dict[str, float] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 文档同步
# ---------------------------------------------------------------------------


class SyncPush(BaseModel):
    """整文档推送。

    payload 用 dict 而不是固定模型：文档结构由前端定义，
    后端不该在这里再维护一份等价的 schema（两处定义必然漂移）。
    结构合法性由前端 migrate() 保证，后端只负责原子存取与版本控制。
    """

    base_version: int = Field(ge=0, description="客户端读到的版本号，用于乐观锁")
    payload: dict
    device: Annotated[str, Field(max_length=64)] | None = Field(
        default=None, description="设备标识，便于看出改动来自哪台"
    )
    force: bool = Field(
        default=False, description="true 表示忽略 base_version 强制覆盖（用户在冲突弹窗里选了覆盖）"
    )


class SyncDoc(BaseModel):
    # 不回 doc_key：它是服务端内部命名（u:<id>），客户端不需要，
    # 暴露出去只会给"猜别人的 key"提供线索。
    version: int
    payload: dict | None = None
    updated_by: str | None = None
    synced_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None


class SyncVersion(BaseModel):
    """轻量版本探测，前端轮询用它判断要不要拉全量。"""

    version: int
    updated_by: str | None = None
    synced_at: dt.datetime | None = None


class FileOut(BaseModel):
    storage_key: str
    filename: str
    ext: str
    size_bytes: int
    url: str


# ---------------------------------------------------------------------------
# 账号
# ---------------------------------------------------------------------------

# 用户名 2-32 位；具体字符集校验在 crud/users.py 里做（要有中文错误消息）
_USERNAME_MAX = 32


class RegisterIn(BaseModel):
    username: Annotated[str, Field(min_length=2, max_length=_USERNAME_MAX)]
    password: Annotated[str, Field(min_length=8, max_length=128)]
    display_name: Annotated[str, Field(max_length=64)] | None = None

    @field_validator("username", mode="before")
    @classmethod
    def _lower_username(cls, v: str) -> str:
        # 在入口就小写：库里存的永远是规范形式，查重才有意义
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("display_name", mode="before")
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None


class LoginIn(BaseModel):
    username: Annotated[str, Field(min_length=1, max_length=_USERNAME_MAX)]
    password: Annotated[str, Field(min_length=1, max_length=128)]
    device_id: Annotated[str, Field(max_length=64)] | None = None

    @field_validator("username", mode="before")
    @classmethod
    def _lower_username(cls, v: str) -> str:
        return v.strip().lower() if isinstance(v, str) else v


class UserOut(ORMBase):
    """账号出参。绝不含 password_hash / token_version / legacy_email。"""

    id: int
    username: str
    display_name: str
    is_active: bool
    last_login_at: dt.datetime | None = None
    created_at: dt.datetime


class ProfileIn(BaseModel):
    """个人信息入参。全部可选 —— PATCH 语义是"只改我传的字段"。

    不提供 user_id 字段：是谁的资料由服务端从登录态取，
    客户端永远无法指定"我要改谁的资料"。
    """

    real_name: Annotated[str, Field(max_length=64)] | None = None
    target_school: Annotated[str, Field(max_length=128)] | None = None
    target_major: Annotated[str, Field(max_length=128)] | None = None
    exam_year: int | None = None
    target_score: int | None = None
    phone: Annotated[str, Field(max_length=32)] | None = None
    bio: Annotated[str, Field(max_length=2000)] | None = None


class ProfileOut(ORMBase):
    user_id: int
    real_name: str
    target_school: str
    target_major: str
    exam_year: int | None = None
    target_score: int | None = None
    phone: str
    bio: str
    updated_at: dt.datetime


# ---------------------------------------------------------------------------
# API Key（第三方客户端凭据）
# ---------------------------------------------------------------------------

# 与 crud/apikeys.py 的 VALID_SCOPES 保持同一份口径
ApiKeyScope = Literal["read", "write"]


class ApiKeyCreate(BaseModel):
    """签发请求。

    刻意不提供 user_id —— 给谁签发由登录态决定，客户端无法指定。
    """

    name: Annotated[str, Field(max_length=64)] = ""
    scope: ApiKeyScope = "read"
    expires_at: dt.datetime | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _clean(cls, v: str | None) -> str:
        return _strip(v) if isinstance(v, str) else ""


class ApiKeyOut(ORMBase):
    """key 列表项。含明文前缀便于辨认，绝不含 key_hash。"""

    id: int
    name: str
    key_prefix: str
    scope: str
    expires_at: dt.datetime | None = None
    revoked_at: dt.datetime | None = None
    last_used_at: dt.datetime | None = None
    created_at: dt.datetime


class ApiKeyCreatedOut(ApiKeyOut):
    """签发响应。比 ApiKeyOut 多一个 plaintext。

    **只在这一个响应里出现一次**，服务端不存明文，无法再次获取。
    """

    plaintext: str
    warning: str = "请立即保存，此 Key 不会再次显示"


# ---------------- Dify 后台管理器 ----------------


class DifyBindIn(BaseModel):
    """绑定请求。密码允许留空——表示只改邮箱、沿用已存的密码。"""

    email: Annotated[str, Field(max_length=254)]
    password: Annotated[str, Field(max_length=128)] = ""

    @field_validator("email")
    @classmethod
    def _check_email(cls, v: str) -> str:
        v = _strip(v).lower()
        # 只做最基本的形状校验：Dify 自己的账号体系不强制 RFC 5322，
        # 这里卡太死会把合法账号挡在门外
        if "@" not in v or v.startswith("@") or v.endswith("@"):
            raise ValueError("邮箱格式不正确")
        return v


class DifyStatusOut(BaseModel):
    """绑定状态。前端用它决定是显示「打开」还是「先绑定」。"""

    dify_base_url: str
    configured: bool  # 后端是否配好了 Dify 地址
    bound: bool
    email: str | None = None
    status: str | None = None
    last_login_at: dt.datetime | None = None
    last_error: str | None = None


class DifyHandoffOut(BaseModel):
    """跳转结果。url 是浏览器应该新开标签访问的地址。"""

    url: str
    email: str
    # 是否把登录 Cookie 一并下发成功。false 时前端应提示"需要在 Dify 里登录一次"
    auto_login: bool
    message: str = ""


SyllabusTreeOut.model_rebuild()
