# LeoMall 企业级实施解决方案（2026-12-21）

> 文档性质：**实施方案**。所有现状结论均基于对本仓库源码的逐文件阅读核实，关键事实附 `文件:行号` 定位；与既有文档（`AUDIT.md`、`SECKILL-INTEGRATION-PLAN.md`、`PRODUCTION-READINESS-REVIEW-2026-12-08.md`、`PHASE2D-2E-CHECKLIST.md`）的差异之处已显式标注。
>
> 目标：回答「如何让项目贴近企业真实场景」，并把答案落成**可执行、可验收、有排期**的工作项。三条主线对应用户提出的三个维度：
> - **工作流 A（需求分析）**：真实交易闭环 + 资金对账 + 数据合规 + SLO 量化
> - **工作流 B（方案选型）**：Agent 数据面演进 + 快照自动同步 + 高可用与发布规范 + 认证演进 + ADR
> - **工作流 C（测试验证）**：资损回归自动化 + CI 门禁 + 容量压测 + 故障演练 + 安全测试

---

## 0. 源码核实基线（先读码，后结论）

### 0.1 本轮实际阅读过的源码清单

| 层 | 文件 |
|---|---|
| 订单/支付 | `server/leomall-wx-api/.../service/WxOrderService.java`（全文 1185 行）、`task/OrderUnpaidTask.java`、`task/TaskStartupRunner.java`、`admin/task/OrderJob.java`、`admin/service/AdminOrderService.java`（退款段）、`admin/web/AdminAftersaleController.java`（退款段） |
| 秒杀链路 | `core/resources/lua/seckill-claim.lua`、`core/ratelimit/FixedWindowRateLimiter.java`、`wx/config/SeckillAccessInterceptor.java`、`wx/web/WxSeckillController.java`、`wx/service/SeckillClaimService.java`、`wx/service/SeckillReconciliationService.java`、`wx/mq/SeckillClaimProducer.java`、`SeckillClaimConsumer.java`、`SeckillClaimDltConsumer.java`、`wx/task/SeckillReconciliationTask.java`、`SeckillFlowArchiveTask.java` |
| 安全/认证 | `admin/security/SecurityConfig.java`、`wx/util/JwtHelper.java`、`core/util/IpUtil.java`、`core/state/StateStore.java`、`h5/src/utils/local-storage.js` |
| 配置/部署 | `core/resources/application-core.yml`、`server/pom.xml`、`deploy/cloud/docker-compose.yml`、`nginx/leomall.conf`、`nginx/leomall-tls.conf`、`nginx/leomall-shared.conf`、`backup.sh`、`observability/alertmanager.yml` |
| 测试/CI | `.github/workflows/main.yml`、`leomall-test/.../AbstractIntegrationTest.java`、surefire/failsafe 配置、`jmeter/README.md` 及压测资产清单 |
| Agent | `agent/app/infrastructure/settings.py`、`persistence/sql/repositories.py`、`persistence/leomall_catalog.py`、`presentation/server.py`（lifespan 段）、`scripts/export_leomall_catalog.py`、`agent/pyproject.toml` |
| SQL | `sql/migration/20261130_seckill.sql` 及 migration 目录清单 |

### 0.2 已核实「做到位」的企业级实践（保留，不再列为风险）

| # | 事实 | 源码证据 |
|---|---|---|
| V1 | 下单幂等：同用户同请求体 MD5 SETNX 10s，事务回滚自动释放占位 | `WxOrderService.java:278-292` |
| V2 | 购物车归属校验 + 下单复核现价/在售状态 | `WxOrderService.java:364-371, 375-388` |
| V3 | 券原子核销：条件更新（归属+可用），影响行数 0 回滚整单，冲突单独打点 | `WxOrderService.java:503-510` |
| V4 | 支付回调：验签（`parseOrderNotifyResult`）→ 已支付幂等返回 → 金额 `compareTo` → 乐观锁更新 → 短信 `@Async` | `WxOrderService.java:845, 876-893, 929-930` |
| V5 | 秒杀全链路：Lua 原子预扣（KEYS 显式+hash tag、限领 Hash、TTL 跟随）→ 幂等生产（acks=all + enable.idempotence）→ 投递失败 `whenComplete` 回滚 → 手动 ACK + 双重幂等 + 唯一索引兜底 → DLT 永远 ACK → 30s 对账（分布式锁 25s）→ 归档任务（锁 10min） | `seckill-claim.lua`、`application-core.yml:16-37`、`SeckillClaimProducer.java:34-48`、`SeckillClaimConsumer.java:36-65`、`SeckillClaimService.java:54-117`、`SeckillClaimDltConsumer.java:39-74`、`SeckillReconciliationTask.java:34-37`、`SeckillFlowArchiveTask.java:63-66` |
| V6 | 固定窗口限流独立组件（仅首次设 TTL，窗口不顺延），IP/用户双维度 | `FixedWindowRateLimiter.java:12-17`、`SeckillAccessInterceptor.java:49-64` |
| V7 | 未支付订单三重保障：内存 DelayQueue + 启动重挂 + **每 10 分钟 DB 扫描兜底**（乐观锁互斥幂等） | `TaskService.java:14`、`TaskStartupRunner.java:27-42`、`OrderJob.java:46-84` |
| V8 | 导购聊天异步化：专用有界池 16 线程+64 队列+AbortPolicy，MDC 透传，Tomcat 线程即时释放 | `AgentAsyncConfig.java:39-63` |
| V9 | JWT 密钥外置、<32 字符拒启；管理端 Security 6 + 方法级鉴权；CSRF 关闭有书面理由（SameSite=Lax + CORS 默认拒绝 + JSON body） | `JwtHelper.java:36-42`、`SecurityConfig.java:24-26, 35` |
| V10 | 商品创建/编辑/删除审计落 `leomall_log`（H2 已修） | `AdminGoodsService.java:222, 242, 305` |
| V11 | TLS 入口已就绪：`leomall-tls.conf` 443 ssl + http2 + 80→301 + ACME 验证路径；HSTS 已加；CSP 已加（2026-12-21 由 Report-Only 切 enforce，见 B4-2，server 级+静态 location 级） | `leomall-tls.conf:36-68`、`leomall-shared.conf:21,27,109-110` |
| V12 | 告警送达已配置真实出口：Alertmanager → 163 邮箱 SMTP（授权码走 `auth_password_file`，不入库）；critical 1h 重复提醒；实例宕机抑制规则 | `observability/alertmanager.yml:14-51`、`docker-compose.yml:220-237` |
| V13 | 备份脚本完整：`--single-transaction` 一致性导出 → gzip 完整性 + `Dump completed` 双校验 → 保留期轮转 → 可选 rclone 异地 → 失败直推 Alertmanager → textfile 成功指标 | `deploy/cloud/backup.sh:49-72` |
| V14 | compose 凭据收口：`MYSQL_ROOT_PASSWORD`/`MYSQL_APP_PASSWORD`/`LEOMALL_JWT_SECRET`/`LEOMALL_REDIS_PASSWORD` 均 `:?` 必填；Redis 强制 requirepass；SWAGGER_ENABLED 默认 false；MySQL 3306 仅绑回环 | `docker-compose.yml:31-34, 62-64, 245-248, 24-25` |
| V15 | Agent 快照**热加载已实现**：300s 周期 reload + sha256 版本指纹，版本变化才增量同步向量索引；快照为空保留旧目录；启动自检无 token 拒绝非回环绑定 | `server.py:435-440, 448-467`、`leomall_catalog.py:76-100` |
| V16 | Agent 引擎**已支持服务型数据库**：非 SQLite 走 `pool_pre_ping/pool_recycle/pool_size`；SQLite 开 WAL + busy_timeout=5000 缓解双进程锁 | `repositories.py:56-82` |
| V17 | 测试分层：surefire 排除 22 个环境依赖遗留测试 + `excludedGroups=integration`；`-Pintegration` failsafe 跑 Testcontainers；基类挂载真实 `sql/leomall_table.sql` 建表 | `server/pom.xml:262-289, 221-246`、`AbstractIntegrationTest.java:30-71` |
| V18 | CI 四 job 真实生效：backend `mvn verify` / admin+h5 build / agent `uv sync --frozen` + compileall + pytest / gitleaks 增量扫描 | `.github/workflows/main.yml:17-87` |
| V19 | 秒杀 7 场景压测验收通过（2026-12-01）：不超卖 100/1000、限领精确、限流精确命中、停 Kafka 30s 回滚、重复消费幂等、对账 27s 补单 | `jmeter/README.md:76-80`、`SECKILL-INTEGRATION-PLAN.md:651-676` |

