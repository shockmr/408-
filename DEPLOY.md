# 部署说明（服务器 124.221.222.190）

> 版本 v1.2.0 · 部署日期 2026-10-28（v1.1 部署日），v1.2 账号体系待部署
>
> v1.1 相比 v1.0 的变化：**新增后端服务**，数据从"只存本机浏览器"改为"服务器 + 本机双写"，
> 支持多设备同步、附件存服务器、现有数据迁移。原纯前端版本没有后端。
>
> v1.2 相比 v1.1 的变化：**新增账号体系与数据隔离**。需要登录才能使用，每个账号的数据（含附件）完全隔离。
> 本次含数据库迁移（新增 4 张表 + `documents.user_id` 列），部署前请先看第 6 节。

## 访问地址

**http://124.221.222.190/kaoyan/**

需要注册/登录（v1.2.0 起）。首次使用点「注册」建号，数据自动绑定到当前账号。

## 部署架构

服务器上原本已运行「股票宏观分析系统」，80/443 由 Caddy 独占。本项目以**子路径**方式挂载，
后端以**独立端口 + 子路径代理**接入，三者互不干扰：

```
Caddy (80 / 443)
├── /kaoyan/*        → 静态文件  /var/www/kaoyan-progress        ← 前端
├── /kaoyan-api/*    → 反代 127.0.0.1:8001                       ← 后端（新增）
└── /*（其余）        → basic_auth + 反代 127.0.0.1:5000          ← 股票系统（未改动）
```

Caddy 的 `handle` 是互斥分组，`/kaoyan/*` 只匹配 `kaoyan/` 开头的路径，与 `/kaoyan-api/...`
不冲突，命中任一条后都不会落到 `basic_auth`。

## 服务器上的目录

| 路径 | 用途 |
|------|------|
| `/var/www/kaoyan-progress/` | 前端静态文件（www-data 所有） |
| `/home/ubuntu/kaoyan-progress/server/` | 后端代码 + 虚拟环境 |
| `/home/ubuntu/kaoyan-progress/server/data/app.db` | SQLite 数据库 |
| `/home/ubuntu/kaoyan-progress/server/data/files/` | 附件二进制（按 sha256 存放） |
| `/home/ubuntu/kaoyan-progress/deploy/` | 服务单元与安装脚本 |
| `/etc/kaoyan-api.env` | 后端环境变量（含数据库路径） |
| `/etc/systemd/system/kaoyan-api.service` | 后端服务单元 |
| `/etc/caddy/kaoyan.conf` | 前端路由配置（被 Caddyfile import） |
| `/home/ubuntu/kaoyan-progress/update.sh` | 前端一键更新脚本 |
| `/home/ubuntu/kaoyan-progress/backups/` | 每次更新前的自动备份 |

## 首次部署后端

### 1. 上传后端代码

```bash
cd "C:\Users\17412\Desktop\Mrshock的考研之旅\study-progress-app"

# 只传必要文件，别把 .venv / data / __pycache__ 带上
tar -czf /tmp/kaoyan-server.tar.gz \
  --exclude='.venv' --exclude='data' --exclude='__pycache__' --exclude='.pytest_cache' \
  -C . server deploy

MSYS_NO_PATHCONV=1 scp /tmp/kaoyan-server.tar.gz \
  ubuntu@124.221.222.190:/home/ubuntu/kaoyan-progress/
```

### 2. 解压并安装

```bash
ssh ubuntu@124.221.222.190
cd /home/ubuntu/kaoyan-progress
tar -xzf kaoyan-server.tar.gz          # 会覆盖 server/ 与 deploy/，不动 data/

sudo bash deploy/install-api.sh
```

脚本依次完成：建 venv → 装依赖 → 写 `/etc/kaoyan-api.env`（已存在则不动）→
`alembic upgrade head` → 装 systemd 单元 → 启动 → 探活。

> 脚本是幂等的，重复跑只会更新代码与依赖并重启服务，**不会碰数据库和附件**。

### 3. 挂上 Caddy 反代

在 Caddyfile 的两个 site block（`:80` 与 `https://124.221.222.190`）里，
各自已有的 `handle /kaoyan/*` **之前**加两行：

