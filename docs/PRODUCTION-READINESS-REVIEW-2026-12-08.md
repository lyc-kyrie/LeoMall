# LeoMall 生产上线就绪评审（2026-12-08）

> 方式：源码与配置静态核查（未运行渗透测试/压测）。基线：`main` @ `3bec286`（含 S3 直传收口 4 提交）。
> 参照：`docs/AUDIT.md`（P0~P3 清单与修复记录）、`docs/PHASE2D-2E-CHECKLIST.md`（2E 执行清单）。
> 结论先行：**代码安全底子已经打好（P0 全修、P1/P2 绝大部分已修、Boot 3.4.5 + Security 6 + 观测底座就绪），但「能收钱、能传输加密、能恢复数据」三件生产必需的事还没落地。当前状态可以灰度演示，不可对外收款上线。**

---

## 0. 已核实修复到位的项（不再列为风险）

| 项 | 核实证据 |
|---|---|
| JWT 密钥外置、缺失拒启 | `JwtSecretInitializer` + compose `LEOMALL_JWT_SECRET:?` 必填 |
| 券归属/状态校验 + 原子核销 | `CouponVerifyService`、`markUsed` 条件更新 |
| 后台验证码 + 登录锁定 + 首登强制改密 | `AdminLoginGuard`；**服务端拦截已有** `AdminPasswordChangeRequiredInterceptor`（AUDIT 残留 1 已闭环） |
| 上传鉴权/白名单/nosniff/attachment | `WxStorageController`、`LocalStorage` 根目录边界 |
| Shiro→Security 6、路径语义统一 | `SecurityConfig`、方法级 `@PreAuthorize`；nginx 拦 `..;/` 编码变体 |
| Agent 全端点内部 token + 归属校验 + 回环自检 | `require_internal_token` 全局依赖 |
| CORS 白名单默认拒绝、Cookie SameSite=Lax | `CorsConfig`、`AdminSessionConfig` |
| submit 越权/现价复核/幂等键、领券分布式锁、短信三维风控 | `WxOrderService`、`CouponClaimLock`、`CaptchaCodeManager`（Redis 态） |
| 支付回调验签/幂等/金额 compareTo | `WxOrderService.payNotify:801-849`（`parseOrderNotifyResult` 内含验签） |
| chat 异步化 + 三层限流 + 熔断 | `DeferredResult` + `AgentChatGuard` + `AgentGateway`；nginx limit_req |
| 观测底座 O1~O7 | 8081 独立管理端口、JSON 日志 + traceId、9 条告警规则、nginx 404 收敛 |
| CI 真实跑测 | JDK17 `mvn verify`、前端 build、agent 导入冒烟；`maven.test.skip` 已删 |
| S3 直传收口（本轮） | policy eq key/type、HEAD 登记、key 唯一索引、gitignore 误伤解除 |

---

## 1. 上线阻断项（不解决就不能对外收款）

### B1 微信支付整段仍是演示占位，支付链路物理不可用 🔴
- 位置：`application-core.yml:70-78`
- 事实：`mch-id: 111111`、`mch-key: xxxxxx`、`key-path: xxxxx`（退款证书）、`notify-url: http://localhost:8080/...`；`app-id` 硬编码演示值。**这五项全部没有环境变量占位**（grep `MCH|NOTIFY_URL|KEY_PATH|WX_APP_ID` 在 yml/compose/.env.example 命中 0），P1-7 只收口了 app-secret。
- 影响：统一下单必失败（`ORDER_PAY_FAIL`）；即使商户号配对，notify-url 指向 localhost，微信回调永远打不进来 → 全部订单停在未支付，10 分钟后被扫描任务取消。退款（`AdminOrderService.refund:128`、`AdminAftersaleController.refund`）依赖商户证书，同样不可用。
- 另注：当前走微信支付 **v2 XML/MD5 签名**（weixin-java-pay 4.6 支持 v3），新商户号微信已主推 v3 + 平台证书，建议接 v3；v2 也可用但需确认商户号开通状态。
- 动作：五项改 env 必填（缺失拒启，参照 storage 的 require 模式）；申请真实商户号/证书；notify-url 用公网 HTTPS 域名；沙箱→1 分钱真实支付→退款全链路验收。