### 0.3 本轮读码**新发现**的问题（既有评审文档未记录，均已核实到行）

| # | 问题 | 源码证据 | 影响 |
|---|---|---|---|
| N1 | 元转分用 `multiply(100).intValue()`：`intValue()` 是**截断**不是四舍五入，且超过 int 范围会溢出。价格若出现 >2 位小数（如团购折扣计算结果）会少收钱 | `WxOrderService.java:742, 808` | 真实支付接入后即为资损点 |
| N2 | `h5pay` 捕获异常后仅打日志，仍 `return ResponseUtil.ok(result)`（result=null）——前端拿到 ok+空数据，**静默失败** | `WxOrderService.java:814-818` | 用户以为下单成功，实际无支付会话 |
| N3 | `prepay` 真实支付分支末尾对**未做任何修改**的 order 调 `updateWithOptimisticLocker`，失败返回「数据已失效」——无意义更新且可能误报 | `WxOrderService.java:752-754` | 并发下误拒正常支付 |
| N4 | Agent 切 MySQL 的**真实缺口**比 D1 文档描述更具体：`pyproject.toml` 只有 `aiosqlite`，**没有任何 MySQL 异步驱动**（aiomysql/asyncmy）；compose 的 agent/agent-worker 环境段**没有注入 `DATABASE_URL`**。引擎代码已就绪，缺依赖与接线 | `agent/pyproject.toml:10,17`、`docker-compose.yml:128-146, 304-316`、`settings.py:178-182` | 现在设 `DATABASE_URL=mysql+...` 会直接 ImportError |
| N5 | `SeckillAccessInterceptor.getClientIp` **无条件信任 X-Forwarded-For 首段**，绕过了 `IpUtil` 已修复的可信代理边界（P2-4）——攻击者伪造 XFF 即可让 IP 维度限流形同虚设（每请求换一个假 IP）。注意：jmeter S1/S2 正是依赖此行为模拟多 IP，修复时压测脚本要同步改为注入 `X-Real-IP` | `SeckillAccessInterceptor.java:77-89` vs `IpUtil.java:21-36` | 秒杀 IP 限流可被绕过 |
| N6 | 对账退避公式 `base*(2^retry-1)` 在 retry=0 时为 0 → burst 期间把尚在消费途中的流水立即重投（压测已观察到 100 条冗余 REDRIVE，代码确认未修） | `SeckillReconciliationService.java:156` | 冗余 Kafka 流量，消费端幂等兜底但浪费 |
| N7 | `payNotify` 的团购推进逻辑（895-923 行）与 `completePayment`（586-612 行）**重复实现**，两处独立演化易分叉 | `WxOrderService.java:586-612, 895-923` | 维护性风险 |
| N8 | `bootstrap_schema` 用 `create_all` + 手写轻量迁移，代码注释自认「生产环境应改用 Alembic」；Alembic 未引入 | `repositories.py:85-101` |  schema 演进不可追溯 |

### 0.4 与 12-08 评审相比的进展（避免按旧文档重复立项）

- **B2（TLS）**：已从「443 注释模板」推进到「独立 `leomall-tls.conf` 就绪 + HSTS + CSP Report-Only」，剩余动作是**服务器上部署证书并切换 `NGINX_CONF=leomall-tls.conf`**（`docker-compose.yml:165` 已支持选择）。
- **B6（告警送达）**：Alertmanager 已从占位 webhook 改为真实 163 邮件配置；剩余动作是服务器上写授权码文件 + **送达演练**。
- **D2（快照）**：热加载+版本比对+索引增量同步**已实现**（V15），剩余缺口只有「**导出自动化**」——`export_leomall_catalog.py` 仍是手动离线脚本（脚本头注释自述，`leomall_catalog.py:4-11`）。
- **D1（Agent 数据面）**：引擎层已就绪（V16），缺口收敛为 N4 的「驱动依赖 + compose 接线 + Alembic」。
- **H1/H2/H3/H5/B3/M2**：均已落地（V10/V14、`AdminOrderService.java:124-127` MOCK 退款、`WxOrderService.java:929` 异步短信、prometheus 抓 agent）。