```
import kaoyan_api
redir /kaoyan /kaoyan/ 308
```

第二行不能省，原因见下方「注意事项 4」。

完整片段见 `deploy/caddy-kaoyan-api.conf`。它定义了一个 `kaoyan_api` 宏，
内含 `handle /kaoyan-api/* { uri strip_prefix /kaoyan-api; reverse_proxy 127.0.0.1:8001 }`。

```bash
sudo cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak.$(date +%Y%m%d%H%M%S)
sudo vi /etc/caddy/Caddyfile          # 两处加 import kaoyan_api
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

**必须先 validate 再 reload**。配置有错时 reload 会让 Caddy 拒绝加载新配置，
validate 能在不影响线上服务的前提下把错拦下来。

### 4. 验证

```bash
# 后端本体（绕过代理，避免本机 http_proxy 环境变量干扰）
curl -s --noproxy '*' http://127.0.0.1:8001/api/v1/health
# → {"status":"ok"}

# 经 Caddy 的外部路径
curl -s http://124.221.222.190/kaoyan-api/api/v1/health

# 前端仍可访问，股票系统仍 401
curl -s -o /dev/null -w "kaoyan: %{http_code}\n" http://124.221.222.190/kaoyan/
curl -s -o /dev/null -w "stock : %{http_code}\n" http://124.221.222.190/
```

## 更新前端

```bash
cd "C:\Users\17412\Desktop\Mrshock的考研之旅\study-progress-app"
MSYS_NO_PATHCONV=1 npx vite build --base=/kaoyan/
tar -czf /tmp/kaoyan-dist.tar.gz -C dist .
scp /tmp/kaoyan-dist.tar.gz ubuntu@124.221.222.190:/home/ubuntu/kaoyan-progress/upload.tar.gz
ssh ubuntu@124.221.222.190 'sudo bash /home/ubuntu/kaoyan-progress/update.sh'
```

> **`MSYS_NO_PATHCONV=1` 不能省**。Git Bash 会把 `/kaoyan/` 当成 Unix 路径改写成
> `/workbuddy/resources/vendor/PortableGit/kaoyan/`，导致资源 404。

## 更新后端

```bash
tar -czf /tmp/kaoyan-server.tar.gz --exclude='.venv' --exclude='data' \
  --exclude='__pycache__' -C . server deploy
scp /tmp/kaoyan-server.tar.gz ubuntu@124.221.222.190:/home/ubuntu/kaoyan-progress/
ssh ubuntu@124.221.222.190 'cd /home/ubuntu/kaoyan-progress && tar -xzf kaoyan-server.tar.gz && sudo bash deploy/install-api.sh'
```

## 前端与后端的对接

前端请求基址写死为 `/kaoyan-api/api/v1`（见 `src/utils/cloudSync.js` 顶部）。
两段路径分别对应 Caddy 的前缀与后端的 `API_PREFIX`，缺一不可。

要换域名或换前缀时，用环境变量覆盖，不用改代码：

```bash
VITE_API_BASE=https://example.com/api/v1 npx vite build --base=/kaoyan/
```

开发时 `vite.config.js` 里已配好等价的代理（`/kaoyan-api` → `127.0.0.1:8001`），
前后端同时起就能联调：

```bash
cd server && ./.venv/Scripts/python.exe -m uvicorn app.main:app --port 8001 --reload
npx vite            # 另一个终端
```

## 常用运维命令

```bash
# 后端
sudo systemctl status kaoyan-api
sudo journalctl -u kaoyan-api -f          # 实时日志
sudo systemctl restart kaoyan-api

# 数据库备份（含附件）
sudo tar -czf /home/ubuntu/kaoyan-progress/backups/data-$(date +%Y%m%d).tar.gz \
  -C /home/ubuntu/kaoyan-progress/server data

# 附件占用（需登录，未登录返回 401）
curl -s --noproxy '*' -b "kaoyan_sid=$SID" http://127.0.0.1:8001/api/v1/files/-/stats

