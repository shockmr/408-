#!/usr/bin/env bash
# 后端部署脚本：在服务器上执行，把 server/ 装好并交给 systemd 托管。
#
# 用法（在服务器上）：
#   sudo bash deploy/install-api.sh
#
# 幂等：重复执行只会更新代码、重装依赖、重启服务，不会动已有数据库和附件。
set -euo pipefail

APP_DIR=/home/ubuntu/kaoyan-progress/server
VENV="$APP_DIR/.venv"
ENV_FILE=/etc/kaoyan-api.env
SERVICE=kaoyan-api
# 服务以这个账号运行。迁移必须以同一账号执行，否则 root 写出的
# app.db 属主是 root，服务进程连 WAL 模式都开不了（readonly database）。
RUN_USER=ubuntu
RUN_GROUP=ubuntu

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m!! %s\033[0m\n' "$*" >&2; exit 1; }

[ -d "$APP_DIR" ] || die "找不到 $APP_DIR，请先把 server/ 上传到该目录"

say "检查 Python 与 venv 支持"
command -v python3 >/dev/null || die "缺少 python3"
python3 -m venv --help >/dev/null 2>&1 || die "缺少 python3-venv（apt install python3-venv）"

if [ ! -x "$VENV/bin/python" ]; then
  say "创建虚拟环境"
  python3 -m venv "$VENV"
fi

say "安装依赖"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"
# venv 由 root 建，属主归服务账号，后续 ubuntu 自己跑 pip 或 alembic 才不会 Permission denied
chown -R "$RUN_USER:$RUN_GROUP" "$VENV"

say "写入环境变量 $ENV_FILE"
if [ ! -f "$ENV_FILE" ]; then
  cat > "$ENV_FILE" <<'EOF'
# 生产环境：关掉自动建表/自动灌种子，改由 alembic 接管
ENV=prod
DATABASE_URL=sqlite:////home/ubuntu/kaoyan-progress/server/data/app.db
FILES_DIR=/home/ubuntu/kaoyan-progress/server/data/files
SQL_ECHO=false
# 前端与后端同源（都经 Caddy 80 端口），不需要跨域
CORS_ORIGINS=
API_PREFIX=/api/v1
EOF
  chmod 640 "$ENV_FILE"
  say "已创建（如需改数据库，编辑此文件后 systemctl restart $SERVICE）"
else
  say "已存在，保持不动"
fi

say "数据库迁移"
mkdir -p "$APP_DIR/data" "$APP_DIR/data/files"
# 目录与已有数据库都归服务账号所有。脚本可能被 root 反复执行，
# 中途换过账号或从备份恢复过的话属主会乱，这里每次都纠正一次（幂等）。
chown -R "$RUN_USER:$RUN_GROUP" "$APP_DIR/data"
# 必须用与 systemd 相同的环境变量跑迁移，否则 DATABASE_URL 会落到默认的 dev 路径；
# 也必须以服务账号身份执行，否则建出的 app.db 服务进程写不进去。
runuser -u "$RUN_USER" -- env \
  $(grep -v '^\s*#' "$ENV_FILE" | grep -v '^\s*$' | xargs) \
  bash -c "cd '$APP_DIR' && '$VENV/bin/python' -m alembic upgrade head"

say "安装 systemd 单元"
install -m 644 "$APP_DIR/../deploy/kaoyan-api.service" /etc/systemd/system/$SERVICE.service
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null

say "启动 / 重启服务"
systemctl restart "$SERVICE"

say "等待就绪"
for i in $(seq 1 30); do
  if curl -fsS --noproxy '*' http://127.0.0.1:8001/api/v1/health >/dev/null 2>&1; then
    say "后端已就绪"
    break
  fi
  [ "$i" = 30 ] && die "30 秒内未起来，看 journalctl -u $SERVICE -n 50"
  sleep 1
done

curl -fsS --noproxy '*' http://127.0.0.1:8001/api/v1/health; echo

say "完成。Caddy 片段需要手动 import（见 deploy/caddy-kaoyan-api.conf）"
echo "    sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile"
echo "    sudo systemctl reload caddy"