---

## 1. 工作流 A：需求分析线 —— 真实交易闭环与合规

### A1 真实支付接入（最高优先，依赖外部凭据）

**现状**：`pay-mock` 演示模式（yml 默认 false，compose 默认 true，`application-core.yml:76` / `docker-compose.yml:77`）；商户五项已 env 化但全是演示默认值（`application-core.yml:74-82`）；支付走微信 **v2 XML/MD5**（`weixin-java-pay 4.6.0`，`server/pom.xml:108-111`）。

**实施步骤**：

1. **配置守门（先于商户号申请，可立即做）**：新增 `PayConfigValidator`（仿 `JwtSecretInitializer` 的拒启模式）：当 `leomall.wx.pay-mock=false` 时校验——
   - `mch-id != 111111`、`mch-key != xxxxxx`、`key-path` 文件存在（退款证书）；
   - `notify-url` 必须 `https://` 且 host 非 localhost/127.0.0.1；
   - 任一不满足 → 抛 `IllegalStateException` 拒绝启动。
   落点：`leomall-core/.../config/`，与 `JwtSecretInitializer` 同包同风格。
2. **修复 N1/N2/N3（读码新发现，随本项一并落地）**：
   ```java
   // N1：元转分，精确且防溢出（替换 WxOrderService.java:742 与 :808 两处）
   int fee = order.getActualPrice()
           .movePointRight(2)                  // 等价 ×100，无浮点误差
           .setScale(0, RoundingMode.UNNECESSARY) // 出现 >2 位小数直接抛异常，拒绝静默截断
           .intValueExact();                   // 超 int 范围抛异常

   // N2：h5pay 失败显式报错（替换 :814-818 的吞异常）
   } catch (Exception e) {
       logger.error("H5 微信支付下单失败", e);
       return ResponseUtil.fail(ORDER_PAY_FAIL, "订单不能支付");
   }

   // N3：删除 prepay 中对未修改 order 的 updateWithOptimisticLocker（:752-754）
   ```
3. **v2 → v3 决策**：新商户号微信主推 v3（平台证书/自动回调验签）。`weixin-java-pay 4.6.0` 同时支持 v3；建议**新接直接 v3**（`WxPayService` 的 v3 配置 + `parseOrderNotifyV3Result`），若商户号仅开通 v2 则保留现链路。此决策写入 ADR-002（见 B5）。
4. **回调加固**：`payNotify` 增加 `result.getAppid()/getMchId()` 与本地配置一致性校验（防跨商户通知）；把 895-923 行团购推进抽到 `completePayment` 复用（修 N7），回调只保留「验签→幂等→金额→乐观锁→共用后置」。
5. **退款闭环**：真实退款需商户证书（`key-path`）；`AdminOrderService.refund` 与 `AdminAftersaleController.refund` 去掉 MOCK 分支后，补**退款结果回调/主动查询**（当前只有申请态流转，无退款到账确认）。
6. **验收（全链路）**：沙箱 → 1 分钱真实支付 → 回调验签/重复回调幂等/金额不符拒绝 → 发货 → 退款 → 退款到账查询。每一步留截图/日志证据归档 `docs/acceptance/`。

**前置依赖**：HTTPS 入口（B2 收尾，见 B3）、商户号与证书。**无商户号期间本项的代码侧（1/2/4）可先完成并进 CI。**

### A2 资金对账（新增能力，企业「钱货账一致」的最后一块）

**现状**：对账只覆盖秒杀「Redis 流水 ↔ 领券记录 ↔ 日志」（`SeckillReconciliationService.java`）；**支付渠道账单 ↔ 订单表**的资金对账不存在。MOCK 单靠 `payId` 前缀 `MOCK-` 区分（`WxOrderService.java:581`），已具备对账分拣基础。

**实施**：

1. 新表 `leomall_pay_reconciliation_log`（结构仿 `leomall_reconciliation_log`，`sql/migration/20261130_seckill.sql:26-41` 为模板）：
   ```sql
   CREATE TABLE IF NOT EXISTS `leomall_pay_reconciliation_log` (
     `id` bigint NOT NULL AUTO_INCREMENT,
     `bill_date` date NOT NULL COMMENT '账单日期',
     `order_sn` varchar(63) DEFAULT NULL,
     `pay_id` varchar(63) DEFAULT NULL COMMENT '渠道交易号，MOCK- 前缀为演示单',
     `channel_amount` decimal(10,2) DEFAULT NULL COMMENT '渠道账单金额',
     `order_amount` decimal(10,2) DEFAULT NULL COMMENT '订单实付',
     `diff_type` varchar(31) NOT NULL COMMENT 'MATCHED/CHANNEL_ONLY/ORDER_ONLY/AMOUNT_MISMATCH',
     `action` varchar(31) NOT NULL DEFAULT 'NONE' COMMENT 'NONE/ALERT/MANUAL',
     `detail` varchar(511) DEFAULT NULL,
     `add_time` datetime DEFAULT NULL,
     PRIMARY KEY (`id`),
     KEY `idx_date_diff` (`bill_date`,`diff_type`)
   ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='支付资金对账日志';
   ```
2. 每日任务（admin-api `task/`，仿 `OrderJob` 的 `@Scheduled` + 分布式锁模式）：拉取微信交易账单（v3 `tradebill`，v2 `downloadbill`）→ 与 `leomall_order`（`pay_id` 非 MOCK- 且 `order_status>=201`）逐笔比对 → 四类差异落表 → `CHANNEL_ONLY/AMOUNT_MISMATCH` 走 `AlertService`（已有 `[ALERT]` 结构化告警 → Prometheus 规则 → 163 邮件链路）。
3. **验收**：构造 1 笔金额不符 + 1 笔渠道有单本地无单，次日对账检出并收到告警邮件；MOCK 单全部被正确排除。

### A3 数据合规与存量治理（B5 收尾）

已有资产：`sql/migration/20261208_openid_shell_password_reset.sql`（openId 壳账号密码重置）、`20261208_demo_data_cleanup_TEMPLATE.sql`（默认全注释待决策）、CI gitleaks 增量扫描。