# Caddy
sudo systemctl status caddy
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
```

## 注意事项

1. **不要动 Caddyfile 里 `:80 {}` 和 `https://124.221.222.190 {}` 之外的 macro_app 片段定义**
   —— 那是股票系统的配置。
2. **后端只监听 127.0.0.1:8001，绝不能直接暴露公网。** 接口已有 Cookie 会话鉴权（v1.2.0 起），
   但仍应只经 Caddy 的子路径反代进入（同源，因此也没开 CORS，Cookie 无需 `SameSite=None`）。
3. **数据现在是"服务器 + 本机"双写。** 本机 `localStorage` 仍是读取源（离线优先），
   改动防抖 1.5 秒后推服务器。断网时一切照常可用，恢复后自动补推。
4. **附件内容按 sha256 寻址，相同文件只存一份。** 因此同一张图传两次不占双倍空间。
   原始文件名存在同名 `.meta` 文件里，下载时用来还原中文名。
5. **只支持 1 个 worker。** 整份文档用版本 CAS 做乐观锁，SQLite 也不适合多写者。
   要横向扩展，先把 `DATABASE_URL` 换成 PostgreSQL 再谈多进程。
6. AI 功能区仍需用户填自己的 API Key，Key 存各自浏览器，服务器不接触。
7. 资源路径与 `/kaoyan/` 前缀绑定。改到根路径或独立域名必须用新的 `--base` 重新构建。
8. 服务器无域名，443 用 Caddy 自签证书（`tls internal`），浏览器会提示不安全 —— 推荐用 http 80。
9. **访问地址必须带尾斜杠：`/kaoyan/`。** 少写斜杠会 308 跳到带斜杠的地址（已配置）。
   若哪天去掉这条跳转，`/kaoyan` 会掉进兜底的 `basic_auth`，弹出股票系统的密码框。

## 与原股票系统的关系

本次改动**未修改** `macro_app` 片段、`stock-web.service`、`stock-scheduler.service` 的任何内容，
仅在两个 site block 内各加了 `import kaoyan_api` 与 `redir /kaoyan /kaoyan/ 308`,
并在文件里新增 `(kaoyan_api)` 片段。

验证方式：`/` 仍应返回 401（basic_auth 正常拦截），股票系统访问方式与之前完全一致。

## 首次部署踩过的坑（已修，记录备查）

实际部署时遇到四个问题，都已修复并回写到代码/脚本，下次重新部署不会再出现：

### 1. 数据库只读（`attempt to write a readonly database`）

`install-api.sh` 用 `sudo` 执行 `alembic upgrade head`，建出的 `app.db` 属主是 `root`；
而服务以 `User=ubuntu` 运行，连 `PRAGMA journal_mode=WAL` 都执行不了，启动即 500。

修法：迁移改为以服务账号身份执行（`runuser -u ubuntu`），并在每次运行时
`chown -R ubuntu:ubuntu` 纠正 `data/` 与 `.venv` 的属主。

> 判断方法：`ls -l server/data/app.db`，属主必须是 `ubuntu`。

### 2. Caddy 片段写法（`File to import not found: kaoyan_api`）

`import kaoyan_api` 引用的是**具名 snippet**，必须用括号定义：

```
(kaoyan_api) {
    handle /kaoyan-api/* { ... }
}
```

只写 `kaoyan_api { ... }`（无括号）的话，`import kaoyan_api` 会被当成外部文件路径去查找，
报 `File to import not found`，Caddy 拒绝加载。

### 3. `/kaoyan` 掉进股票系统的 basic_auth

`handle /kaoyan/*` 只匹配带尾斜杠的路径。手输 `http://IP/kaoyan` 时匹配不上，
请求一路落到兜底的 `handle { }`，弹股票系统的密码框 —— 看起来像"考研系统坏了"。

修法：在两个 site block 的 `handle /kaoyan/*` 之前各加一行 `redir /kaoyan /kaoyan/ 308`。

### 4. `python-multipart` 漏写进依赖清单

FastAPI 的 `UploadFile` 依赖它。缺失时**不是导入报错**，而是启动正常、
直到调用上传接口才抛 `RuntimeError` —— 属于部署时最容易漏的一类。

