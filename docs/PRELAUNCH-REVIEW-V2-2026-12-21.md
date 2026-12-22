# LeoMall 上线评审 v2（2026-12-21）

> 评审基准：`docs/ENTERPRISE-IMPLEMENTATION-PLAN-2026-12-21.md`（V1~V19 既有实践、N1~N8 新发现问题、工作流 A/B/C 全部工作项、风险登记）。
>
> 评审方式：逐项对照验收口径，核对仓库源码与验收文档；本地复跑 nightly/DoD 同款命令；SSH 实测服务器现状（容器、数据、cron、证书、磁盘、指标）；评审中发现的「已修复未上线」项当场备份部署并冒烟。
>
> **评审结论**
> - **内测/演示形态（当前服务器：`LEOMALL_PAY_MOCK=true` + 演示数据 + 单机）：GO** —— 可继续内测演示；按既定口径**不得对外承诺真实交易**。
> - **对外正式灰度 / 真实交易：NO-GO** —— 6 项 P0 阻塞 + 7 项 P1（见 §2）；其中 P1-6（admin 升级包未上线）在评审中已当场闭环。

---

## 1. 本次评审复跑与实测（2026-12-21）

### 1.1 本地复跑（nightly / DoD 同款命令）

| 检查 | 命令 | 结果 |
|---|---|---|
| 后端单测 + 集成（T4） | `cd server && mvn -B -ntp -Pintegration verify` | **BUILD SUCCESS**（8 模块）：leomall-db 单测 8 + 集成 2；core 38；wx-api 单测 22（含 `TokenRevocationServiceTest` 8、`SeckillClaimRollbackRaceTest` 3、`SeckillReconciliationRecheckTest` 7）+ 集成 7（T4）；admin-api 12（含 `RichTextBackwashRunnerTest` 3、`AdminPasswordPolicyTest` 9）。**合计单测 80 + 集成 9 全绿** |
| Agent 测试 | `cd agent && .venv\Scripts\python.exe -m pytest -q` | **348 passed, 2 skipped**（22.34s） |
| admin 构建 | `cd admin && npm run build` | ✓ built in **24.80s**，87 个 assets |
| h5 构建 | `cd h5 && npm run build` | ✓ built in **7.08s**；dist 中 `http://yanxuan…` 0 处、`https://…` 3 处 |
| Prometheus 规则 | promtool（`prom/prometheus:v2.55.1`，`--entrypoint promtool`） | `check rules` → `SUCCESS: 13 rules found`；`test rules` → `SUCCESS` |
| CSP enforce 浏览器冒烟（无头 Edge `--dump-dom`） | `/admin/`、`/`（公网 HTTPS） | `/admin/` DOM 38,723 B，渲染出登录页（登录/密码/LeoMall）；`/` DOM 4,445 B，渲染出 h5 登录页（登录/密码/注册/LeoMall） |

### 1.2 服务器现状实测（SSH `leomall-ecs`，`/opt/leomall`）

| 项 | 实测值 |
|---|---|
| 容器 | 11 个容器均 Up：`leomall-backend`（healthy，本轮新 jar sha256 `4fb702e8…70cb`）、`mysql`/`redis`/`kafka`/`agent`（healthy）、`agent-worker`、`qdrant`、`nginx`、`prometheus`、`grafana`、`alertmanager` |
| 运行模式（`.env`） | `LEOMALL_PAY_MOCK=true`、`NGINX_CONF=leomall-tls.conf`、`LEOMALL_REDIS_ENABLED=true`、`LEOMALL_SECKILL_ENABLED=true`、`LOCAL_FALLBACK=0`、`QUEUE_ENABLED=1` |
| 业务数据 | `leomall_user` 1（`weixin_openid` 非空 0）、`leomall_goods` 239、`leomall_order` 0、`leomall_coupon_user` 2；**不存在 `leomall_pay_reconciliation_log`**；`leomall_coupon_user` 已有 `uk_claim_id` / `idx_user_coupon` / `idx_coupon_deleted`（N8 索引） |
| 定时任务（crontab） | `17 */6 * * *` acme.sh 续期；`30 2 * * *` `/opt/leomall/backup.sh`；`*/5 * * * *` `/opt/leomall/util/export-catalog.sh` |
| 证书 | `fullchain.pem`：notBefore `2026-12-20 15:18:47 GMT`，notAfter **`2026-12-27 07:18:46 GMT`**（剩约 6 天；7 天短周期依赖 acme 每 6h 巡检） |
| 备份 | `backups/`：`leomall-20261221-103842.sql.gz`（402,656 B）、`www-h5-20261221-1536.tar.gz`、`www-admin-20261221-1605.tar.gz`（本次评审新增）等 |
| MySQL | `log_bin=ON`、`binlog_expire_logs_seconds=2592000`（30 天，默认）；数据目录 `/opt/leomall/db/data`，宿主机单块系统盘（`/` 40G，已用 13G / 34%） |
| 告警规则 | Prometheus `/api/v1/rules`：4 组 13 条 health 全 `ok` |
| nginx 安全头 | `/`、`/admin/`、静态资源、API、公网 `https://118.31.248.60/` 均返回 `content-security-policy`（enforce，无 Report-Only）；HSTS 在 |