**实施**：
1. gitleaks **全历史**扫描（`gitleaks detect --log-opts="--all"`）→ 命中凭据全部轮换（wx/COS/DB 历史值）；输出报告归档。
2. 在目标库执行 openId 清洗迁移（先备份，`backup.sh` 已就绪）；验证微信登录不受影响、`/wx/auth/login` 密码登录对壳账号永假。
3. 演示数据决策会：238 条演示商品/演示用户/地址/评论（`sql/leomall_data.sql`，2MB）——**保留为内测演示数据 or 清库**，拍板后启用 TEMPLATE 对应段；决策记入风险登记。
4. 用户协议/隐私政策页内容核对（h5 已有 legal 页面构建产物），补个人信息收集清单与注销入口（`WxUserController` 现有能力核对后补缺）。

### A4 非功能需求量化（SLO 表，写进 README 与告警规则）

| 指标 | 目标 | 度量来源（已有底座） |
|---|---|---|
| 可用性 | 月度 99.9%（内测口径 99.5%） | Prometheus `LeomallBackendDown` + nginx JSON 访问日志 |
| 下单 p99 | ≤ 500ms（不含支付渠道） | actuator prometheus http server requests |
| 秒杀热路径 p50 | ≤ 50ms（实测 13ms，留余量） | jmeter s1.jtl 基线 |
| 资损 | 超卖/重复核销/金额不符 = 0 | T4 回归 + 对账日志 + `metrics.couponMarkUsed("conflict")`、`zeroAmountOrder` 增量告警 |
| RPO / RTO | RPO ≤ 24h（每日备份）+ binlog；RTO ≤ 1h | backup.sh + 恢复演练计时 |
| 告警送达 | critical ≤ 5min 到人 | Alertmanager 163 邮件 + 送达演练 |

> **状态（2026-12-21 完成）**：SLO 表已写入根 `README.md`「运维、SLO 与安全基线」与 `deploy/cloud/README.md` §9（6 个维度：可用性、秒杀 claim 延迟、突发/持续容量、DB 连接池、聊天隔离、资损红线，口径均取 `docs/acceptance/loadtest-2026-12-21.md` 实测）。`deploy/cloud/observability/rules/leomall-alerts.yml` 新增 `leomall-slo` 组 4 条规则（`LeomallSeckillClaimLatencyHigh` P99>100ms、`LeomallTomcatThreadsHigh` busy/max>85%、`LeomallDruidPoolWaiting` >0、`LeomallDruidPoolActiveHigh` active/max>85%），共 13 条；`promtool check rules` → `SUCCESS: 13 rules found`，`promtool test rules` 新增 3 用例通过。服务器 `observability/rules` 已同步并热重载，`/api/v1/rules` 4 组 13 条 health 全 `ok`。证据见 `docs/acceptance/prelaunch-hardening-2026-12-21.md`。

---

## 2. 工作流 B：方案选型线 —— 架构演进与决策治理

### B1 Agent 数据面切 MySQL（D1，缺口已收敛为 N4）

> **状态（2026-12-21）：已落地并部署服务器**——asyncmy 0.3.0 + Alembic 0001 基线 + DB_BOOTSTRAP=0 只校验 + 独立库 leomall_agent（最小权限）+ 存量会话迁移零差异 + queue 双进程（补 qdrant 服务解目录锁）；30min soak 与验收证据见 `docs/acceptance/b1-b2-agent-mysql-2026-12-21.md`。

**实施步骤**（引擎代码已就绪，只需接线）：

1. `agent/pyproject.toml` 增加异步 MySQL 驱动：`asyncmy>=0.2.9`（或 `aiomysql`），`uv lock` 更新锁文件；CI `uv sync --frozen` 自动覆盖。
2. 引入 Alembic：`uv add alembic`；`alembic init migrations`；把 `tables.py` 的 `Base.metadata` 设为 target_metadata，生成首版迁移；`bootstrap_schema` 改为**生产只校验不建表**（`settings` 加 `DB_BOOTSTRAP=0` 开关，dev 保留 create_all 便利）。
3. compose 接线（当前 agent/agent-worker 环境段缺失）：
   ```yaml
   # docker-compose.yml agent 与 agent-worker 的 environment 各加一行：
   DATABASE_URL: mysql+asyncmy://leomall_agent:${MYSQL_AGENT_PASSWORD:?}@mysql:3306/leomall_agent?charset=utf8mb4
   ```
   独立 schema `leomall_agent` + 独立最小权限账号（仿 `db/init-app-user.sh` 模式新增初始化脚本），**不与商城主库混表**；`sql/migration/` 补建库脚本。
4. 数据迁移：SQLite 存量会话用一次性脚本导入 MySQL（会话保留期 30 天，`server.py:469-488` 清理任务已就绪，迁移量小）。
5. **验收**（对齐 checklist D1）：`--profile queue` 双进程并发写 30min 无 `database is locked`；重启后会话可恢复；生产启动日志无 create_all。

### B2 商品快照导出自动化（D2 剩余 half）

> **状态（2026-12-21）：已落地**——读码确认导出脚本已含原子写与空结果保护（无需改脚本）；服务器 cron `*/5` 经 `util/export-catalog.sh`（mysql-cli 桥接容器客户端）导出 238 件商品至共享卷，agent 300s 热加载。详见 B1/B2 验收记录。

**现状**：热加载/版本指纹/索引增量同步已实现（V15）；唯一缺口是导出仍手动（`export_leomall_catalog.py` 用 `mysql --xml` 零依赖导出，脚本头自述「生产可加定时任务」）。

**选型**（二选一，推荐方案 1）：
- **方案 1（推荐）：宿主机 cron 跑导出脚本**。零代码改动，复用脚本现有 env（`LEOMALL_MYSQL_HOST/USER/PASSWORD`、`LEOMALL_CATALOG_PATH` 指向 `deploy/cloud/agent-data/leomall_catalog.json` 共享卷）；crontab `*/5 * * * *`；脚本输出改为 **tmp 文件 + 原子 rename**（防热加载读到半截 JSON，需在脚本尾部补 6 行）。Agent 侧 300s 热加载自动生效，改价后 ≤5min+300s 收敛。
- 方案 2：admin-api 加 `@Scheduled` 导出任务写共享卷。优点是不依赖宿主机 cron；缺点是 Java 侧重复实现导出 SQL、且后端要挂 agent-data 卷（新增耦合）。除非部署形态禁止宿主机 cron，否则不选。

