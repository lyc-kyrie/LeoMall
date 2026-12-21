#!/usr/bin/env bash
# B2：商品快照导出 cron 包装（宿主机无 mysql CLI，经 docker exec 借用容器内客户端）
# crontab: */5 * * * * /opt/leomall/util/export-catalog.sh >> /opt/leomall/agent-data/export.log 2>&1
set -euo pipefail
cd /opt/leomall

# 从 .env 取应用账号口令（只读 SELECT 足够）
APP_PW=$(grep '^MYSQL_APP_PASSWORD=' .env | cut -d= -f2)

export LEOMALL_MYSQL_BIN=/opt/leomall/util/mysql-cli.sh
export LEOMALL_MYSQL_HOST=127.0.0.1   # 容器内回环即 mysqld
export LEOMALL_MYSQL_PORT=3306
export LEOMALL_MYSQL_USER=leomall
export LEOMALL_MYSQL_PASSWORD="$APP_PW"
export LEOMALL_MYSQL_DB=leomall
export LEOMALL_CATALOG_PATH=/opt/leomall/agent-data/leomall_catalog.json

# 脚本自带原子写（tmp+replace）与空结果保护；python3 标准库零依赖
exec /usr/bin/python3 /opt/leomall/agent/scripts/export_leomall_catalog.py