已补进 `server/requirements.txt`。

## 首次部署后的初始化（v1.1 及以前）

部署完成、服务器是空库（`version: 0`）。这时你的浏览器里还有旧数据，两种做法：

- **推荐**：打开应用 → 侧边栏「迁移到服务器」→ 开始迁移。会把本机数据和附件一起传上去。
- 直接打开应用也行：会自动把本机这份作为初始版本推上去（`push-init`）。

> 若服务器上已有数据（比如另一台设备先用了），首次打开会**以云端为准**覆盖本地。

## v1.2 升级：账号体系与数据隔离

本次**含数据库迁移**，必须按顺序做，否则服务起不来。

### 1. 先备份（数据、附件一起）

```bash
ssh ubuntu@124.221.222.190
sudo tar -czf /home/ubuntu/kaoyan-progress/backups/pre-v12-$(date +%Y%m%d%H%M).tar.gz \
  -C /home/ubuntu/kaoyan-progress/server data
```

### 2. 停服 → 迁移 → 起服

```bash
sudo systemctl stop kaoyan-api
cd /home/ubuntu/kaoyan-progress/server
sudo runuser -u ubuntu -- .venv/bin/python -m alembic upgrade head
sudo systemctl start kaoyan-api
sudo systemctl status kaoyan-api --no-pager
```

> **迁移必须用 `runuser -u ubuntu`**，不能用 `sudo python`。
> 后者建出的表属主是 root，服务（`User=ubuntu`）连写都写不了 —— 这就是坑 #1 的同一个原因。

升级后 DB 应为 **20 张表**（原 16 + `users`/`user_sessions`/`attachment_blobs`/`document_claims`，
其中原 16 张已含 `alembic_version`），`documents` 多出一列 `user_id`（老行为 `NULL`）。

自查：

```bash
sudo runuser -u ubuntu -- .venv/bin/python -c "
import sqlite3;c=sqlite3.connect('data/app.db')
print(c.execute(\"select count(*) from sqlite_master where type='table'\").fetchone()[0])"
# → 20
```

### 3. 建第一个账号

```bash
cd /home/ubuntu/kaoyan-progress/server
sudo runuser -u ubuntu -- .venv/bin/python -m app.cli create-user 你的邮箱@example.com
sudo runuser -u ubuntu -- .venv/bin/python -m app.cli list-users
```

也可以在浏览器里点「注册」（受 `ALLOW_REGISTER` 控制，默认开启）。建完号建议把
`ALLOW_REGISTER=False` 写进 `.env` 再重启，之后只能由 CLI 建号。

### 4. 认领旧数据

老数据的 `doc_key` 是 `'default'`、`user_id` 为 `NULL` —— 设计上谁都看不见，
避免"第一个注册的人自动继承上一个人的数据"这种静默错误。

用上面建的账号登录后，界面会出现「认领旧数据」入口，**点一次**即可把旧快照和孤立附件归到该账号。
认领是原子的：如果该账号已有数据，会拒绝（防止覆盖）。

### 5. `COOKIE_SECURE` 先别开

站点跑在 `http://124.221.222.190`。**纯 HTTP 下浏览器会静默丢弃带 `Secure` 的 Cookie**，
表现是"登录成功但立刻掉线"，且不会有任何报错。

```bash
grep COOKIE_SECURE /home/ubuntu/kaoyan-progress/server/.env   # 应为 False 或不写
```

等哪天配了 HTTPS（域名 + 证书），再改成 `True` 并重启。

### 6. 验收

```bash
# 未登录应 401（不再是 200）
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:8001/api/v1/sync
# → 401

# 登录拿到 Cookie 后应 200
curl -s -D- -o /dev/null -X POST http://127.0.0.1:8001/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"你的邮箱@example.com","password":"你的密码"}' | grep -i 'set-cookie'
# → set-cookie: kaoyan_sid=...; HttpOnly; Path=/; SameSite=lax
```
> 覆盖前应用会自动把本机数据存入 `study-progress-state-backup`，
> 万一盖错了可从「数据备份 → 从自动备份恢复」找回。