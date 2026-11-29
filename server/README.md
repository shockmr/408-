# 考研进度追踪 —— 后端数据库模块

> **本目录是「后端」。** 前端在仓库根目录的 `src/`（React + Vite），二者通过 `/api/v1/*` 通信。
> 前后端整体说明见根目录 [README.md](../README.md) 的「仓库结构 · 前后端划分」。

纯后端服务，为 `study-progress-app` 提供持久化能力。技术栈：**FastAPI + SQLAlchemy 2.0 + Alembic + SQLite**（可一行配置切 PostgreSQL）。

## 快速开始

```bash
cd server
python -m venv .venv
.venv/Scripts/activate          # Windows；Linux/macOS 用 source .venv/bin/activate
pip install -r requirements.txt

python -m alembic upgrade head  # 建表（迁移方式，推荐）
python -m app.cli seed          # 灌种子数据（四科/三阶段/29 个里程碑/6 个关键日期）
python -m app.cli demo          # 可选：灌一条示例日志 + 一场月考

python -m uvicorn app.main:app --reload --port 8000
```

打开 <http://127.0.0.1:8000/docs> 可直接点按钮调接口。

```bash
python -m pytest -q             # 87 个测试
python -m app.cli check         # 自检：表数/外键/索引/PRAGMA 是否生效
```

## 目录结构

```
server/
├─ app/
│  ├─ main.py                应用工厂：CORS、异常处理器、路由注册、lifespan
│  ├─ cli.py                 命令行：init / seed / demo / drop / check
│  ├─ core/
│  │  ├─ config.py           配置（Pydantic Settings，全部走环境变量）
│  │  ├─ database.py         引擎与会话；SQLite 的 PRAGMA 在这里挂
│  │  ├─ errors.py           统一错误信封 + 异常处理器
│  │  └─ seed.py             种子数据（幂等，可反复执行）
│  ├─ models/                ORM 模型（表结构定义）
│  │  ├─ base.py             DeclarativeBase + 命名约定 + 时间戳混入
│  │  ├─ subject.py          科目（用科目名当主键）
│  │  ├─ timeline.py         阶段 / 里程碑 / 关键日期
│  │  ├─ daily.py            日志 / 任务 / 时长
│  │  ├─ syllabus.py         章节树（邻接表）/ 附件元数据
│  │  └─ exam.py             错题 / 月考 / 单科分数 / 错误明细两层
│  ├─ schemas/__init__.py    Pydantic 入参出参 + 跨字段校验
│  ├─ crud/                  数据访问层（唯一写 SQL 的地方）
│  │  ├─ base.py             分页、提交回滚等公共件
│  │  ├─ subjects.py         科目
│  │  ├─ timeline.py         时间轴
│  │  ├─ daily.py            日志 / 任务 / 时长 / 汇总
│  │  ├─ syllabus.py         章节树 / 附件
│  │  └─ exams.py            错题 / 月考 / 趋势计算
│  └─ api/v1/                路由层（只做转发，不含业务逻辑）
├─ alembic/                  迁移脚本目录
│  ├─ env.py                 Alembic 环境（读 app 配置）
│  └─ versions/              生成的迁移文件
├─ tests/                    pytest：模型约束 / CRUD / API
├─ alembic.ini               迁移配置（**必须保持纯 ASCII**）
└─ requirements.txt
```

## 表结构一览（14 张）

| 表 | 说明 | 关键约束 |
|---|---|---|
| `subjects` | 科目维度（数二/英二/408/政治） | **主键是科目名**，不是自增 id |
| `stages` | 基础/强化/冲刺 | name 唯一；起止日期可为 NULL |
| `milestones` | 阶段 × 科目的里程碑 | (stage_id, subject, title) 唯一；随阶段级联删 |
| `key_dates` | 报名/初试/月考等节点 | label 唯一；date 可为 NULL |
| `daily_logs` | 一天一条 | log_date 唯一 |
| `daily_tasks` | 当天任务 | code 唯一（`T-MMDD-NN`）；status/stage 用 CHECK 卡死；随日志级联删 |
| `study_durations` | 某天某科时长 | (log_id, subject) 唯一；CHECK `0 ≤ hours ≤ 24` |
| `syllabus_nodes` | 章节树（邻接表） | 自引用 parent_id；同父下 title 唯一；CHECK depth ≥ 0 |
| `attachments` | 附件元数据 | storage_key 唯一；**二进制不入库** |
| `wrong_questions` | 错题 | code 唯一；status CHECK 仅「待复习/已掌握」 |
| `exams` | 一场月考 | (name, date) 唯一；date 可为 NULL |
| `exam_subject_scores` | 单科分数 | (exam_id, subject) 唯一；CHECK `0 ≤ score ≤ full_score` |
| `exam_error_modules` | 错误明细第一层 | (exam_id, subject, module) 唯一 |
| `exam_error_items` | 错误明细第二层 | CHECK `count > 0`、`lost_points ≥ 0` |

## 三个设计决定（都不是随手选的）

**1. 得分率、涨跌趋势、第几天都不落库。**

`rate` / `trend` / `day` 都由查询实时计算。原因：它们是别处数据的函数，一旦存字段就会出现「改了分数但得分率还是旧值」。`day` 尤其典型——补录一条更早日期的日志时，后面所有日志的「第几天」都要 +1，存字段就得批量 UPDATE 且并发下必然错位。

代价是每次查询多一次计算，收益是永远不会自相矛盾。

**2. 科目名当主键，而不是自增 id。**