**验收**（对齐 checklist D2）：后台改价 → ≤1 个导出周期 + 1 个热加载周期内召回价格更新；`version` 指纹变化触发索引同步日志可见；快照为空保留旧目录（既有行为不回退）。

### B3 高可用、故障域与发布规范

**按收益/成本排序的演进路径**（不盲目上 K8s/微服务）：

1. **TLS 收尾（B2 剩余）**：服务器部署证书（`nginx/certs/fullchain.pem + privkey.pem`，ZeroSSL IP 证书路径已写入 tls.conf 注释）→ `.env` 设 `NGINX_CONF=leomall-tls.conf`、`PUBLIC_BASE_URL=https://...`、`LEOMALL_CORS_ALLOWED_ORIGINS=https://...` → 验证 80→301、HSTS、支付回调域名可达。
2. **发布不可变产物**（12-01 jar 原地覆盖事故的根治）：`util/package.ps1` 输出带版本/时间戳的 jar（`leomall-0.1.0-<gitsha>.jar`），部署目录只增不改；运行中实例永远从**拷贝**启动（jmeter/run 已照此办理）；回滚 = 切回上一版文件 + 重启。写入 `deploy/cloud/README.md` 发布规程。
3. **后端双实例**：`StateStore` Redis 态已支持（管理端会话 Redis TTL 6h、JWT 无状态）；nginx upstream 注释模板已就绪（`leomall-shared.conf:75-77`）。前置：`storage.active=local` 改共享卷或对象存储（S2 真实 bucket 验证后切 aliyun，`application-core.yml:161-175` 已支持）；未支付订单已有 10min DB 扫描兜底（V7），多实例重复触发幂等无害。
4. **MySQL 数据卷独立磁盘** + binlog 保留（RPO 增量）；`db/conf.d/my.cnf` 已挂载可配。
5. **风险登记而非硬上**：Redis 单点（哨兵暂缓）、Kafka 单节点副本 1（compose 注释自认「仅供学习/演示」，生产多 Broker 应 3 副本 + min.insync.replicas=2）——内测规模接受单点，但必须写进风险登记并在告警规则覆盖宕机。
6. **JDBC 内网明文豁免记录**：compose JDBC `useSSL=false`（`docker-compose.yml:58`），MySQL 仅容器内网可达 + 3306 绑回环，豁免理由写入风险登记；跨机部署时改 TLS。

### B4 认证与入口安全演进

1. **修 N5（秒杀限流 IP 伪造）**：`SeckillAccessInterceptor.getClientIp` 改为委托 `IpUtil.getIpAddr(request)`（可信代理边界已实现）；nginx 侧确认 `proxy_set_header X-Real-IP $remote_addr`（shared conf 已有则核对）；**jmeter S1/S2 脚本同步改为注入 X-Real-IP**（gen_jmx.py），重跑验收。
2. **CSP Report-Only → enforce**：观察两周（浏览器 console 违规报告收集），处理存量富文本回洗（消毒上线前的 detail/topic 一次性 jsoup 回洗脚本，`RichTextUtil` 已有白名单可复用）后切 enforce。
3. **JWT 刷新与吊销（M1）**：短期方案——改密/重置成功后向 `StateStore` 写 `leomall:jwt:revoked:<userId>`（TTL=2h 覆盖旧 token 寿命），`UserTokenManager.getUserId` 校验吊销键；中期（2F）refresh token + h5 token 迁 HttpOnly Cookie（`local-storage.js` 现状已核实）。
4. **修 N6（对账首轮重投）**：`SeckillReconciliationService.java:156` 加最小账龄守卫：
   ```java
   long backoffSeconds = Math.max(5, backoffBase * ((1L << Math.min(retry, 30)) - 1));
   ```
   重跑 jmeter S1，断言 REDRIVE 冗余计数显著下降（验收见 C3）。

> **状态（2026-12-21 完成）**：B4-1（N5 IP 边界）与 B4-4（N6 退避守卫）此前已随 C1/C3 落地。本轮收口 B4-2/B4-3：
> - **B4-2**：`deploy/cloud/nginx/leomall-shared.conf` 两处 CSP 由 `Content-Security-Policy-Report-Only` 改 `Content-Security-Policy` enforce（保留 `script-src 'unsafe-inline' 'unsafe-eval'` 兼容 tinymce4/打包内联）；h5 三处 `http://yanxuan.nosdn.127.net` 外链图片改 https 并重打包同步服务器 `/opt/leomall/www/h5`；新增 `RichTextBackwashRunner`（admin-api，`leomall.maintenance.richtext-backwash=dry-run|apply`，dangerous-only 防误伤演示数据），本地脏行正向验证 94→36 字符、服务器 dry-run/apply scanned=190 dangerous=0 零写入。服务器已 reload nginx，`/`、`/admin/`、静态资源、API 均只返回 enforce 头。
> - **B4-3**：不采用「布尔吊销键 + 固定拒 2h」（会误杀改密后新登录 token），改为 `leomall:jwt:revoked:<userId>` 存**吊销时刻 epoch 秒**（TTL 2h），`JwtHelper.verifyToken` 解出 `iat`，`iat <= revokedAt` 即拒（同秒保守拒，1s 后重登即可）。`TokenRevocationService.resolveUserId` 作为唯一校验入口接入 `LoginUserHandlerMethodArgumentResolver` 与 `SeckillAccessInterceptor`；`WxAuthController.reset`（用户端唯一改密入口，`resetPhone` 不改密）成功后 `revoke(userId)`。Redis 异常时 fail-open 并节流 WARN；多实例需 `leomall.redis.enabled=true`。单测 8 条，本地与服务器 HTTP 端到端均验证：reset 后旧 token errno=501、Redis 键 TTL=7200、重新登录新 token errno=0。
> - 服务器部署取备份：jar `.bak-20261221-1535`、shared conf `.bak-20261221-1535`、rules `.bak-20261221`、h5 `backups/www-h5-20261221-1536.tar.gz`。验收详见 `docs/acceptance/prelaunch-hardening-2026-12-21.md`。

### B5 ADR 决策记录制度 + 存量清理

