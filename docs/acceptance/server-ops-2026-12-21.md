# 服务器运维执行记录（2026-12-21，方案第二周 C4/B3-1/A3）

> 执行方式：开发机 SSH（`leomall-ecs`，root）直连阿里云 ECS（118.31.248.60）。
> 操作前服务器状态：9 容器 Up 3 days（mysql/backend/redis/kafka/nginx/grafana/prometheus/alertmanager/agent）。

## 1. TLS 收尾核对（B3-1）——已部署，验证通过

| 检查项 | 结果 |
|---|---|
| `.env` | `NGINX_CONF=leomall-tls.conf`、`PUBLIC_BASE_URL=https://118.31.248.60`（已切换） |
| HTTP :80 | `301 Moved Permanently` → HTTPS ✅ |
| HTTPS :443 | `HTTP/2 200` ✅ |
| 证书 SAN | `IP Address:118.31.248.60` ✅ |
| 证书有效期 | 2026-12-20 ~ **2026-12-27（7 天短有效期）** |
| 自动续期 | acme.sh cron `17 */6 * * *` 已装；证书文件 12-21 00:17 刚续过 ✅ |

**注意**：当前证书为 7 天短有效期，依赖 acme.sh 每 6 小时巡检续期。建议把
`leomall_backup_last_success` 同款监控思路加一条证书到期告警（Prometheus blackbox
`probe_ssl_earliest_cert_expiry`，阈值 <3 天告警），防止续期静默失败。

## 2. 备份 cron + 首次备份（C4）——完成

- crontab 追加：`30 2 * * * /opt/leomall/backup.sh >> /opt/leomall/backups/backup.log 2>&1`（保留原 acme.sh 条目）。
- 手工首跑：`[BACKUP-OK] /opt/leomall/backups/leomall-20261221-103842.sql.gz`（402,656 bytes），gzip 双校验通过。

## 3. openId 壳账号清洗（A3）——执行，0 行受影响

- 先有全量备份（上一步），再执行 `sql/migration/20261208_openid_shell_password_reset.sql`。
- 预检 0 行、清洗影响 0 行、复核 `remaining_plaintext=0`：**生产库不存在存量明文密码壳账号**
  （微信登录未在生产启用过），迁移幂等执行完毕，微信登录路径不受影响。

## 4. 告警送达演练（C4）——闭环（用户已确认收件）

- 手工 POST `LeomallDrillTest`（critical）到 Alertmanager `/api/v2/alerts`：接收成功，
  告警 active、路由到 `email` 接收器（163 邮箱），alertmanager 日志无错误。
- 告警 5 分钟后自动 resolved（10:44 本地），会再发一封 resolved 通知。
- **2026-12-21 用户确认已收到演练邮件，告警送达链路闭环。**

## 5. my.cnf 权限修复 + MySQL 重启演练（C4）——通过

- 发现：`db/conf.d/my.cnf` 为 world-writable（666），MySQL 告警并**忽略该调优文件**。已 `chmod 644`。
- 重启演练：`docker restart leomall-mysql` → **9s 恢复 healthy**；
  `innodb_buffer_pool_size=536870912`（512M 调优生效）。
- backend 在重启窗口出现预期内的瞬时连接异常（EOFException），Druid 自动重连后
  `https://…/leomall/wx/index/index` 返回 `errno:0`，业务恢复 ✅，无脏单。

## 6. 真实备份隔离恢复复跑（C4）——通过

| 指标 | 值 |
|---|---|
| 备份 | `leomall-20261221-103842.sql.gz`（402,656 bytes） |
| 恢复耗时 | **3s**（隔离容器 `leomall-restore-drill`，无端口映射，演练后销毁） |
| 表清单 | 生产 39 / 恢复 39，一致 |
| 逐表行数 | **差异 0** |

## 7. 遗留项

| 项 | 状态 | 说明 |
|---|---|---|
| rclone 异地副本 | **用户决策不做**（2026-12-21） | 无需对象存储凭据；备份维持服务器本机单副本，风险已记入实施方案风险登记（对外正式运营前复评） |
| 告警邮件收件确认 | **已闭环** | 用户 2026-12-21 确认收到 |
| 证书到期告警 | 建议项 | 见第 1 节，7 天短证书建议加 blackbox 监控 |