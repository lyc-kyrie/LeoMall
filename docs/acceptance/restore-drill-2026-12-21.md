# 首次备份恢复演练记录（2026-12-21）

> 企业级实施方案 C4 / B6 验收项「备份恢复演练」的首次执行记录。
> 本次在**开发机本地隔离实例**完成机制验证；服务器侧用真实备份复跑为上线前必做项（见文末待办）。
> 复现脚本：`deploy/cloud/util/restore-drill.ps1`（pwsh 7 + Docker Desktop）。

## 环境

| 项 | 值 |
|---|---|
| 宿主机 | Windows 11 + Docker Desktop（WSL2 后端，Server 29.8.0） |
| 镜像 | `mysql:8.0`（本地 8.0.46），与 compose 生产镜像同族 |
| 数据集 | 生产初始化 SQL `deploy/cloud/package/db/init-sql/leomall.sql`（2,076,580 字节，schema+表结构+演示数据，含秒杀/对账表） |
| 隔离方式 | 两个一次性容器 `leomall-drill-src` / `leomall-drill-dst`，**无端口映射**、一次性 root 口令，演练后强制销毁；不触碰任何既有容器 |

## 步骤（对齐 `deploy/cloud/backup.sh`）

1. 源实例导入生产初始化 SQL（39 张表）。
2. `mysqldump --single-transaction --routines --triggers --events --databases leomall | gzip`（与 backup.sh 第 1 步完全同参）。
3. 双校验：`gzip -t` 完整性 + 尾部 `Dump completed` 标记（backup.sh 第 2 步同款）。
4. 目标空实例 `gunzip -c | mysql` 恢复，计时。
5. 比对：表清单一致 + **逐表精确 `COUNT(*)`**（不用 information_schema 估算值）+ 金额抽样聚合。

## 结果

| 指标 | 值 | 判定 |
|---|---|---|
| 表数 | 源 39 / 目标 39，清单一致 | ✅ |
| 逐表行数 | 39 表全部一致，**差异 0** | ✅ |
| 抽样：商品 | 239 行，`SUM(retail_price)=99828.10`，两侧一致 | ✅ |
| 抽样：优惠券 | 2 行，`SUM(discount)=15.00`，两侧一致 | ✅ |
| 抽样：订单 | 0 行（初始化无订单），两侧一致 | ✅ |
| 备份体积 | 402,090 bytes（gzip 后） | — |
| 导出+校验耗时 | 0.7s | — |
| **恢复耗时（RTO 主体）** | **1.2s** | ✅ 远低于 RTO ≤ 1h 目标 |
| 全流程（含两实例初始化） | 35.1s | — |

**结论**：backup.sh 的导出参数与双校验机制有效，备份可完整恢复、钱货账数据零丢失。
本地小数据集 + NVMe 下恢复秒级；生产 RTO 的主要开销在实例准备与备份传输，不在 SQL 回放，
1h 目标余量充足。**服务器首次真实备份后须用同脚本思路复跑一次并记录生产数据量级下的耗时。**

## 演练中发现的坑（已固化进脚本）

- `mysqladmin ping` 在**鉴权失败时也返回 0**（服务存活即 alive），会在 MySQL entrypoint
  初始化阶段提前放行导致 `Access denied`。探活必须用真实鉴权查询 `SELECT 1`。

## 服务器侧待办（上线前必做，依赖服务器访问）

> **2026-12-21 当日已执行完毕**（SSH 直连），详见 `server-ops-2026-12-21.md`：
> cron 已装、首备份成功、真实备份隔离恢复复跑通过（3s，39 表零差异）、
> 告警测试已投递（**用户已确认收件**）、另完成 MySQL 重启演练与 my.cnf 权限修复。
> rclone 异地副本：**用户决策不做**（2026-12-21），备份维持本机单副本，风险记入实施方案风险登记。

| # | 事项 | 命令/入口 | 状态 |
|---|---|---|---|
| 1 | 备份 cron 安装 | `crontab -e`：`30 2 * * * /opt/leomall/backup.sh >> /opt/leomall/backups/backup.log 2>&1`（README 第 6 节） | ✅ 2026-12-21 |
| 2 | rclone 异地副本 | ~~安装配置 rclone → `.env` 设 `BACKUP_REMOTE`~~ | 用户决策不做（2026-12-21），对外运营前复评 |
| 3 | 告警送达演练 | 服务器写入 `observability/secrets/smtp_auth_password` → `docker compose --profile observability up -d alertmanager` → 手工 POST `/api/v2/alerts`（backup.sh `alert_fail` 同款报文）→ 163 邮箱 ≤5min 收到 + resolved 通知 | ✅ 2026-12-21 用户确认收件 |
| 4 | 真实备份恢复复跑 | 取最新 `backups/leomall-*.sql.gz` 在隔离实例恢复，逐表比对 + RTO 计时，记录归档本目录 | ✅ 2026-12-21（3s，零差异） |
| 5 | 月度例行 | 每月恢复演练 + Kafka/Redis/MySQL 故障演练（方案 C4 表） | 常态化（MySQL 重启演练已首次完成） |