### B2 全站明文 HTTP，无 TLS/HSTS 🔴
- 位置：`deploy/cloud/nginx/leomall.conf:52`（仅 `listen 80`，443 是注释模板）；`.env.example` `PUBLIC_BASE_URL=http://你的服务器IP`
- 影响：登录密码、JSESSIONID、用户 JWT、支付相关数据全部明文过公网；中间人可接管会话。微信支付回调域名要求 HTTPS；微信 H5/公众号支付的授权目录也要求备案域名 + HTTPS。**没有域名和证书，B1 也无法验收。**
- 动作：域名备案 + 证书（G3）；80→301、HSTS；`PUBLIC_BASE_URL` 改 https；CSP 先 Report-Only（h5 token 在 localStorage，见 H4）。

### B3 数据库凭据与传输仍是开发默认 🔴
- 位置：`sql/leomall_schema.sql:6`（`'leomall'@'%'` / `123456`）；compose `MYSQL_APP_PASSWORD:-123456`、JDBC `useSSL=false&allowPublicKeyRetrieval=true&verifyServerCertificate=false`
- 事实：DDL 已去除（P2-12 已修）、MySQL 端口未映射宿主机（缓解），但弱口令默认值 + 账号来源不限 + 明文连接三项都在（G1/G2 未做）。`.env.example` 的 `MYSQL_APP_PASSWORD=123456` 会被照抄上生产。
- 动作：生产强口令（compose 改 `:?` 必填）；账号限定容器网段；G2 TLS 或至少确认 MySQL 仅容器内网可达并记录豁免理由；`.env.example` 默认值改占位文案。

### B4 Agent 数据面仍是 SQLite 双进程共享文件 🔴（启用 queue profile 时）
- 位置：`agent/app/infrastructure/settings.py:167-171`（`DATABASE_URL` 缺省 `sqlite+aiosqlite:///DATA_DIR/leomall.db`）；compose `agent-worker` 与 `agent` 共享 `agent-data` 卷
- 影响：`--profile queue` 上线即双进程写同一 SQLite → `database is locked`、会话/偏好丢失；重启丢内存态。D1/D2 均未做（清单明确未勾选）。商品快照仍靠 `package.ps1` 手动导出，改价后召回推已下架品。
- 动作：D1 切 MySQL/PG + Alembic；D2 快照定时同步 + 版本比对。若首期不开 queue/秒杀，可降级为「单进程 + 明确豁免」，但会话持久化仍需解决。

### B5 凭据轮换与存量数据清洗未执行（运维动作）🔴
- 事实：
  1. git 历史含 wx/COS 演示密钥与 DB 口令（P1-7 代码侧已收口，**轮换未做**，无 gitleaks 扫描记录）；
  2. **存量微信用户 openId 明文密码清洗无脚本**（P1-5 残留 1；`sql/migration/` 仅 3 个文件，无此项）——若带存量库上线，知道 openId 即可走 `/wx/auth/login` 接管账号；
  3. `leomall_data.sql` 仍含 `admin123`/`promotion123` 种子账号与 238 条演示商品、演示用户/地址/评论。首登强制改密已兜底弱口令，但演示数据是否清库需要明确决策。
- 动作：gitleaks 全历史扫描 → 轮换全部命中凭据；写 openId 壳账号密码重置迁移脚本；定「演示数据清理/保留」清单并在上线前执行。

### B6 无可靠备份与告警送达 🔴
- 事实：备份只有 README 里一条手工 `docker exec mysqldump` 命令 + 管理端手动触发的 `DbJob`（P2-5 已修实现但**无定时任务、无异地、无加密、无恢复演练**）；O6 的 9 条告警规则只在 Prometheus `/alerts` 页面可见，**compose 未配 Alertmanager/webhook**，凌晨出事没人知道；备份失败告警因无备份指标而缺位。
- 动作：cron 定时 mysqldump（--single-transaction）+ 校验 + 压缩加密传对象存储/异地 + 每月恢复演练；Alertmanager 接 IM webhook；补备份成功/失败指标。

---

## 2. 高危项（上线前强烈建议修复）

