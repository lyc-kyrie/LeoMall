#!/usr/bin/env bash
# =====================================================================
# B6（2026-12-08 生产评审）：MySQL 定时备份脚本（宿主机执行）
# 功能：mysqldump（--single-transaction 一致性快照）→ gzip → 完整性校验
#       → 保留期轮转 → 可选异地复制 → 失败直推 Alertmanager。
#
# 安装（服务器上，/opt/leomall 为部署目录）：
#   chmod +x /opt/leomall/backup.sh
#   crontab -e 追加：
#     30 2 * * * /opt/leomall/backup.sh >> /opt/leomall/backups/backup.log 2>&1
#
# 可选环境变量（也可写在 .env）：
#   BACKUP_DIR        备份目录，默认 <部署目录>/backups
#   RETAIN_DAYS       本地保留天数，默认 14
#   BACKUP_REMOTE     rclone 远端（如 oss:leomall-backups），留空=仅本地。
#                     需先安装并配置 rclone；异地副本是 B6 验收项。
#   ALERTMANAGER_URL  失败告警推送地址，默认 http://127.0.0.1:9093
#                     （compose observability profile 已把 9093 绑到宿主机回环）
#
# 恢复演练（每月一次，B6 验收项）：
#   gunzip -c backups/leomall-<时间戳>.sql.gz | \
#     docker exec -i leomall-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD"'
#   注意：演练请在隔离实例上做，勿直接覆盖生产库。
# =====================================================================
set -euo pipefail

BASE_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck disable=SC1091
set -a; source "$BASE_DIR/.env"; set +a

BACKUP_DIR="${BACKUP_DIR:-$BASE_DIR/backups}"
RETAIN_DAYS="${RETAIN_DAYS:-14}"
ALERTMANAGER_URL="${ALERTMANAGER_URL:-http://127.0.0.1:9093}"
STAMP="$(date +%Y%m%d-%H%M%S)"
FILE="$BACKUP_DIR/leomall-$STAMP.sql.gz"
mkdir -p "$BACKUP_DIR"

alert_fail() {
  local msg="$1"
  echo "[BACKUP-FAIL] $msg" >&2
  # 直推 Alertmanager（不依赖 Prometheus 指标链路）；推送失败不影响退出码语义
  curl -sS -m 10 -X POST "$ALERTMANAGER_URL/api/v2/alerts" \
    -H 'Content-Type: application/json' \
    -d "[{\"labels\":{\"alertname\":\"LeomallBackupFailed\",\"severity\":\"critical\",\"instance\":\"$(hostname)\"},\"annotations\":{\"summary\":\"LeoMall 数据库备份失败\",\"description\":\"$msg\"}}]" \
    >/dev/null 2>&1 || echo "[BACKUP-FAIL] Alertmanager 推送也失败，请检查告警链路" >&2
  exit 1
}

# 1. 一致性导出（root 口令经容器内环境变量传递，不落命令行参数）
docker exec leomall-mysql sh -c \
  'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers --events --databases leomall' \
  | gzip > "$FILE" || alert_fail "mysqldump 导出失败（$STAMP）"

# 2. 校验：gzip 完整性 + dump 完成标记（防半截文件）
gzip -t "$FILE" || alert_fail "gzip 完整性校验失败：$FILE"
zcat "$FILE" | tail -n 5 | grep -q 'Dump completed' \
  || alert_fail "缺少 Dump completed 标记，疑似截断：$FILE"

# 3. 本地保留期轮转
find "$BACKUP_DIR" -name 'leomall-*.sql.gz' -mtime +"$RETAIN_DAYS" -delete

# 4. 可选异地复制（B6：异地副本；配置 rclone 后生效）
if [ -n "${BACKUP_REMOTE:-}" ]; then
  rclone copy "$FILE" "$BACKUP_REMOTE" || alert_fail "异地复制失败：$FILE -> $BACKUP_REMOTE"
fi

# 5. 成功指标（textfile 格式；将来接 node_exporter textfile collector 即可进 Prometheus，
#    可加告警：time() - leomall_backup_last_success_timestamp_seconds > 93600）
printf 'leomall_backup_last_success_timestamp_seconds %s\nleomall_backup_last_size_bytes %s\n' \
  "$(date +%s)" "$(stat -c%s "$FILE")" > "$BACKUP_DIR/backup_metrics.prom"

echo "[BACKUP-OK] $FILE ($(stat -c%s "$FILE") bytes)"