---

## 2. 评审结论与 Go / No-Go

### 2.1 结论

| 发布形态 | 判定 | 依据 |
|---|---|---|
| **A 级：内测 / 演示**（`pay-mock=true`、演示数据、单机、不承诺真实交易） | **GO** | A/B/C 代码侧工作项基本闭环；本地复跑单测 80 + 集成 9 + Agent 348 + 前端构建全绿；服务器健康、0 ERROR、CSP enforce、JWT 吊销、回洗、SLO 告警均验证通过；剩余项已书面登记风险或列为 P1 |
| **B 级：对外正式灰度 / 真实交易** | **NO-GO** | 存在 6 项 P0 阻塞（真实支付/资金对账/合规与演示数据/不可变产物/发布 commit 未过远端 CI/对外容量口径），见 §2.2 |

### 2.2 P0 阻塞项（对外正式灰度前必须闭环）

| 编号 | 阻塞项 | 现状证据 | 关闭条件 |
|---|---|---|---|
| **P0-1** | **A1 真实支付接入** | 服务器 `LEOMALL_PAY_MOCK=true`；代码侧仅完成 `PayConfigValidator` 守门 + N1/N2/N3/N7 + 回调 appid/mch_id 校验；v3 接入、退款闭环（证书/退款结果查询）、1 分钱真实全链路验收均未做；当前仅公网 IP 证书（无域名），商户号/APIv3 密钥/平台证书/退款证书未提供 | 商户资质 + 已备案域名/HTTPS 回调到位 → v3 下单/回调验签/幂等/金额校验/退款查询 → 沙箱 + 1 分钱全链路验收记录归档 `docs/acceptance/` |
| **P0-2** | **A2 资金对账** | 仓库无 `PayReconciliation*` 代码与建表 SQL；服务器库不存在 `leomall_pay_reconciliation_log` 表；依赖 P0-1 | 建表 + 每日账单比对任务（排除 `MOCK-`）+ 四类差异落表 + `AlertService` 告警；构造「金额不符」「渠道有单本地无单」两用例次日检出并收到告警邮件 |
| **P0-3** | **A3-4 合规与演示数据** | `h5/src/views/login/legal.vue` 自标「内测演示版」，页头写明「正式对外运营前，请由业务/法务按实际收集的信息与处理方式补全并替换本页文案」；无账号注销入口/API（仅「我的 → 意见反馈」）；服务器 239 商品 / 0 订单为演示数据（用户 2026-12-21 拍板内测期保留） | 法务定稿用户协议/隐私政策/个人信息收集清单；提供账号注销入口与后台处理流程；对外前清库或替换为真实数据 |
| **P0-4** | **B3-2 发布不可变产物** | `deploy/cloud/util/package.ps1:119-122` 仍复制为单一 `leomall.jar`；服务器 `/opt/leomall/leomall/leomall.jar` 单文件原地覆盖（本轮靠手工 `.bak-20261221-1535` 过渡）；部署 README 无不可变发布/回滚规程 | 产物按版本或 gitsha 命名、部署目录只增不改、运行实例从拷贝启动、回滚 = 切上一版 + 重启；规程写入 `deploy/cloud/README.md` |
| **P0-5** | **发布 commit 未过远端 CI** | `git log -1` = `06aa374`（2026-12-17）；当前工作树含本轮大量未提交改动（`git status` 大量 M/??）；GitHub Actions 的 backend/frontend/agent/gitleaks + nightly `integration` + `security-scan` 均未对当前发布代码运行 | 提交并推送发布 commit；push/PR 四 job 绿 + 手动触发 nightly `integration` 与 `security-scan` 绿 |
| **P0-6** | **对外容量口径未实测** | **2026-12-22 已补测归档 → `docs/acceptance/prod-loadtest-2026-12-22.md`**：独立主机直连生产 `118.31.248.60:443`（非测试栈/非隧道）`GET /seckill/list` 1000 并发 1000/1000 零错（p99 1.81s/1.32s），60s 长稳 280.8 rps 零错 p99 104ms、347 rps p99 753ms；2C4G 口径定为稳态 250 rps / P99≤150ms、1000 并发突发零错；2000 并发暴露 nginx `worker_connections 1024` 连接上限（523 连接错误，非后端 CPU）；云主机出网网关拦截导致压测改由本机 Windows 独立公网直连（RTT p50 26.7ms），**非同 VPC/同网段**；claim 入口 1000 并发 118×401+882×429 边缘限流兜底 | 容量与 2C4G QPS/SLO 口径已闭环；严格「服务器同网段压测机」复测仍未做（需阿里云同地域主机，已登记 §8-2）；>1000 并发需先调 nginx `worker_connections` |