1. 新建 `docs/adr/`，模板：背景 → 备选 → 决策 → 后果/豁免。首批 5 篇（素材全部来自已读源码与方案文档）：
   - ADR-001 秒杀消息队列选 Kafka 而非 Redis Stream（可靠性语义：acks=all/幂等生产/DLT/对账闭环 vs Stream 的消费组语义差异）；
   - ADR-002 支付 v2 现状与 v3 迁移决策（A1）；
   - ADR-003 pay-mock 演示口径与转正条件（README 2026-12-17 口径）；
   - ADR-004 分布式锁用 StateStore SETNX+token 而非 Redisson（仅布隆引入 Redisson，避免双锁语义，SECKILL 方案 D12）；
   - ADR-005 单机 compose 而非 K8s（规模/成本/故障域权衡，B3 风险登记配套）。
2. `leomall-all-war` 模块标记 deprecated（M8，`server/pom.xml:32` 仍在 modules）：生产只用 exec jar，下个大版本移除。
3. notify/express 演示配置（`application-core.yml:88-155`）收口：启用项 env 必填，不启用项保持 `enable: false` 并在 README 标注「未接入」。

---

## 3. 工作流 C：测试验证线 —— 常态化质量门禁

### C1 T4 七条资损回归自动化（优先于一切新功能）

**现状**：checklist T4 未勾选（`PHASE2D-2E-CHECKLIST.md:191-193`）；Testcontainers 基类就绪但只有 `DbTest/DbConfigTest` 两个继承者；7 条用例规格现成。

**落点**：`server/leomall-wx-api/src/test/java/com/leomall/wx/regression/`，全部继承 `AbstractIntegrationTest`（自动 `@Tag("integration")`，`-Pintegration` failsafe 执行），券/券记录/购物车/库存用 SQL 直插造数，断言到 errno 与 DB 终态。

| 用例类 | 场景 | 核心断言 |
|---|---|---|
| `CouponClaimConcurrencyTest` | 20 线程并发领同一券（限领 1） | 恰 1 成功；`leomall_coupon_user` 记录=1 |
| `CouponReuseTest` | 同 `userCouponId` 二次下单 | 第二次拒绝（markUsed 影响行数 0 → 整单回滚，`WxOrderService.java:503-510`） |
| `CouponOwnershipTest` | 用他人 `userCouponId` 下单 | 拒绝，券状态不变 |
| `CartOwnershipTest` | 用他人 `cartId` submit | `badArgumentValue`（`:364-371`），他人购物车未被删 |
| `StockConcurrencyTest` | 库存 10，20 并发下单各 1 件 | 成功 ≤10；`leomall_goods_product.number >= 0`；失败单无残留 order_goods |
| `PayNotifyIdempotencyTest` | 同一回调报文重复投递 | 第二次返回 success「已处理」；payId/payTime 不变；团购不重复推进 |
| `ZeroAmountEquivalenceTest` | 实付 `0` 与 `0.00` | 行为一致（compareTo 路径，`:543`）；`zeroAmountOrder` 指标各 +1 |

骨架示例（并发领券，其余同构）：
```java
class CouponClaimConcurrencyTest extends AbstractIntegrationTest {
    @Autowired WxCouponController couponController;   // 或直调 service 层
    @Test void claim_limit1_exactlyOneSucceeds() throws Exception {
        // given: SQL 插券(total=100, limit=1) + 20 个用户
        var pool = Executors.newFixedThreadPool(20);
        var ok = new AtomicInteger();
        var latch = new CountDownLatch(20);
        for (int uid : userIds) pool.submit(() -> {
            try { if (errnoOf(couponController.exchange(uid, body)) == 0) ok.incrementAndGet(); }
            finally { latch.countDown(); }
        });
        latch.await(30, TimeUnit.SECONDS);
        assertEquals(1, ok.get());
        assertEquals(1, jdbc.queryForObject(
            "SELECT COUNT(*) FROM leomall_coupon_user WHERE coupon_id=?", Integer.class, couponId));
    }
}
```
**验收**：7 类全绿且可重复；失败信息定位到接口与断言；纳入 nightly CI（C2）。

### C2 CI 门禁增强（在现有四 job 上叠加）

```yaml
# .github/workflows/main.yml 追加
  integration:
    name: Integration (Testcontainers, nightly)
    runs-on: ubuntu-latest          # GitHub runner 自带 Docker
    if: github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'
    defaults: { run: { working-directory: server } }
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-java@v4
        with: { distribution: temurin, java-version: '17', cache: maven }
      - run: mvn -B -ntp -Pintegration verify

  security-scan:
    name: Dependency & npm audit
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: aquasecurity/trivy-action@master        # 依赖 CVE（fs 模式扫 pom/lock）
        with: { scan-type: fs, severity: 'HIGH,CRITICAL', exit-code: '1' }
      - run: cd admin && npm ci --legacy-peer-deps && npm audit --audit-level=high
      - run: cd h5 && npm ci --legacy-peer-deps && npm audit --audit-level=high
# on: 增加 schedule: [{cron: '0 18 * * *'}]  (UTC 18 = 北京 02)
```
另：Boot 3.4.5 顺带升 3.4.x 最新补丁（评审第 5 节建议）；gitleaks 全历史审计为一次性动作（A3），CI 保持增量门禁。

### C3 容量与稳定性压测（从正确性验收升级）

复用 `jmeter/` 全套资产（造数 SQL、gen_tokens、gen_jmx、verify.sql）：

1. **修 N5/N6 后重跑 S1~S7 基线**（限流脚本改 X-Real-IP 注入；断言 REDRIVE 冗余下降）。
2. **阶梯容量**：500→1000→2000 并发找拐点；记录 p50/p95/p99 与错误率；调 Tomcat `server.tomcat.accept-count/max-connections`（压测已发现 ramp 2s 时 471 连接被拒，`SECKILL-INTEGRATION-PLAN.md:673`）与 nginx `limit_req` burst 配合，调优前后对比表归档。
3. **长稳（soak）**：30~60min 恒定负载，盯 JVM 堆/Druid 连接池/Redis 内存/Agent 在途计数（`AgentGateway` 全局 ≤20）是否泄漏。
4. **Agent 侧**：已有 `agent/scripts/loadtest.py`、`locustfile.py`、`smoke_e2e.py`、`eval_regression.py`——把聊天链路（BFF 异步池 16+64、802 快速失败、熔断 30s）纳入压测场景，验证慢 LLM 不拖垮下单接口（阶段2C 的设计目标用数据证明）。
5. **产出**：`docs/acceptance/loadtest-<date>.md` 容量结论（当前单机上限、扩容建议），作为 SLO（A4）的实测依据。

