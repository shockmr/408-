# 考研进度追踪 · Study Progress App

> 408 考研进度记录智能体：一个考研复习管理系统 —— 追踪时间轴、每日日志、章节目录、错题档案与月考成绩，内置 AI 智能助手，用自然语言帮你录入和查询数据。**支持多设备同步，附件存服务器。**

**当前版本：v1.3.0**（数据协议 VERSION 3）

**线上地址：http://124.221.222.190/kaoyan/** · 部署与更新见 [DEPLOY.md](./DEPLOY.md)

> v1.3.0 起需用**用户名**注册登录，**每个账号的数据（含附件）完全隔离**。

## 🗂️ 仓库结构 · 前后端划分

本仓库是**前后端同仓**（monorepo），两部分代码各放一处，按目录名即可区分：

| 部分 | 目录 | 角色 | 技术栈 | 启动方式 | 默认端口 |
|------|------|------|--------|----------|----------|
| **前端·桌面端** | `src/` `index.html` `vite.config.js` `public/` | 浏览器里跑的界面，React 单页应用 | React 19 + Vite 8 + Tailwind CSS 4 | `npm run dev` | `5173` |
| **后端·API 服务** | `server/` | 提供 HTTP 接口的服务端，FastAPI 应用 | FastAPI + SQLAlchemy 2.0 + Alembic + SQLite | `uvicorn app.main:app` | `8001` |

**怎么快速看出来**：根目录下 `package.json`、`vite.config.js`、`index.html` 属于**前端**；`server/` 目录里有 `requirements.txt`、`alembic.ini`、`app/` 的就是**后端**。

**二者的连接方式**：

```
浏览器 ──> 前端（React，src/）
             │  通过 /api/v1/* 发 HTTP 请求
             ▼
          后端（FastAPI，server/）──> SQLite（server/data/app.db）
             │
             └──> 附件文件（server/data/files/）
```

- 开发期：`vite.config.js` 里的 `proxy` 把 `/api/v1` 转发到后端的 `8001` 端口，所以前后端可以分开跑。
- 生产期：前端构建产物由 Caddy 托管在 `/kaoyan/`，后端只监听 `127.0.0.1:8001`，由 Caddy 用子路径反代，对外统一走 80/443。