### 2.3 P1（高风险 / 对外前强烈建议）

| 编号 | 风险 | 现状证据 | 建议动作 |
|---|---|---|---|
| **P1-1** | 证书 7 天短有效期且无到期告警 | 证书至 2026-12-27 07:18 GMT；仅依赖 acme cron 每 6h 巡检；无 `probe_ssl_earliest_cert_expiry` 告警 | 加 blackbox 证书到期告警（阈值 <3 天）或换 90 天证书，并至少手动验证一次续期失败可告警 |
| **P1-2** | C5 安全测试自动化缺口 | 未见 HTTP 层越权 integration、CSP XSS payload 回归、Agent 端点无/错 `X-Internal-Token` 401 断言（`require_internal_token` 仅在 `agent/app/presentation/{server,connection}.py` 实现，测试未覆盖） | 补 integration / pytest 断言并纳入 nightly |
| **P1-3** | C4 周期性故障演练未例行 | 已做：备份恢复（本地 RTO 1.2s / 服务器 3s，39 表零差异）、告警送达（用户确认收件）、MySQL 重启（9s 恢复）；未做例行：Kafka 宕机、Redis 宕机、Agent 超时/熔断 | 按 C4 表补做并归档演练记录（可月度） |
| **P1-4** | Spring Boot 补丁未升级 | `server/pom.xml:13` 仍 `3.4.5`（C2 附带项「升 3.4.x 最新补丁」未做） | 升 3.4.x 最新补丁并复跑 `mvn -B -ntp -Pintegration verify` 与服务器冒烟 |
| **P1-5** | 单实例 / 单点 | backend 单实例；Redis/Kafka 单节点；MySQL 数据位于系统盘单盘（无独立数据盘） | 若对外承诺 ≥99.9% 或单点不可接受 → B3-3 双实例 + 共享存储；否则维持内测 99.5% 口径并在风险登记复评 |
| **P1-6** | admin 升级包人工目检 | **评审发现**：服务器 admin 原为 12-17 旧构建（`index-DIDPOOgQ.js`），升级后新包未上线；评审中已备份部署新包（`index-D3gkQGnC.js`）并完成登录页渲染冒烟；业务页需登录，目检未做 | 登录后台目检 3 项：语言切换（vue-i18n 11）、dashboard/统计页 echarts 6 渲染、侧栏/面包屑 svg 图标 |
| **P1-7** | B5-3 notify/express 收口未完成 | `application-core.yml` 保持 notify/express `enable:false`；README 仅写「短信/物流仍为演示配置」，未逐项标「未接入」；启用项 env 必填未改造 | 补齐 README「未接入」标注 + 启用校验（或明确不启用并维持现状） |

