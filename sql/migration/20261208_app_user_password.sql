-- =====================================================================
-- B3（2026-12-08 生产评审）：应用账号弱口令整改（已初始化过的数据卷）
-- 新装环境无需执行本脚本：db/init-app-user.sh 会在首次初始化时
-- 用 .env 的 MYSQL_APP_PASSWORD 自动覆盖开发默认口令。
-- 已运行的库（口令仍是 123456）由 root 手工执行：
--   1. 把下面 <强口令> 换成 .env 里 MYSQL_APP_PASSWORD 的值（避免单引号/反斜杠）；
--   2. root 执行本脚本；
--   3. 重启 backend 容器使新口令生效（compose 已从 .env 注入）。
-- =====================================================================

ALTER USER 'leomall'@'%' IDENTIFIED BY '<强口令>';
FLUSH PRIVILEGES;

-- 复核账号与来源主机（G1 后续项：条件允许时把 '%' 收紧为容器网段，
-- 例如 'leomall'@'172.%'；改动前确认 compose 网络网段，避免锁死应用连接）：
SELECT user, host FROM mysql.user WHERE user = 'leomall';