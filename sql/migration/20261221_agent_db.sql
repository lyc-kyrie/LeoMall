-- =====================================================================
-- B1（2026-12-21）：Agent 独立数据库（已初始化过的数据卷）
-- 新装环境无需执行本脚本：db/init-agent-db.sh（部署名 zz-init-agent-db.sh）
-- 会在首次初始化时用 .env 的 MYSQL_AGENT_PASSWORD 自动建库建账号。
-- 已运行的库由 root 手工执行：
--   1. 把下面 <强口令> 换成 .env 里 MYSQL_AGENT_PASSWORD 的值（避免单引号/反斜杠）；
--   2. root 执行本脚本；
--   3. 在 agent 容器内执行 alembic upgrade head 建表（DB_BOOTSTRAP=0 不自动建表）；
--   4. 重启 agent / agent-worker 容器使 DATABASE_URL 生效。
-- 权限口径：独立 schema + 最小权限（DML + Alembic DDL），不碰商城主库 leomall。
-- =====================================================================

CREATE DATABASE IF NOT EXISTS leomall_agent
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE USER IF NOT EXISTS 'leomall_agent'@'%' IDENTIFIED BY '<强口令>';

GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES
  ON leomall_agent.* TO 'leomall_agent'@'%';

FLUSH PRIVILEGES;

-- 复核：账号只应持有 leomall_agent.* 的上述权限
SHOW GRANTS FOR 'leomall_agent'@'%';