### H1 compose 传的 swagger 开关是已废弃参数，应用层文档实际开着 🟠
- 位置：compose `--swagger.production=true`（2A 前的旧参数，无代码消费）；`application.yml:25` `enabled: ${SWAGGER_ENABLED:true}` 默认 true。
- 影响：云端部署 `/v3/api-docs` 在应用层是开的，目前仅靠 nginx 404 遮蔽。任何绕过 nginx 的路径（内网横向、误映射 8080）即 API 全量泄露。AUDIT 2A 残留 6 早已点名，一直没改。
- 动作：compose 改传 `SWAGGER_ENABLED=false`（env），删旧参数。一行改动。

### H2 商品改价无审计记录 🟠
- 位置：`AdminGoodsService.update/create` 无 `logHelper` 调用；`LogHelper` 只覆盖订单操作与管理员管理。
- 影响：改价是最高资损敏感操作（配合 P1-6 复核前的历史订单、内部恶意），出事后无法追责。G3 验收明确要求「改价、退款、0 元单、权限变更落表」。
- 动作：goods update/create、coupon 变更、权限变更补 LogHelper；`leomall_log` 表已存在，成本低。

### H3 支付回调事务内同步发短信 🟠
- 位置：`WxOrderService.payNotify:885` `notifySmsTemplateSync(...)`（无 @Async，方法名即 Sync），且整个方法 `@Transactional`。
- 影响：短信开启后，短信网关慢/抛异常 → 回调超时或**整事务回滚**（钱已收、订单回到未支付）→ 依赖微信重试兜底；`orderSn.substring(8,14)` 对短订单号会越界。当前 `sms.enable=false` 时无影响，属「开启即踩」的埋雷。
- 动作：改 `notifySmsTemplate`（@Async 版本已存在）；substring 加长度防御。

### H4 CSP 未启用 + h5 token 在 localStorage + 存量富文本未清洗 🟠
- 事实：nginx 只有 nosniff/X-Frame-Options/Referrer-Policy；h5 token `localStorage`（`local-storage.js`）；6 处 `v-html` 无 DOMPurify。新入库富文本已有 jsoup 白名单消毒（P2-9），但**消毒上线前的存量 detail/topic 内容未回洗**。
- 影响：一旦任何 XSS（存量富文本、第三方脚本），token 直接可窃；无 CSP 兜底。
- 动作：存量富文本一次性回洗脚本；CSP Report-Only 两周→enforce（img-src 配合 S5）；token 迁 HttpOnly Cookie 属 2F 可延后，但 CSP 不能省。

### H5 Redis 无密码 + 单点 🟠
- 位置：compose redis 服务无 `requirepass`，`LEOMALL_REDIS_PASSWORD` 默认空。
- 缓解：端口未映射宿主机，仅容器内网。但同机任何容器/进程可读写会话、验证码、幂等键——等价于伪造管理员会话。
- 动作：`--requirepass ${LEOMALL_REDIS_PASSWORD:?}`；哨兵/集群已在清单豁免范围，单点可接受但要写进风险登记。

### H6 生产验收全部缺运行时证据 🟠
- 事实：S2（OSS SDK Java17 运行时）、S4~S7（前端直传/URL 兼容/迁移）、T4（7 条核心安全回归：并发领券/越权券/越权 cartId/库存并发/回调幂等/0 与 0.00）、D1/D2 均未完成；T4 的 7 条用例**至今没有自动化**，历史修复只做过一次性手工冒烟。
- 影响：券竞态、库存超卖这类资损路径的修复正确性没有可重复的回归保障；每次发版都在裸奔。
- 动作：T4 优先于一切新功能——Testcontainers 基类已就绪（T1），7 条用例是现成规格。

---

## 3. 中危项（上线后一个迭代内处理）