> **状态（2026-12-21 完成）**：C3 五项全部执行完毕，验收见 `docs/acceptance/loadtest-2026-12-21.md`。
> 要点：S1~S7 7/7 通过；缓坡 2000 并发 p99≤15ms 零错误（突发拐点归因压测客户端侧）；
> 30min soak 暴露并修复 **N8 资损缺陷**（coupon_user 缺索引→消费螺旋→对账回滚在途 claim→幽灵券），
> 10min 复验 113,405 请求 0 错误、lag=0；慢 LLM 洪峰下下单 500/500 零传染；
> N8 修复（索引迁移+流水守卫+3 单测）已部署服务器并补齐 N1~N7。遗留建议项见报告 §7。
>
> **状态（2026-12-21 晚 · 报告 §7 五项后续全部闭环）**：
> ① nginx 秒杀边缘限流 `zone=leomall_seckill`（per-IP 50r/s burst=100 nodelay，仅 `claim/` 与 `result`）已进三份 nginx 配置并部署服务器 reload，实测 415 req/s 洪峰 400 请求 → 147 通过(401 未登录)+253 个 429，`list` 不受限 200/200；
> ② Druid 连接池指标（`DruidPoolMetrics` MeterBinder 5 个 Gauge + stat filter 慢 SQL）上线，服务器 `/actuator/prometheus` 可见 `druid_pool_active/idle/waiting/max/min_idle` 与 `tomcat_threads_config_max_threads=400`；
> ③ `SERVER_TOMCAT_*` 四项进入 `deploy/cloud/docker-compose.yml` + `.env.example` 模板并同步服务器，容器 env 实测生效；
> ④ 对账告警前单条复核（REDIS_ONLY 收敛判断 / DB_ONLY 二次查流水，7 条单测）已部署；
> ⑤ 异机压测复测（云主机经 ECS 双跳 SSH 隧道 → 笔记本 8081，`jmeter/run/async_loadgen.py`）：500 并发 500/500 零错 p50 360ms（对照同机 JMeter 1234ms）；100 连接 × 500ms × 120s 长稳 21,208 请求零错、p50 64.5ms（隧道地板 40.6ms，扣减后服务端 ≈24ms，p99 扣减后 ≈74ms 与同机 soak 71ms 吻合）、10s 分桶无漂移；隧道在 ≥500 并发多轮/1000 并发同时建连时出现通道层失败（ECS auth.log + 隧道日志定位为 Windows OpenSSH 转发层，同配置本机直连 Python 客户端 11,000 请求 0 错误对照证实非服务端）；本机轻客户端闭环 300 连接达 848 rps 时后端 ≈11.4 核（16 逻辑核），单请求 ≈13ms CPU，作为 A4 SLO 容量口径依据。全过程 36,062 次成功 claim 与 DB/Redis 流水逐条一致、0 回滚 0 DB_ONLY。

### C4 故障与灾备演练（常态化）

| 演练 | 做法 | 通过标准 | 频率 |
|---|---|---|---|
| Kafka 宕机 | 停 kafka 容器 → claim | 30s 投递超时回滚，库存回补，流水 ROLLED_BACK（S5 已验证，纳入例行） | 每月 |
| Redis 宕机 | 停 redis（enabled=true 时） | 下单/领券快速失败不雪崩；恢复后状态自洽 | 每月 |
| MySQL 重启 | restart mysql 容器 | Druid 重连、无脏单；未支付单被 10min 扫描兜底 | 每月 |
| Agent 超时/熔断 | mock LLM 慢响应 | 802 快速失败、熔断 30s、其他接口 p99 不受影响 | 每月 |
| **备份恢复** | backup.sh 产物在隔离实例恢复 | 表数/行数/抽样一致；RTO 计时 ≤1h | **每月（B6 验收项）** |
| **告警送达** | 手工 POST Alertmanager `/api/v2/alerts`（backup.sh 的 alert_fail 同款报文） | 163 邮箱 ≤5min 收到；resolved 通知到达 | 上线前必做 |
| 备份 cron | 服务器 `crontab` 安装（backup.sh 头部注释已给命令）+ rclone 异地 | 次日 backups/ 有新文件 + 异地副本存在 | 上线前必做 |

### C5 安全测试

1. 运行时越权/注入验证：把 T4 的越权用例扩展为 HTTP 层（带真实 token 跨用户访问 order/detail、cart、coupon、agent 订单工具），纳入 integration。
2. CSP enforce 前 XSS 回归：存量富文本回洗后，用历史 payload 样本验证消毒与 CSP 双层拦截。
3. 依赖 CVE（C2 Trivy）+ npm audit + gitleaks 全历史（A3）。
4. Agent 端点鉴权回归：无/错 `X-Internal-Token` 全端点 401（`require_internal_token` 全局依赖已有，补自动化断言）。

### C6 发布门禁（Definition of Done）

每次对外发布必须满足：`mvn verify` 全绿 + nightly integration 最近一次全绿 + agent pytest 全绿 + 前端 build 通过 + 压测报告在档 + 当月演练记录在档 + 风险登记表更新 + 发布用不可变产物（B3-2）。清单落 `deploy/cloud/README.md`。

> **状态（2026-12-21 上线评审 v2）**：发布门禁清单已落 `deploy/cloud/README.md` §10（A 级内测 / B 级对外两档）。当前 C6 判定：**A 级（内测演示）满足；B 级（对外正式）未闭合**——阻塞于 B3-2 不可变产物未实现、当前工作树未 commit/push 致远端 CI 未对发布 commit 运行、A1/A2/A3-4 见评审 v2 §2。逐项核销与证据见 `docs/PRELAUNCH-REVIEW-V2-2026-12-21.md`。

---

## 4. 实施排期（4 周，依赖排序）