### 2.4 P2（可排期）

- `PayConfigValidator` 无专门单测（仅 `AbstractWxRegressionTest` 注释说明 mock 模式跳过校验）。
- CSP 仍保留 `unsafe-inline` / `unsafe-eval`；h5 token 在 localStorage；管理端 CSRF 关闭（均已登记豁免，待 2F 认证重构处理）。
- 备份仅本机单副本（用户决策豁免，对外复评）；MySQL 独立数据盘未做（binlog 30 天已默认开启）。
- vue-i18n legacy 弃用提示 → Composition API；sass `@import` → `@use`。

---

## 3. 逐项核销（对照实施方案）

图例：✅ 已闭环（证据在档 / 本次复验通过）｜◐ 部分完成｜✗ 未做｜⛔ 外部依赖阻塞

### 3.1 工作流 A（需求分析线）

| 工作项 | 验收口径 | 证据 | 结论 | 遗留 |
|---|---|---|---|---|
| A1-1 支付配置守门 | `pay-mock=false` 时校验商户号/密钥/证书/HTTPS 回调并拒启 | `PayConfigValidator.java`（`@Component` + `@PostConstruct`，mock 模式仅 WARN 跳过） | ✅ | 缺专门单测（P2） |
| A1-2 N1/N2/N3 修复 | 元转分精确、h5pay 失败显式报错、prepay 无意义更新移除 | `WxOrderService.java:751-752, 759, 814-815, 824`（`movePointRight(2).setScale(0, UNNECESSARY).intValueExact()`；`ORDER_PAY_FAIL`；prepay 段无 `updateWithOptimisticLocker`） | ✅ | — |
| A1-3 v2→v3 决策与接入 | ADR-002 + v3 下单/回调代码 | `docs/adr/ADR-002-pay-v2-to-v3.md` 在档；v3 接入代码未做 | ◐ | ⛔ 商户号/证书 |
| A1-4 回调加固 + N7 | appid/mch_id 一致性校验；团购推进复用 `completePayment` | `WxOrderService.java:871-873`（不一致拒绝并记 error）、`:912`（N7 共用团购推进） | ✅ | — |
| A1-5 退款闭环 | 真实退款去掉 MOCK 分支 + 到账确认/查询 | 服务器 `pay-mock=true`；真实退款分支未实现 | ✗ | ⛔ 商户证书（P0-1） |
| A1-6 1 分钱全链路验收 | 沙箱 → 1 分钱 → 回调幂等/金额校验 → 发货 → 退款 → 到账查询证据归档 | 无（阻塞） | ✗ | ⛔（P0-1） |
| A2 资金对账 | 表 + 每日任务 + 四类差异 + 告警 + 两构造用例检出 | 仓库无相关代码/SQL；服务器无 `leomall_pay_reconciliation_log` 表 | ✗ | P0-2（依赖 A1） |
| A3-1 gitleaks 全历史 | 全历史扫描 + 报告归档 + 命中处置 | `docs/security/gitleaks-full-history-2026-12-21.md`：4 命中均为 litemall 上游公开演示值，HEAD 已收口，无需轮换；CI 增量门禁在 | ✅ | — |
| A3-2 openId 清洗迁移 | 备份后执行迁移并验证 | `server-ops-2026-12-21.md` §3：预检 0 行、影响 0 行、`remaining_plaintext=0`；服务器 `weixin_openid` 非空 0 | ✅ | — |
| A3-3 演示数据决策 | 拍板并记入风险登记 | 风险登记：保留为内测演示数据（`20261208_demo_data_cleanup_TEMPLATE.sql` 保持全注释）；服务器 239 商品/0 订单为演示态 | ✅ | 对外前清理/替换（P0-3） |
| A3-4 协议/隐私/收集清单/注销入口 | 内容核对 + 补清单与注销 | `h5/src/views/login/legal.vue` 为「内测演示版」（自述正式运营前需法务替换）；无注销 API/入口（仅意见反馈） | ◐ | P0-3 |
| A4 SLO 表 + 告警规则 | README/DEPLOY §9 写入 + `leomall-slo` 规则 + promtool + 服务器生效 | `prelaunch-hardening-2026-12-21.md`：13 条规则 check/test SUCCESS；服务器 4 组 13 条 health 全 `ok`；2C4G 生产实测口径见 `prod-loadtest-2026-12-22.md` | ✅ | 严格同网段复测与 >1000 并发需调 nginx 连接数（P0-6 备注） |