| # | 问题 | 位置/证据 | 建议 |
|---|---|---|---|
| M1 | JWT 2 小时过期、无 refresh/吊销，登出不失效旧 token | `JwtHelper:58`（2h）| 已列 2F 豁免；上线前至少把「改密/重置后旧 token 仍有效」写进风险登记 |
| M2 | Prometheus 只抓 backend，agent `/metrics` 无抓取 job；无 Alertmanager | `observability/prometheus.yml`、D4 残留 | 补 agent job + Alertmanager（并入 B6） |
| M3 | CI 无安全门禁：gitleaks / dependency-check / Trivy 均缺；agent pytest 288 过但未进 CI；无 integration job | `.github/workflows/main.yml` | 三个扫描 + `uv run pytest -q` + nightly `-Pintegration` |
| M4 | 存储生产形态未定：`active=local` + 容器卷，图片无异地副本；S7 迁移未做 | compose volume `./leomall/storage` | 首期可 local，但卷必须进备份范围；S2 真实 bucket 验证后再切 aliyun |
| M5 | 管理端 CSRF 关闭（SameSite=Lax + CORS 白名单兜底）| `SecurityConfig` | 记录为已接受风险；若后台独立域名上线需复评 |
| M6 | 邮件/短信/物流配置仍是演示值（`mch` 之外的 notify 段、express appId 等） | `application-core.yml:85-125` | 与 B1 一起收口成 env 必填或显式 disable |
| M7 | 单机 compose：MySQL/后端/Redis 同宿主机，无资源隔离与故障域；4C8G 跑全栈+观测栈偏紧 | compose mem_limit 合计 ~7G | 上线前压测一轮（jmeter 脚本已有）；至少 MySQL 数据卷独立磁盘 |
| M8 | `leomall-all-war` 模块仍保留外置 Tomcat 部署形态 | server 模块清单 | 生产只用 exec jar；war 模块标记 deprecated 或删除，减少维护面 |

---

## 4. 建议上线路径（依赖排序）

```
第 1 周（阻断项收口）
  B2 域名+证书+HTTPS ──┐
  B1 支付五项 env 化 ←──┘（notify-url 依赖 HTTPS 域名）
  B3 DB 强口令+来源限制（TLS 可暂缓，内网豁免要记录）
  B5 gitleaks+轮换+openId 清洗脚本+演示数据决策
  H1 swagger 开关（一行）
第 2 周（可运维）
  B6 定时备份+异地+Alertmanager
  H2 改价审计  H3 回调短信异步化  H5 Redis 密码
  H6/T4 七条资损回归用例自动化
第 3 周（灰度）
  B4 Agent D1（或单进程豁免决策）
  H4 存量富文本回洗 + CSP Report-Only
  1 分钱支付→退款全链路 + 压测 + 恢复演练 → 对外灰度
上线后一个迭代：M1~M8、S4~S7、D2、2F 认证重构
```

**最小可上线集合 = B1~B6 + H1**；其余项可作为已登记风险带上线，但 H6（资损回归）强烈建议进第 2 周。

---

## 5. 本评审未覆盖（需另行安排）

- 运行时渗透测试（越权/注入的实际利用验证）与压测容量结论；
- 真实微信商户号/支付沙箱联调（无凭据）；
- 依赖 CVE 扫描（需 dependency-check/Trivy 跑一遍，Boot 3.4.5 为 2025-04 版本，建议顺带升 3.4.x 最新补丁）；
- 前端构建产物与 npm 依赖审计（`npm audit`）。

---

## 6. 修复落地记录（2026-12-08 本轮，用户决策：B1 采用演示支付「下单即成功」）

### 已落地（代码/配置/脚本，测试全绿）