```
第 1 周（代码侧，无外部依赖，全部可立即开工）
  C1 T4 七条资损回归自动化（最高优先）
  A1-1/2/4 PayConfigValidator + N1/N2/N3 修复 + 回调团购逻辑去重(N7)
  B4-1 N5 限流 IP 信任边界修复 + jmeter 脚本适配
  B4-4 N6 对账退避守卫
  B5 ADR 首批 5 篇 + war 模块 deprecated
第 2 周（CI 与运维底座）
  C2 nightly integration + Trivy + npm audit
  B3-1 TLS 收尾（证书部署，依赖域名/IP 证书取证）
  C4 备份 cron + rclone 异地 + 告警送达演练 + 首次恢复演练
  A3 gitleaks 全历史 + 凭据轮换 + openId 清洗执行 + 演示数据决策
第 3 周（真实交易与 Agent 演进）
  A1-3/5/6 商户号到位后：v3 接入 + 退款闭环 + 1 分钱全链路验收
  A2 资金对账任务 + 差异告警
  B1 Agent MySQL 驱动 + Alembic + compose 接线 + 双进程验收
  B2 快照导出 cron + 原子写
第 4 周（容量与灰度）
  C3 阶梯容量 + soak + Agent 聊天压测 + Tomcat 调优
  B3-3 双实例 + 共享存储灰度（S2 验证后切对象存储）
  B4-2 CSP enforce（两周观察期满）+ 存量富文本回洗（2026-12-21 ✅ 已上线）
  B4-3 JWT 吊销键（2026-12-21 ✅ 已上线）
  上线评审 v2（对照本方案逐项核销）→ 对外灰度（2026-12-21 ✅ 评审完成：内测 GO / 对外 NO-GO，见 `docs/PRELAUNCH-REVIEW-V2-2026-12-21.md`）
```

**关键依赖链**：TLS（B3-1）→ 真实支付（A1）→ 资金对账（A2）；T4（C1）→ nightly（C2）→ 发布门禁（C6）；Agent 驱动（B1）→ queue profile 才允许开启。

## 5. 风险登记与豁免（内测期接受，但必须书面化）

| 风险 | 现状证据 | 豁免理由 | 复评触发条件 |
|---|---|---|---|
| Kafka 单节点副本 1 | compose:262-292 注释自认 | 内测流量小，DLT+对账兜底 | 对外正式运营 / 日消息量 >10 万 |
| Redis 单点 | compose 无哨兵 | 宕机时下单快速失败不产生资损 | 可用性 SLO 提到 99.9% 以上 |
| JWT 2h 无 refresh | JwtHelper.java:58 | **B4-3 已落地（2026-12-21）**：`/wx/auth/reset` 改密成功后写 `leomall:jwt:revoked:<userId>`（epoch 秒，TTL 2h），`@LoginUser` 与秒杀拦截器拒绝 `iat <= 吊销时刻` 的旧 token（重登新 token 不受影响）；Redis 异常时 fail-open（可用性优先），多实例需 `leomall.redis.enabled=true` | 2F 认证重构（refresh token + HttpOnly Cookie）；新增其他改密入口或 Redis 长期不可用时复评 |
| 管理端 CSRF 关闭 | SecurityConfig.java:24-26 书面理由 | SameSite=Lax + CORS 默认拒绝 + JSON body | 后台独立域名上线 |
| JDBC 内网明文 | compose:58 useSSL=false | MySQL 仅容器内网 + 3306 绑回环 | 数据库跨机部署 |
| h5 token localStorage | local-storage.js | CSP enforce 先兜底 XSS | 2F 迁 HttpOnly Cookie |
| 本地存储卷 | storage.active=local | 卷纳入备份范围（C4） | 双实例/多机（B3-3 前置） |
| 演示支付无真实资金流 | compose:77 默认 true | 内测口径（README 2026-12-17） | A1 验收通过 + 商户凭据齐备 |
| 演示数据保留（2026-12-21 拍板） | `sql/leomall_data.sql` 238 条演示商品/用户/地址/评论 | **用户决策：保留为内测演示数据**；`20261208_demo_data_cleanup_TEMPLATE.sql` 保持全注释不启用 | 对外正式运营前清库或替换为真实数据 |
| 历史提交含上游演示凭据（2026-12-21 审计闭环） | gitleaks 全历史 4 命中，均为 litemall 上游公开演示值（详见 `docs/security/gitleaks-full-history-2026-12-21.md`） | 非自有凭据、HEAD 已收口，无轮换动作；CI 增量门禁防新增 | 复扫发现真实凭据立即轮换 |
| ~~前端依赖 CVE~~（2026-12-21「都升级」已清零） | admin/h5 全量与生产面 npm audit 均 **0 漏洞**（vue-i18n 11.5.2 / echarts 6.1.0 / vite 7.3.8 / 本地 svg sprite 插件替换失维护链），详见 `docs/acceptance/ci-security-gate-2026-12-21.md` | 已整改，非豁免；CI security-scan 持续门禁 | 新公告命中即升级 |
| 备份本机单副本（2026-12-21 拍板） | 每日 02:30 cron 备份仅存服务器 `/opt/leomall/backups`；rclone 异地副本用户决策不做 | 内测规模接受磁盘级单副本；恢复演练已验证（3s/39 表零差异） | 对外正式运营 / 服务器磁盘故障风险不可接受时启用异地副本 |

---

## 附：本方案与既有文档的关系

- `docs/PRELAUNCH-REVIEW-V2-2026-12-21.md`：上线评审 v2 逐项核销记录（A/B/C 全部工作项 + N1~N8 + 风险登记复审 + Go/No-Go 结论：内测 GO、对外正式灰度 NO-GO）。
- `AUDIT.md` P0~P3：已修复项经本轮读码复核确认（V1~V10），不再重复立项。
- `PRODUCTION-READINESS-REVIEW-2026-12-08.md`：B1~B6/H1~H6/M1~M8 中，**已完成**的（H1/H2/H3/H5/B3 代码侧/M2）与**已推进**的（B2 TLS 模板、B6 告警配置、D2 热加载）按 0.4 节更新口径；剩余动作全部并入本方案 A/B/C 工作项。
- `PHASE2D-2E-CHECKLIST.md`：T4（C1）、D1（B1）、D2（B2）为本方案承接的三个未勾选项。
- `SECKILL-INTEGRATION-PLAN.md` 压测验收记录中的两条调优发现（对账首轮重投、连接风暴）分别由 B4-4 与 C3-2 闭环。
- 本轮**新发现** N1~N8 为既有文档未覆盖项，全部给出修复落点与验收方式。