### 3.2 工作流 B（方案选型线）

| 工作项 | 验收口径 | 证据 | 结论 | 遗留 |
|---|---|---|---|---|
| B1 Agent 数据面切 MySQL | asyncmy + Alembic + 独立库最小权限 + DB_BOOTSTRAP=0 + 双进程 soak + 存量迁移零差异 | `b1-b2-agent-mysql-2026-12-21.md`；服务器 `agent` healthy、`agent-worker`/`qdrant` Up；`test_b1_mysql_bootstrap.py` 5 条在 348 passed 内 | ✅ | — |
| B2 快照导出自动化 | cron 导出原子写 + agent 热加载闭环 | 同上验收记录：cron `*/5` + export.log `[OK] 238` + agent 热加载日志；服务器 crontab 实测存在 | ✅ | — |
| B3-1 TLS 收尾 | 证书部署 + 80→301 + HSTS + 自动续期 | `server-ops` §1：`NGINX_CONF=leomall-tls.conf`、301、HTTP/2、SAN=IP；本次实测 acme cron 在、证书有效 | ✅ | 7 天短证书 + 无到期告警（P1-1） |
| B3-2 发布不可变产物 | 版本化产物只增不改 + 回滚规程入 README | `package.ps1:119-122` 仍单文件 `leomall.jar`；服务器单文件 + 手工 `.bak` | ✗ | P0-4 |
| B3-3 后端双实例 | 共享存储 + nginx upstream + Redis 态 | 未实施；单实例 backend、`storage.active=local`（风险登记豁免） | ✗ | P1-5 |
| B3-4 MySQL 独立磁盘 + binlog | 数据盘独立 + RPO 增量保留 | 实测 `log_bin=ON`、`binlog_expire_logs_seconds=2592000`（30 天）；数据目录在系统盘单盘 | ◐ | 独立数据盘未做（P1-5/P2） |
| B3-5/B3-6 风险登记与 JDBC 豁免 | 单点/单机风险与 JDBC 明文豁免书面化 | 实施方案 §5 风险登记表在档 | ✅ | 随评审更新（§6） |
| B4-1 N5 限流 IP 边界 | 秒杀取 IP 委托 `IpUtil` + nginx X-Real-IP + jmeter 适配 | `SeckillAccessInterceptor.java:81-87` 委托 `IpUtil.getIpAddr`；`jmeter/gen_jmx.py` 已适配（前序验收） | ✅ | — |
| B4-2 CSP enforce + 存量回洗 | 回洗危险行 + CSP 切 enforce + 服务器生效 | `prelaunch-hardening`：单测 3、脏行 94→36、服务器 dry-run/apply dangerous=0；实测所有入口仅 `content-security-policy` | ✅ | 保留 unsafe-inline/eval（P2） |
| B4-3 JWT 吊销键 | reset 后旧 token 失效、新 token 可用、TTL 2h | `prelaunch-hardening`：单测 8 + 本地/服务器 HTTP e2e（旧 token 501、TTL 7200、新登录 0） | ✅ | fail-open / 多实例需 Redis（已登记） |
| B4-4 N6 对账退避守卫 | 最小账龄守卫 + 单测 | `SeckillReconciliationService.java:163-165`（`Math.max(minRedriveAgeSeconds, …)`）；`SeckillReconciliationRecheckTest` 7 条通过 | ✅ | — |
| B5-1 ADR 首批 5 篇 | `docs/adr/` 模板 + 5 篇 | `ADR-001`~`ADR-005` + `README.md` 均在档 | ✅ | — |
| B5-2 war 模块 deprecated | `server/pom.xml` 标记 | `server/pom.xml:32-34` 注释 DEPRECATED（模块暂留，下个大版本移除） | ✅ | — |
| B5-3 notify/express 收口 | 启用项 env 必填；不启用保持 false 并在 README 标「未接入」 | `application-core.yml:91-128` 均 `enable: false`；README 仅写「仍为演示配置」 | ◐ | P1-7 |