前端 `src/data.js` 里所有关联都用科目名（`'数二'`、`'408'`）。用自增 id 的话，每一处关联都要多一次映射表查询或前端本地映射，出错概率更高。科目集合本身是考研四科这个业务常量，不会动态增长。

**3. `alembic.ini` 必须保持纯 ASCII。**

踩过的坑：Alembic 用系统 locale 编码（中文 Windows 是 GBK）读这个文件，写在里面的中文注释会直接 `UnicodeDecodeError` 让迁移跑不起来。所有说明都挪到了 `alembic/env.py`。

## 统一错误响应

成功直接返回资源本身；失败统一为：

```json
{
  "error": {
    "code": "validation_error",
    "message": "输入校验未通过",
    "details": [{ "field": "tasks.0", "message": "...", "type": "value_error" }]
  },
  "request_id": "7486ffe1191a"
}
```

| HTTP | code | 触发场景 |
|---|---|---|
| 400 | `bad_request` | 参数格式错误（如任务编号不符合 `T-MMDD-NN`） |
| 404 | `not_found` | 资源不存在 |
| 409 | `conflict` / `duplicate_entry` | 唯一键冲突、重复录入 |
| 422 | `validation_error` | Pydantic 校验失败（类型、范围、跨字段规则） |
| 422 | `business_rule_violation` | 业务规则违反（分数超满分、章节成环、时长超 24h） |
| 422 | `invalid_reference` | 引用的关联记录不存在 |
| 500 | `internal_error` / `database_error` | 未预期异常（堆栈只进日志，不外泄） |

`X-Request-ID` 同时放在响应头，出问题按这个 id 搜日志能定位到具体请求。

## 前端如何对接

前端当前是纯前端 SPA，数据在 `localStorage`。接后端有两种走法：

**A. 增量切换（推荐）** — 保留 localStorage 作为离线缓存，`src/store.js` 里的写函数改成先调 API、失败时降级到本地。这样已录入的数据不会丢，断网也能用。

**B. 整体替换** — `store.js` 里的 `load()` 改为从 `GET /api/v1/...` 拉取，写操作全部走 API。数据集中到服务器，可多设备同步，但需要一次性的数据导入脚本（把现有 localStorage 的 `study-progress-state` 转成 API 调用）。

字段对照基本一一对应，注意三处命名差异：
- 前端 `tasks[].id`（`T-0824-01`）→ 后端 `tasks[].code`
- 前端 `durations[].hours` → 后端同名字段，但 JSON 里是 float（DB 里是 `Numeric(4,2)`）
- 前端 `errors[].modules[].items[].lost` → 后端 `lost_points`

## 迁移到 PostgreSQL

```bash
pip install "psycopg[binary]"
# .env 里改：
DATABASE_URL=postgresql+psycopg://user:pass@127.0.0.1:5432/kaoyan
python -m alembic upgrade head
```

模型里没有用任何 SQLite 专有语法（没写 trigger、没用 `AUTOINCREMENT`、JSON 字段也没用）。唯一需要注意的是 `render_as_batch` 会自动跟着 `DATABASE_URL` 的方言开关。

## 生产部署要点

```bash
ENV=prod
python -m alembic upgrade head          # 显式迁移，不要依赖启动自动建表
gunicorn app.main:app -k uvicorn.workers.UvicornWorker -w 2 -b 127.0.0.1:8001
```

`ENV=prod` 时 lifespan **不会**自动建表或灌种子——否则应用启动会绕过 Alembic 的版本表，导致结构变更失去记录。SQLite 下用 `-w 1` 单进程最稳妥（多进程写同一文件容易 `database is locked`）；要并发就上 PostgreSQL。

## 已知限制

1. **没有认证**。所有接口匿名可访问。单用户自用够，要让别人访问必须加鉴权（目前建议只监听 `127.0.0.1`，由前置代理统一拦截）。
2. **附件只有元数据**。`attachments` 表存文件名/大小/扩展名，二进制需要另配对象存储或本地文件服务，`storage_key` 就是对外的取流标识。
3. **章节树的 `depth` 是冗余字段**。写入时服务端会保证它与 parent 链一致，但如果直接手改数据库就可能不一致——用 API 就没这个问题。
4. **月考的分数与错题明细是「整体替换」语义**。`PATCH /exams/{id}` 传了 `subjects` 就整个覆盖，不是逐条 diff。前端编辑时应当提交完整数组。
5. **`SubjectName` 是 Literal，科目集合固定为四科**。`POST /subjects` 只用于幂等初始化，日常调整走 `PATCH`。

## 待你确认的信息

在接入实际使用前，这几项会影响实现方式：

1. **是否需要登录？** 若只在本机自用，现在这样不动即可。若要给同学或手机访问，需要确定认证方式（单用户密码 / 多用户账号）。
2. **是否需要多设备同步、多人共用？** 如果需要，现有浏览器的 `localStorage` 数据要迁移到服务器，我可以写一次性导入脚本。
3. **附件（错题截图、PDF）存在哪里？** 现在只有元数据表。选项：服务器本地目录（简单）、对象存储（可扩展）、继续留浏览器 IndexedDB（不需后端）。
4. **要不要迁移现有浏览器数据？** 目前 localStorage 里已有真实记录（日志、错题、月考）。要先确认，我再写导出 → 入库的脚本，避免你重新录一遍。
5. **计分口径**：`subjects.full_score` 现在按考研标准（数二 150 / 英二 100 / 408 150 / 政治 100）。若你的月考按别的满分制（比如都折算成 100），需要调整。