| 项 | 落地内容 | 位置 |
|---|---|---|
| B1（改演示支付） | `leomall.wx.pay-mock`（env `LEOMALL_PAY_MOCK`，compose 默认 true）：submit 任意金额直接走已支付分支（复用 0 元单后置路径，抽成 `completePayment`），payId 记 `MOCK-` 前缀；prepay/h5pay 同样直接标记已支付（覆盖开关开启前的未支付单）；管理端订单退款/售后退款跳过微信接口，refundContent 记 `MOCK-REFUND-`；商户号/密钥/回调/证书/app-id 全部外置 env（yml 保留演示默认，compose 不传空串避免 L6 覆盖问题） | `WxProperties`、`application-core.yml:68-83`、`WxOrderService`、`AdminOrderService.refund`、`AdminAftersaleController.refund`、compose |
| H1 | compose 删废弃参数 `--swagger.production=true`，改传 `SWAGGER_ENABLED`（默认 false，应用层直接关文档） | compose backend.environment |
| H2 | 商品创建/编辑/删除落 `leomall_log` 审计；编辑含改价前后零售价与上下架状态 | `AdminGoodsService`（logHelper） |
| H3 | 支付回调/0 元单/退款短信全部改 `@Async` 版本 `notifySmsTemplate`；`substring(8,14)` 收敛为 `OrderUtil.snSuffix`（短单号退化全串），新增 5 例单测 | `WxOrderService`、`AdminOrderService`、`AdminAftersaleController`、`OrderUtil` + `OrderUtilSnSuffixTest` |
| B3 | `MYSQL_APP_PASSWORD` compose 必填（`:?`，无 123456 默认）；新增 `db/init-app-user.sh` 首次初始化时用 env 口令 ALTER USER（拒绝 123456）；存量库整改脚本 | compose、`db/init-app-user.sh`、`sql/migration/20261208_app_user_password.sql`、`.env.example` |
| H5 | Redis 强制 `requirepass`（`:?` 必填）+ healthcheck REDISCLI_AUTH；agent-worker REDIS_URL 默认带口令；`.env.example` 指引 REDIS_URL 格式 | compose redis / agent-worker |
| B6 | `backup.sh`：一致性 mysqldump → gzip 校验（完整性 + Dump completed 标记）→ 保留期轮转 → 可选 rclone 异地 → 失败直推 Alertmanager；cron 安装说明；Alertmanager 容器（observability profile，127.0.0.1:9093）+ 配置模板；Prometheus 接 alerting 出口 | `deploy/cloud/backup.sh`、`observability/alertmanager.yml`、compose、prometheus.yml |
| M2/D4 残留 | Prometheus 补抓 agent:8000/metrics | prometheus.yml |
| H4（部分） | nginx 加 CSP **Report-Only**（server 级 + 静态 location 级，观察期不拦截） | nginx/leomall.conf |
| B5（部分） | 存量 openId 明文密码清洗 SQL（置 `!disabled!<id>` 非 BCrypt 串，matches 永假，微信登录不受影响）；演示数据清理**模板**（默认全注释，待业务决策） | `sql/migration/20261208_openid_shell_password_reset.sql`、`..._demo_data_cleanup_TEMPLATE.sql` |
| M3（部分） | CI：agent pytest 进门禁（本地 288 passed/2 skipped 复核）；gitleaks 增量密钥扫描 job | `.github/workflows/main.yml` |
| 打包链路 | package.ps1 补拷 init-app-user.sh / backup.sh（强制 LF）/ observability 目录 | util/package.ps1 |

验证：`mvn -pl leomall-core,leomall-admin-api,leomall-wx-api -am test` 全绿；`OrderUtilSnSuffixTest` 5/5；agent `uv run pytest -q` 288 passed/2 skipped；`docker compose config` 语法通过。

### 仍未落地（需外部输入或后续迭代）

- **B2 TLS/HTTPS**：需真实域名 + 备案 + 证书，nginx 443 模板已就绪（`leomall.conf` 尾部），取证后取消注释 + 80→301 + HSTS；`PUBLIC_BASE_URL` 改 https。
- **B4 Agent D1/D2**：SQLite→服务库迁移与快照自动同步未做；当前维持「单进程直跑（不开 queue profile）」形态作为已登记豁免，开 queue 前必须先做 D1。
- **B5 剩余**：git 历史 gitleaks 全量审计 + 凭据轮换（CI 只挡增量）；演示数据清理需业务拍板后启用模板。
- **B6 剩余**：Alertmanager webhook 占位地址必须换成真实接收端；cron 安装、rclone 异地、恢复演练是服务器上的运维动作。
- **H4 剩余**：存量富文本回洗脚本、CSP enforce、h5 token 迁 HttpOnly Cookie（2F）。
- **H6/T4**：7 条资损回归用例自动化未做（Testcontainers 基类已就绪）。
- **M1/M5/M6/M7/M8**：按第 3 节排期。
- 演示支付模式**无真实资金流**：上线对外只能是演示/内测口径；接真实支付时 `LEOMALL_PAY_MOCK=false` + 配齐商户凭据 + HTTPS 回调域名（B2 依赖）。