### 3.3 工作流 C（测试验证线）

| 工作项 | 验收口径 | 证据 | 结论 | 遗留 |
|---|---|---|---|---|
| C1 T4 七条资损回归 | 7 类全绿且可重复，纳入 nightly | 本次 `mvn -Pintegration verify`：7 条集成全绿（CartOwnership / CouponClaimConcurrency / CouponOwnership / CouponReuse / PayNotifyIdempotency / StockConcurrency / ZeroAmountEquivalence）；另有 N8 回滚竞态 3 条、对账复核 7 条单测 | ✅ | — |
| C2 CI 门禁增强 | nightly integration + security-scan（Trivy + npm audit）+ schedule | `.github/workflows/main.yml` 含 `schedule: 0 18 * * *`、`integration`、`security-scan`、agent Alembic 一致性门禁；本地同款命令本次全绿；`ci-security-gate` 记录 audit 0 | ◐ | Boot 3.4.5 未升（P1-4）；工作树未推送致远端 CI 未运行（P0-5） |
| C3 容量与稳定性压测 | S1~S7 + 阶梯 + soak + Agent 压测 + 报告 + §7 五项 | `loadtest-2026-12-21.md`：S1~S7 7/7；30min soak 暴露并修复 N8；10min 复验 113,405 请求 0 错；慢 LLM 不传染下单；§7 六项闭环 + §8 五项补测；生产直连复测见 `prod-loadtest-2026-12-22.md` | ✅ | 严格同网段复测（P0-6 备注）；nginx 连接上限调优后 2000 并发 |
| C4 故障与灾备演练 | 备份 cron + 恢复演练 + 告警送达 + 各类故障演练 | `server-ops`/`restore-drill`：备份 cron ✅、本地 1.2s + 服务器 3s 恢复（39 表零差异）✅、告警送达用户确认 ✅、MySQL 重启 9s ✅；rclone 异地用户决策不做（已登记） | ◐ | Kafka/Redis/Agent 故障未例行（P1-3）；证书到期告警未加（P1-1） |
| C5 安全测试 | 运行时越权 HTTP 层 + XSS 回归 + CVE/gitleaks + Agent 401 | CVE audit 0、gitleaks 全历史闭环 ✅；HTTP 层越权 integration、CSP XSS payload 回归、Agent 401 断言未见测试（仅 `RichTextUtilTest` 4 条 + 回洗 3 条单测） | ◐ | P1-2 |
| C6 发布门禁 DoD | 清单落 `deploy/cloud/README.md` 并执行 | **本次评审补齐** `deploy/cloud/README.md` §10（13 项、A/B 两档）；但 B3-2 未做、CI 未对发布 commit 运行、演练记录未齐 | ◐ | A 级满足；B 级未闭合（P0-4/P0-5） |

---

## 4. N1~N8 缺陷闭环核对

| # | 问题 | 现状 | 证据 | 结论 |
|---|---|---|---|---|
| N1 | 元转分截断/溢出 | 精确换算 + `UNNECESSARY` + `intValueExact` | `WxOrderService.java:751-752, 814-815` | ✅ |
| N2 | h5pay 吞异常 | 捕获后返回 `ORDER_PAY_FAIL` | `WxOrderService.java:759, 824` | ✅ |
| N3 | prepay 无意义乐观锁更新 | prepay 段已无该更新 | `WxOrderService.java:742-760` 区间无 `updateWithOptimisticLocker` | ✅ |
| N4 | Agent 无 MySQL 驱动/未接线 | B1 已闭环（asyncmy/Alembic/DATABASE_URL/独立库） | `b1-b2-agent-mysql-2026-12-21.md` | ✅ |
| N5 | 秒杀限流信任 XFF | 委托 `IpUtil` 可信代理边界 | `SeckillAccessInterceptor.java:81-87` | ✅ |
| N6 | 对账首轮立即重投 | 最小账龄守卫 + 7 条单测 | `SeckillReconciliationService.java:163-165` | ✅ |
| N7 | 支付成功团购推进重复实现 | 抽取共用 `completePayment` 逻辑 | `WxOrderService.java:600, 912` | ✅ |
| N8 | Alembic 缺失 + coupon_user 索引缺失导致消费螺旋/幽灵券 | B1 Alembic 基线；`20261221_coupon_user_indexes.sql` 已上服务器（实测索引在）；回滚竞态守卫 3 条单测 | `b1-b2` 验收 + 服务器 `SHOW INDEX` + `SeckillClaimRollbackRaceTest` | ✅ |

