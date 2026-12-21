#!/bin/bash
# B1（2026-12-21）：Agent 独立数据库初始化（首次初始化数据卷时由 docker-entrypoint 执行）。
# 部署时以 zz-init-agent-db.sh 之名放入 db/init-sql/（zz- 前缀保证在 leomall.sql 之后）。
# 独立 schema leomall_agent + 最小权限账号，不与商城主库 leomall 混表：
#   - 只授 leomall_agent.* 的 DML + Alembic 所需 DDL（CREATE/ALTER/INDEX/DROP/REFERENCES）
#   - 不授 GRANT OPTION / SUPER / 跨库权限
# 已初始化过的数据卷不会执行本脚本：改用 sql/migration/20261221_agent_db.sql 手工执行。
set -euo pipefail

if [ -z "${MYSQL_AGENT_PASSWORD:-}" ]; then
  echo "MYSQL_AGENT_PASSWORD 未设置，拒绝以空口令初始化 Agent 账号" >&2
  exit 1
fi
if [ "${MYSQL_AGENT_PASSWORD}" = "123456" ]; then
  echo "MYSQL_AGENT_PASSWORD 不能使用开发默认值 123456" >&2
  exit 1
fi

mysql -uroot -p"${MYSQL_ROOT_PASSWORD}" <<-EOSQL
	CREATE DATABASE IF NOT EXISTS leomall_agent
	  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
	CREATE USER IF NOT EXISTS 'leomall_agent'@'%' IDENTIFIED BY '${MYSQL_AGENT_PASSWORD}';
	GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES
	  ON leomall_agent.* TO 'leomall_agent'@'%';
	FLUSH PRIVILEGES;
EOSQL
echo "Agent 独立库 leomall_agent 与最小权限账号已初始化"