**目录补充说明**（完整清单见 [项目结构](#-项目结构)）：

| 目录 | 归属 | 用途 |
|------|------|------|
| `src/` | 前端 | 全部界面代码：`pages/` 页面、`components/` 组件、`store.js` 数据层 |
| `server/` | 后端 | 全部服务端代码：`app/` 业务、`alembic/` 迁移、`tests/` 测试 |
| `deploy/` | 部署 | systemd 单元、Caddy 配置片段、安装脚本，前后端上线都用 |
| `design/` | 设计 | 设计稿与原型参考，不参与构建 |
| `tests/` | 测试 | Playwright 浏览器端 e2e，跑的是**前端 + 后端联调** |
| `dist/` | 构建产物 | `npm run build` 输出，**不入库** |

## ✨ 功能特性

- **总时间轴**：基础 / 强化 / 冲刺三阶段 × 四科目的里程碑进度可视化，含整体与分阶段进度条
- **每日日志**：管理每日学习任务、各科时长与复盘（时长失焦才落盘，支持任务增删与状态流转）
- **章节目录**：树形知识点目录，支持手动维护与批量导入
  - 支持上传 **Markdown / Excel（.xlsx .xls .csv）/ Word 表格（.docx）** 自动解析
  - 内置可下载的上传模板（一级 / 二级 / 三级目录列）
  - 408 模块按一级目录查重，重复条目不重复添加
  - 叶子节点可挂 **Word / 图片 / PDF 附件**（≤20MB，**存服务器**）或**手写内容**（支持 Markdown 渲染预览）
- **错题档案**：四科恒定展示，按状态筛选，记录错误原因与掌握状态，支持配图与删除
- **月考分析**：列表 → 详情两级视图，各科得分率、趋势与模块化错误表，支持删除场次
- **AI 智能助手**：对话式操作数据，内置 17 个工具（3 读 / 14 写），写操作需确认后落盘
- **多设备同步**：改动自动推送到服务器，换设备打开即看到同一份数据；冲突时由你裁决，不会静默覆盖
- **账号与数据隔离**：用户名注册/登录（不用邮箱），每个账号只读写自己的快照、附件与个人信息；密码 scrypt 加盐哈希，会话 30 天滚动续期
- **个人信息**：姓名、报考院校/专业、考试年份、目标总分、联系方式、备考宣言，按 `user_id` 一对一绑定
- **附件上云**：章节目录附件与错题图片存服务器（sha256 寻址，相同文件只存一份），断网时暂存本机、联网后自动补传
- **数据备份**：侧边栏一键导出/导入 JSON，迁移前自动留快照，重置前自动下载备份

## 🛠 技术栈

| 层 | 技术 |
|----|------|
| 前端 | React 19 + Vite 8 |
| 样式 | Tailwind CSS 4 |
| 表格解析 | SheetJS（xlsx，按需懒加载）+ JSZip |
| Markdown | marked + hast-util-sanitize（白名单消毒后渲染） |
| 本地持久化 | `localStorage`（结构化状态）+ `IndexedDB`（附件缓存） |
| 后端 | FastAPI + SQLAlchemy 2.0 + Alembic + SQLite（可换 PostgreSQL） |
| AI 集成 | OpenAI 兼容 API（中转站模式） |
| 质量校验 | oxlint + Vitest + Playwright |

## 📁 数据模型

| 数据域 | 说明 |
|--------|------|
| 时间轴 `timeline` | 3 阶段 × 4 科目 × 里程碑 |
| 关键日期 `keyDates` | 报名、现场确认、初试等重要节点 |
| 每日日志 `dailyLogs` | 每日任务、学习时长、复盘 |
| 错题档案 `wrongQuestions` | 按科目分类的错题 |
| 月考分析 `exams` | 场次成绩、得分率、模块化错误表 |
| 章节目录 `syllabus` | 各科目章节树、叶子内容与附件元数据 |

**科目配置**：数学二（150）· 英语二（100）· 408（150）· 政治（100）
> 月考满分口径即按此：数二 150 / 英二 100 / 408 150 / 政治 100，合计 500。

**存储位置**：

| 位置 | 内容 |
|------|------|
| `study-progress-state`（localStorage） | 全部结构化状态（VERSION 3），**离线读取的权威源** |
| `study-progress-state-backup`（localStorage） | 迁移/重置前的自动快照 |
| `study-progress-chat`（sessionStorage） | 对话历史 |
| `study-progress-attachments`（IndexedDB） | 附件二进制缓存（服务器不可用时的降级副本） |
| `study-progress-last-sync`（localStorage） | 同步基线版本号 |
| `study-progress-device-id`（localStorage） | 设备标识（仅用于冲突提示里区分设备，不是凭据） |
| `users` / `user_sessions` 表（服务器） | 用户名、密码哈希、会话 |
| `user_profiles` 表（服务器） | 个人信息，按 `user_id` 与账号一对一 |
| `documents` 表（服务器） | 整份文档快照 + 版本号，`user_id` 归属 |
| `attachment_blobs` 表（服务器） | 附件归属登记（谁上传的） |
| `document_claims` 表（服务器） | 无账号时期旧数据的认领记录 |
| `data/files/`（服务器） | 附件二进制，按 sha256 分两级目录存放 |

## 🔐 账号与数据隔离

**账号是纯用户名，不是邮箱。** 自用场景没有找回密码、改邮箱的需求，邮箱只会带来「要收信、要验证、防伪造」的额外负担。
真正把数据绑在一起的是 **`users.id`** —— 所有业务表、文档、附件一律引用 `user_id`，改用户名不会动到任何一行关联数据。

**会话凭证放 HttpOnly Cookie，不放 localStorage。** 同源子路径部署（`/kaoyan/` + `/kaoyan-api/`）不需要跨域协商，
而 `localStorage` 里的 JWT 一旦被 XSS 读走就无法撤销 —— Cookie 方案要「退出所有设备」只需一条 `DELETE`。

| 表 | 作用 | 关键约束 |
|----|------|----------|
| `users` | 登录凭据 | `username` 唯一（存前统一小写）、`password_hash`、`is_active`、`token_version` |
| `user_sessions` | 会话 | 只存 token 的 `sha256`，DB 泄露 ≠ 会话泄露；`expires_at` 索引 |
| `user_profiles` | 个人信息 | `user_id` **唯一**外键（一对一）；姓名/报考院校/专业/年份/目标分/电话/宣言 |
| `documents` | 文档快照 | `user_id` 外键；`doc_key` 由服务端按 `f"u:{user_id}"` 推导 |
| `attachment_blobs` | 附件归属 | `storage_key` 唯一 + `owner_id` |
| `document_claims` | 旧数据认领 | `doc_key` 唯一，一次性 |

`users` 只放**登录必需**的东西，个人资料单独一张表：两者读写频率、可导出范围、权限边界都不同，
混在一起会让「改个报考院校」也碰一次用户的凭据行。

几条刻意的设计：

- **`doc_key` 不再由前端传**。v1.1 的 `?doc_key=xxx` 查询参数已删除 —— 让调用方自己命名 key，鉴权就等于没做。
- **个人信息接口不接收 `user_id`**。`GET/PATCH /auth/profile` 一律从 Cookie 会话取当前用户，
  客户端传了 `user_id` 也无效（有测试覆盖），想改别人的资料无从表达。
- **下载他人附件返回 404 而不是 403**。403 等于告诉对方「这个 key 有效，只是不是你的」。
  但**先校验 key 格式（400）再查归属（404）**，否则非法 key 和「别人的 key」会被混成同一个错误。
- **登录失败文案统一**为「用户名或密码不正确」，未知用户分支也会跑一遍 `hash_password()` 烧掉等量 CPU，防枚举 + 防时序侧信道。
- **密码哈希用 `hashlib.scrypt`**（N=16384, r=8, p=1），标准库实现、零第三方依赖；参数写在哈希串里，日后调参可凭 `needs_rehash` 在登录时静默升级。
- **`PATCH /auth/profile` 是部分更新**（`exclude_unset`）。否则改一次手机号会把报考信息全清空。
- **旧数据不自动归属给第一个注册者**（那个人可能是错的）。`doc_key='default'` 的老行 `user_id=NULL`，谁都看不见，
  需在界面上显式认领一次；账号已有数据时拒绝认领，避免静默覆盖。

### 用户名规则

2–32 位，**字母 / 数字 / 下划线 / 点 / 中划线**，必须以字母或数字开头；统一小写存储（`MrShock` 与 `mrshock` 是同一个账号）。
含 `@` 的串会被拒 —— 邮箱已不再作为账号形态被接受。

两层校验，状态码不同是设计使然：
| 层 | 拦什么 | 状态码 |
|----|--------|--------|
| pydantic schema | 长度越界（<2 或 >32） | 422 |
| crud 层 | 字符集、首字符（要中文错误消息） | 400 |

### 账号相关的运维命令

```bash
cd server
python -m app.cli create-user          # 交互式建号（用户名 + getpass 密码，不进 shell 历史）
python -m app.cli list-users           # 用户名 / 文档版本 / 附件数 / 最后登录
python -m app.cli reset-password       # 重置密码，并吊销该账号全部会话
```

### 两个必须知道的限制

1. **14 张业务表（`daily` / `exams` / `syllabus` / `wrong_questions` / `subjects` …）目前没有 `user_id`**，
   它们的接口无法隔离。**当前前端一行都没调用这些接口**（数据全走 `/sync` 整文档），所以没有实际暴露面；
   但若将来要启用这些 REST 接口，必须先加 `user_id` 再放出来。
2. **`COOKIE_SECURE` 目前是 `False`**。站点跑在 `http://124.221.222.190`，浏览器在纯 HTTP 下会静默丢弃带 `Secure` 的 Cookie，
   登录会「成功但立刻掉线」。等配上 HTTPS 后必须改成 `True`。

## 🔄 同步机制

**整文档快照 + 版本 CAS**，不做行级同步。前端数据是一份嵌套文档（日历/错题/月考/目录树互相引用），
行级同步要处理跨实体引用失效，复杂度远超收益。

```
本地改动 → 防抖 1.5s → 附件补传 + 回填 storage_key → PUT 整份快照（带 base_version）
                                    ↓
                       服务端校验 base_version == 当前 version
                          ├─ 相等 → version+1 写入
                          └─ 不等 → 409，回传服务器那份数据 → 前端弹窗让人选
```

几条刻意的设计：

- **离线优先**：`localStorage` 始终是读取源。断网时一切照常，恢复后自动补推。
- **首次对齐以云端为准**：新设备打开时若云端已有数据，先拉下来覆盖本地。
  否则第二台设备会用自己的种子数据把云端真数据盖掉 —— 这是整文档快照同步最容易踩的坑。
- **冲突不自动合并**：两份嵌套文档自动合并无法保证语义正确，宁可让人在两份之间选一份。
- **应用远端数据不上推**：`replaceStateFromRemote` 不触发本地变更通道，否则形成推送回环。

## 🚀 快速开始

### 只跑前端（数据存本机）

```bash
npm install
npm run dev
```

后端没起时前端照常可用，只是状态条显示"离线"。

### 前后端一起跑（完整体验）

```bash
# 终端 1：后端
cd server
python -m venv .venv && .venv/Scripts/activate    # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8001 --reload

# 终端 2：前端
npm run dev
```

`vite.config.js` 已配好 `/kaoyan-api` → `127.0.0.1:8001` 的代理，前端代码不用区分环境。

### 质量校验

```bash
npx oxlint src            # 前端静态检查
npx vitest run            # 前端单测（44 个）
node tests/e2e-sync.mjs   # 多设备同步 e2e（需后端 + preview 在 5199）
node tests/e2e-auth-ui.mjs # 登录门禁 + 双设备隔离 UI e2e（需后端 8001 + preview 4175）
cd server && .venv/Scripts/python.exe -m pytest -q   # 后端单测（169 个）
```

首次打开会停在登录页，点「注册」用邮箱建号即可（密码至少 8 位）。账号建好后数据自动绑定到该账号。

- **从 v1.1 之前升上来**：旧数据属 `doc_key='default'` 的无主行，登录后界面上会出现「认领旧数据」入口，点一次即可归到当前账号。
  若账号里已有数据，系统会拒绝认领（避免静默覆盖）。
- **关闭注册**：在 `.env` 里设 `ALLOW_REGISTER=False`，之后只能用 CLI 建号。
- **配了 HTTPS 之后**：务必把 `COOKIE_SECURE` 改成 `True`。

首次使用请在「智能助手」右上角设置中配置中转站地址、模型名与 API Key（点击「测速」可验证连接）。
已有数据的话，打开「迁移到服务器」跑一次，把本机数据和附件一起传上去。

## 📂 项目结构

```
src/
├── main.jsx              # 入口（含 e2e 调试出口，仅非生产构建）
├── App.jsx               # 主控制器（AI 循环 + 路由 + 同步启动）
├── store.js              # 数据层（localStorage + 字段级迁移 + 变更通道）
├── data.js               # 种子数据 + 科目配置
├── agent/                # AI 智能体
├── components/           # 登录面板、对话面板、备份面板、迁移面板、同步状态条
├── pages/                # 5 个数据页面
└── utils/
    ├── auth.js           # 会话状态（内存态，不落 localStorage）
    ├── cloudSync.js      # 同步客户端（拉取/推送/冲突/附件）
    └── attachments.js    # 附件层（服务器优先，IndexedDB 降级）

server/
├── app/
│   ├── core/
│   │   ├── security.py   # scrypt 密码哈希 + 会话 token
│   │   └── storage.py    # 附件落盘（sha256 寻址 + sidecar 存扩展名与原名）
│   ├── models/user.py    # users / user_sessions / user_profiles / attachment_blobs / document_claims
│   ├── crud/
│   │   ├── users.py      # 注册、认证、会话开/关/吊销、个人信息读写
│   │   ├── files.py      # 附件归属登记与越权拦截
│   │   └── sync.py       # 整文档读写与版本 CAS（按 user_id 隔离）
│   ├── api/deps.py       # 当前登录用户依赖（Cookie → 会话 → User）
│   ├── api/v1/           # 路由层（auth / sync / files / …）
│   └── cli.py            # create-user / list-users / reset-password
├── alembic/              # 迁移脚本
└── tests/                # pytest

deploy/
├── kaoyan-api.service    # systemd 单元
├── caddy-kaoyan-api.conf # Caddy 反代片段
└── install-api.sh        # 后端安装脚本（幂等）
```

## 📝 说明

- **每个账号只能访问自己的数据**：文档快照按 `user_id` 归属、附件按 `owner_id` 登记，跨账号一律 404。
- 附件实体在服务器上，**已包含在多设备同步范围内**；导出备份的 JSON 只含元数据，不含附件二进制。
- 后端仍只监听 `127.0.0.1`，必须经 Caddy 子路径反代访问（Cookie 的 `Path=/` 与子路径部署配合正常）。
- 后端只支持 1 个 worker：整份文档走 CAS，SQLite 也不适合多写者。要扩展先换 PostgreSQL。
- AI 功能的 API Key 明文存在各自浏览器，服务器不接触。