---

## 5. 本次评审期间闭环与发现记录

### 5.1 发现并当场闭环：服务器 admin 仍是升级前旧构建（P1-6）

- **发现**：`/opt/leomall/www/admin/index.html` 仍引用 `index-DIDPOOgQ.js`（12-17 构建），与本地升级后构建 `index-D3gkQGnC.js`（12-21；vue-i18n 11.5.2 / echarts 6.1.0 / 本地 svg 插件替换）不一致 → 2026-12-21「都升级」的 CVE 清零只落在仓库源码与本地 `dist`，**未同步到服务器**。
- **处置**：本地复跑 `npm run build`（✓ 24.80s，87 assets）→ tar 上传 → 服务器先打包备份旧目录 `backups/www-admin-20261221-1605.tar.gz`（1,700,917 B）→ `rsync -a --delete` 同步到 `/opt/leomall/www/admin`。
- **验证**：`/admin/` 返回 200 且引用 `assets/index-D3gkQGnC.js` / `assets/index-Cfltmdbe.css`；JS 200（`application/javascript`，1,521,315 B）、CSS 200（`text/css`，386,296 B）；响应头 `content-security-policy` enforce；无头 Edge `dump-dom` 渲染出登录页（DOM 38,723 B，含「登录 / 密码 / LeoMall」）。
- **回滚**：`rm -rf /opt/leomall/www/admin && tar -xzf /opt/leomall/backups/www-admin-20261221-1605.tar.gz -C /opt/leomall/www`。
- **遗留**：登录后的 3 项目检（语言切换、echarts 6 仪表盘、svg 图标）需人工确认（P1-6）。

### 5.2 文档补齐

- `deploy/cloud/README.md` 新增 **§10 发布门禁（C6 Definition of Done）**：13 项检查、A 级（内测）/ B 级（对外）两档门槛、每项验收命令与 2026-12-21 状态。
- `docs/ENTERPRISE-IMPLEMENTATION-PLAN-2026-12-21.md`：C6 状态块、排期第 4 周「上线评审 v2」标注、附文档关系新增本评审。
- `docs/acceptance/prelaunch-hardening-2026-12-21.md` §6-5 更新为「评审 v2 已完成」。

### 5.3 其他发现（未改代码，列入 P0/P1）

1. 当前工作树大量改动未 commit/push，远端 CI 未对发布代码运行（P0-5）。
2. 证书 7 天短周期、无到期告警（P1-1）。
3. C5 三项安全自动化测试缺失（P1-2）；C4 周期性故障演练未例行（P1-3）。
4. Spring Boot 仍为 3.4.5（P1-4）。

---

## 6. 风险登记复审（对照实施方案 §5）

| 风险 | 复审状态 | 说明 |
|---|---|---|
| Kafka 单节点副本 1 | 维持豁免（内测） | 归入 P1-5 单点项；对外若承诺高可用需多副本 |
| Redis 单点 | 维持豁免（内测） | 宕机快速失败不产生资损；对外复评 |
| JWT 2h 无 refresh | 已缓解（维持登记） | B4-3 改密吊销已上线并 e2e 验证；Redis 异常 fail-open、多实例需 `redis.enabled=true` |
| 管理端 CSRF 关闭 | 维持豁免 | 书面理由不变（SameSite=Lax + CORS 默认拒绝 + JSON body） |
| JDBC 内网明文 | 维持豁免 | MySQL 仅容器内网 + 3306 绑回环 |
| h5 token localStorage | 维持豁免 | CSP enforce 已生效兜底 |
| 本地存储卷 | 维持豁免 | B3-3 双实例前置项 |
| 演示支付无真实资金流 | **对外前必须解除** | 现为 P0-1；内测口径继续有效（不得对外承诺真实交易） |
| 演示数据保留 | 内测维持；对外前处理 | 现为 P0-3（对外前清库/替换） |
| 历史提交含上游演示凭据 | 维持（无轮换） | 4 命中均为 litemall 公开演示值（`docs/security/gitleaks-full-history-2026-12-21.md`） |
| 前端依赖 CVE | 已整改（已上线） | 评审发现 admin 新包此前只在本地、未上线 → 已部署并冒烟；3 项人工目检待做（P1-6） |
| 备份本机单副本 | 维持豁免（内测） | 对外正式运营前复评（P2） |
| **新增**：证书 7 天短周期无到期告警 | P1-1 | 至 2026-12-27；acme cron 在，但失败无告警 |
| **新增**：发布依赖手工 `.bak`、无不可变产物 | P0-4 | 12-01 原地覆盖事故的根治项 B3-2 仍未实现 |

