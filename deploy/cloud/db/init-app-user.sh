#!/bin/bash
# B3（2026-12-08 生产评审）：应用账号口令收口。
# leomall.sql（schema+table+data 合并文件）里的 create user 口令是开发默认值 123456；
# 本脚本在初始化 SQL 之后执行（zz- 前保证字母序靠后），用 .env 注入的
# MYSQL_APP_PASSWORD 覆盖之，使「SQL 模板口令」与「应用连接口令」解耦。
# 注意：仅在数据卷首次初始化时执行；已初始化的库改口令请用
# sql/migration/20261208_app_user_password.sql 手工 ALTER USER。
set -euo pipefail

if [ -z "${MYSQL_APP_PASSWORD:-}" ]; then
  echo "MYSQL_APP_PASSWORD 未设置，拒绝以默认口令初始化应用账号" >&2
  exit 1
fi
if [ "${MYSQL_APP_PASSWORD}" = "123456" ]; then
  echo "MYSQL_APP_PASSWORD 不能使用开发默认值 123456" >&2
  exit 1
fi

mysql -uroot -p"${MYSQL_ROOT_PASSWORD}" <<-EOSQL
	ALTER USER 'leomall'@'%' IDENTIFIED BY '${MYSQL_APP_PASSWORD}';
	FLUSH PRIVILEGES;
EOSQL
echo "应用账号 leomall 口令已按 MYSQL_APP_PASSWORD 设置"