---

## 7. 建议推进顺序

1. **立即（0.5 天）**：提交并推送当前工作树 → 确认 GitHub Actions push/PR 四 job 绿 + 手动触发 nightly `integration` 与 `security-scan`；登录后台完成 admin 目检 3 项（P1-6）。（P0-5）
2. **2–3 天（无外部依赖）**：B3-2 不可变产物发布 + 回滚规程入 README（P0-4）；C5 三个自动化测试（P1-2）；Spring Boot 3.4.x 补丁（P1-4）；证书到期告警或换 90 天证书（P1-1）。
3. **1 周内（可与内测并行）**：C4 三项月度演练补做（P1-3）；B5-3 收口（P1-7）；`PayConfigValidator` 单测（P2）。
4. **外部依赖到位后（商户号 / 域名 / 证书）**：A1 v3 接入 → 退款闭环 → 1 分钱全链路验收（P0-1）→ A2 资金对账（P0-2）→ A3-4 法务定稿/注销入口/演示数据替换（P0-3）→ 严格同网段独立压测机复测（P0-6 备注；2026-12-22 已完成独立公网直连 ≥1000 并发与 2C4G 口径）→ **评审 v2.1 复核 P0 归零 → 对外灰度**。
5. **高可用诉求确认后**：B3-3 双实例 + 共享存储 + 备份异地（P1-5 / P2）。

---

## 8. 证据索引

| 证据 | 内容 |
|---|---|
| `docs/ENTERPRISE-IMPLEMENTATION-PLAN-2026-12-21.md` | 评审基准：工作项 A1~A4 / B1~B5 / C1~C6、N1~N8、风险登记 |
| `docs/acceptance/loadtest-2026-12-21.md` | C3 压测报告（S1~S7、阶梯、soak、Agent、§7/§8 五项补测） |
| `docs/acceptance/prelaunch-hardening-2026-12-21.md` | B4-3 / B4-2 / A4 落地与服务器部署验收 |
| `docs/acceptance/b1-b2-agent-mysql-2026-12-21.md` | B1 Agent MySQL + B2 快照 cron 验收 |
| `docs/acceptance/server-ops-2026-12-21.md` | B3-1 TLS、C4 备份/告警/MySQL 重启、A3 openId 清洗 |
| `docs/acceptance/restore-drill-2026-12-21.md` | 首次备份恢复演练（本地隔离实例） |
| `docs/acceptance/ci-security-gate-2026-12-21.md` | C2 CI 门禁 + 依赖升级与 npm audit 0 + 待人工目检 3 项 |
| `docs/security/gitleaks-full-history-2026-12-21.md` | A3 gitleaks 全历史审计 |
| `docs/adr/ADR-001~005*.md` | B5-1 决策记录 |
| `deploy/cloud/README.md` §10 | C6 发布门禁（本次落档） |
| 本地复跑（2026-12-21） | `mvn -B -ntp -Pintegration verify` BUILD SUCCESS（单测 80 + 集成 9）；agent pytest 348 passed/2 skipped；admin build 24.80s；h5 build 7.08s；Edge 渲染冒烟通过 |
| 服务器实测（2026-12-21） | 11 容器 Up；`.env` 开关、crontab 3 条、证书 notAfter 2026-12-27、备份清单、MySQL binlog/挂载、库表计数、Prometheus 13 条规则 ok、nginx CSP enforce |