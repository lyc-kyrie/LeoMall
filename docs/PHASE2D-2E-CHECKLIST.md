# 阶段 2D / 2E 可执行清单

> 依据：`docs/AUDIT.md` 第十节（2A~2E 子阶段划分）、第十一节残留、`docs/DESIGN-2D.md` 执行记录。
> 核对日期：2026-12-08。核对方式：源码与配置静态检查 + 目录/依赖清点，**未改动任何代码**。
> 用法：本清单是执行计划与验收口径，不是代码变更；每项独立提交、独立验收、可单独回滚。

---

## 0. 先看结论：2D 已基本做完，2E 才是空白

| 子阶段 | AUDIT.md 记录 | 代码 / 文档实际状态 | 结论 |
|---|---|---|---|
| 2D Vue3 前端 | 只写到 2C，没有 2D 章节 | `admin/package.json` = Vue 3.5 + Element Plus 2.9 + Vite 5；`h5/package.json` = Vue 3.5 + Vant 4.9 + Vite 5；`docs/DESIGN-2D.md` 已记录 2D-1~2D-5 全部完成 | **已完成，只差收尾 3 项 + 回填审计** |
| 2E 对象存储/可观测性 | 第十节列为下一步；第十一节残留 3 把 Testcontainers 归入 2E | 全仓 `actuator / micrometer / prometheus / testcontainers` 命中 0；`storage.active: local`，图片仍走 `/leomall/wx/storage/fetch/` 由 BFF 代理；Agent 默认 SQLite；logback 纯文本；CI 无 gitleaks/依赖扫描/镜像扫描 | **未开始，需全量拆解** |

两个需要一并纠正的文档偏差：

1. AUDIT.md 第十二节只描述了同步 `/chat`，但代码里已有 `POST /leomall/wx/agent/chat/stream`（SSE，`WxAgentController:183`），nginx 也按流式配置了 `proxy_buffering off`。回填 2D 时应同时补这段现状。
2. AUDIT.md 第十一节把 Testcontainers 写进 2E，但没写 Agent 数据面、DB 治理/TLS。本清单按“可独立验收”把它们拆成 2E 的 5 条工作流（见第 3 节）。

---

## 1. 执行约定

- **一项 = 一个提交/PR**，标题带本清单 ID（如 `feat(obs): O2 业务指标埋点`），不混做。
- 每项动手前先记录基线（命令与输出），改完用该项“验收”复跑；基线不合格先修基线。
- 涉及接口契约的项（S3/S4、D1）必须先加**开关**，默认关闭，灰度验证后再改默认值。
- 后端改动一律 `mvn -B -ntp verify`；前端改动一律 `npm run build`；Agent 改动 `uv run pytest`。CI 与本地同命令。
- 本清单不含认证体系重构（access/refresh、jti 黑名单、MFA）、Redis 高可用、小程序归档，避免范围膨胀（见第 6 节）。

**开工前统一基线（先跑一遍，存档）**

```powershell
cd C:\Users\LIU\Desktop\LYCHome\LeoMall\server; mvn -B -ntp verify
cd ..\admin; npm ci --no-audit --no-fund --legacy-peer-deps; npm run build
cd ..\h5;    npm ci --no-audit --no-fund --legacy-peer-deps; npm run build
cd ..\agent; uv sync --frozen; uv run pytest -q
```

> 当前工作区还有未提交改动（`admin/src/views/login|profile/password|sys/admin.vue`、`AdminPasswordPolicy.java`、`AdminAdminController.java`、`AdminProfileController.java` 等，属改密策略那一轮）。**先收口再开 2E**，否则后续回归无法区分新旧问题。

---

## 2. 2D 收尾清单（预计 2~3 天）

- [ ] **2D-C1 回填 AUDIT.md「第十三节：2D 前端迁移记录」**
  - 落点：`docs/AUDIT.md`（只追加，不改历史章节）。
  - 内容：2D-1 h5 工程迁移 / 2D-2 首页分类搜索详情 / 2D-3 购物车结算我的 + AgentChat / 2D-4 admin 登录框架仪表盘 / 2D-5 列表表单 + AI 页；引用 `docs/DESIGN-2D.md` 与 `docs/design-shots/2d*` 截图；补 SSE `chat/stream` 现状。
  - 验收：第十三节存在，五个子期、验证命令、遗留 2 项齐全；与 `DESIGN-2D.md` 无冲突表述。

- [ ] **2D-C2 仪表盘「库存预警」待办卡（唯一有后端改动的小项）**
  - 背景：2D-5 已做待发货/待售后/AI 入口三卡，库存预警因“无现成端点”留白。
  - 后端：`AdminDashbordController`（`/leomall/admin/dashboard`）新增 `GET /stock-warning`，统计
    `leomall_goods_product` 中 `deleted=0 and number <= :threshold` 且关联商品 `is_on_sale=1 and deleted=0` 的货品数/商品数；
    阈值走配置 `leomall.dashboard.stock-warning-threshold`（env `LEOMALL_STOCK_WARNING_THRESHOLD`，默认 10）。
  - 前端：`admin/src/views/dashboard/index.vue` 增第 4 张待办卡，点击跳 `goods/list` 并带库存筛选；沿用 `checkPermission` 守卫。
  - 验收：手算 SQL 与接口返回一致；无权限账号不触发 506；阈值改 5 后数字随之变化。

- [ ] **2D-C3 PageHeader 组件与高频列表页接入（低优先，可延后）**
  - 现状：`admin/src/components` 下无 PageHeader，列表页仅靠面包屑定位。
  - 做法：新增 `components/PageHeader/index.vue`（标题 + 一句描述 + 右侧主操作插槽），先接 10 个高频页（goods/order/user/coupon/brand/category/topic/aftersale/agent sessions/agent stats）。
  - 验收：页面标题区高度一致；`npm run build` 通过；不改任何接口调用。

- [ ] **2D-C4 Token 硬编码审计（只出基线，不强制清零）**
  - 做法：检索 `admin/src`、`h5/src` 中 `#[0-9a-fA-F]{3,8}`、`rgb(`、`!important`，排除 `design/tokens.css`、`element-theme.scss`；结果写 `docs/DESIGN-TOKEN-AUDIT.md`（文件 + 行号 + 建议 token）。
  - 验收：基线文档生成；给出“清零/保留”两类判定；不引入 stylelint 阻塞 CI（可选后续）。

- [ ] **2D-C5 双端构建 + 本机联调回归**
  - 覆盖：admin 登录 → 强制改密 → 仪表盘 → 商品列表（238 条）→ 表单 sticky 条；h5 首页 → 详情 → 加购 → 结算 → 我的 → AgentChat（含 `/chat/stream`）。
  - 验收：两次 build 成功；浏览器控制台无 error/unhandledrejection；截图入 `docs/design-shots/2d-final-*`。

- [ ] **2D-C6 工作区改动收口**
  - 做法：把改密策略相关 6 个已改文件 + 3 个未跟踪 docs 单独评审提交；`git status` 只剩本轮 2E 分支内容。
  - 验收：`git status --short` 干净（或仅本清单文件）。

**2D 完成判据**：第十三节回填完成；库存预警卡有数；双端 build 通过；`git status` 干净。

---

## 3. 2E 主体清单

### 3.1 工作流 O：可观测性（先做，后续所有项都靠它量化）

- [x] **O1 接入 Actuator + Prometheus**
  - 依赖：`spring-boot-starter-actuator`、`micrometer-registry-prometheus`（Boot 3.4 BOM 管版本），加在两个可运行模块（`leomall-all`、`leomall-all-war`），不要加进父 POM 公共依赖。
  - 配置：`server/leomall-all/src/main/resources/application.yml`（war 同步）新增 `management.server.port=8081`、`management.endpoints.web.exposure.include=health,info,prometheus`、`management.endpoint.health.probes.enabled=true`；compose **不映射** 8081，仅容器内网；本机 dev 绑 `127.0.0.1`。
  - 验收：`curl http://127.0.0.1:8081/actuator/prometheus` 含 `jvm_memory_used_bytes`；`/leomall/actuator/**` 经 nginx 返回 404；8080 无 actuator 路径。
  - **完成记录（2026-12-08）**：端口 `LEOMALL_MANAGEMENT_PORT`（默认 8081）；实测 8081 `/actuator/health`、`/actuator/info` 200，`/actuator/prometheus` 346 行且带 `application="leomall"`；8080 `/actuator/health` = 404、`/leomall/wx/home/index` = 200；`mvn verify` 7 模块 SUCCESS。

- [x] **O2 业务指标埋点（MeterRegistry 构造注入，禁止静态单例）**
  - 订单：`leomall_order_submit_total{result=ok|reject|error}`、`leomall_order_submit_duration_seconds`（`WxOrderController.submit` 计时并按 errno 归类，不动事务分支）。
  - 优惠券：`leomall_coupon_mark_used_total{result=ok|conflict}`（`WxOrderService` 条件更新处）。
  - 支付：`leomall_pay_notify_total{result=ok|duplicate|amount_mismatch|not_found|conflict|sign_fail|bad_request}`（`WxOrderService.payNotify` 六个出口）。
  - 导购：`leomall_agent_chat_total{result=ok|timeout|busy|ratelimited|unlogin|bad_request|agent_error|error|client_disconnect}`、`leomall_agent_chat_duration_seconds`（同步/流式两个入口，`AtomicBoolean` 保证一轮只记一次）。
  - 认证：`leomall_login_failure_total{result=admin|wx}`（`AdminAuthController` 锁定/账号不可用/密码错/认证异常；`WxAuthController` 账号不存在/密码错）。
  - 熔断：`leomall_agent_circuit_open_total{result=open}`（`AgentGateway.ensureAvailable`）。
  - 统一出口：`leomall-core` 的 `LeomallMetrics`（`ObjectProvider<MeterRegistry>`，无 registry 时自动降级空操作；Counter 与 Timer 必须错名，Timer 统一 `<name>_duration`）。
  - 验收：`/actuator/prometheus` 能查到上述 family；跑一次下单/一次 chat 后计数 +1；标签基数 < 20。
  - **完成记录（2026-12-08）**：实测 `agent_chat{result=agent_error|unlogin}`、`order_submit{result=reject}`、`login_failure{result=wx}` 及对应 `_duration_seconds` 均出现；修复了首版 Counter/Timer 同名导致的 502（Micrometer `IllegalArgumentException`），修复后 chat 恢复 802 语义；`mvn verify` 7 模块通过。

- [x] **O3 结构化日志 + traceId**
  - `logback-spring.xml` 当前 `debug="true"`、纯文本、root=ERROR → 改：dev profile 保留彩色 pattern，prod profile 用 `logstash-logback-encoder`（JSON）；root 提到 INFO，`com.leomall` prod 用 INFO；保留 `error.log`。
  - 每条日志带 `traceId`（由 O4 的 tracing 自动写入 MDC；无 tracing 时用 Filter 生成 UUID）。
  - 验收：prod profile 启动后日志为单行 JSON，含 `traceId/level/logger_name/message`；手机号、openId 脱敏检查通过（关键字扫描日志无明文手机号）。
  - **完成记录（2026-12-08）**：`TraceIdFilter`（最外层，复用合法 `traceparent` 的 trace-id，否则生成 32 位 hex，响应头 `X-Trace-Id`）；dev pattern 形如 `15:10:05.903 [agent-chat-1] ERROR [4bf9…] c.leomall…`；prod 单行 JSON 含 `@timestamp/level/logger_name/thread_name/message/traceId/stack_trace`，并按 `LEOMALL_LOG_PATH` 滚动落盘（app/error，14/30 天）；`debug="true"` 与全包 DEBUG 已移除。`MdcThreadPoolExecutor` 在提交任务时复制 MDC，异步任务起始可带 traceId。

- [x] **O4 Java 侧链路追踪接入现有 collector**
  - 依赖：`micrometer-tracing-bridge-otel` + `opentelemetry-exporter-otlp`；`management.tracing.sampling.probability`（env，默认 0.1）。
  - 与 Agent 复用同一个 `OTEL_EXPORTER_OTLP_ENDPOINT`；BFF 调 Agent 时透传 `traceparent`（`AgentGateway` 加一个请求头），Agent 侧已有 OTel 中间件。
  - 验收：一次 `/wx/agent/chat` 在 Jaeger/Tempo 中看到 `BFF → Agent` 两段 span，父子关系正确；采样 0 时无 span 上报。
  - **完成记录（2026-12-08）**：两个运行模块引入 bridge + OTLP exporter；`management.tracing.sampling.probability=${LEOMALL_TRACE_SAMPLING:0}`（默认关，生产按需 0.1），`management.otlp.tracing.endpoint=${OTEL_EXPORTER_OTLP_ENDPOINT:…/v1/traces}`。BFF 在请求线程取 traceId、显式传入 `AgentGateway`（异步线程的 MDC 会在调用前被框架清空，不能依赖），`openPost` 发出 `traceparent: 00-<traceId>-<随机 span>-01`。实测假 collector 收到 1373 字节 OTLP 请求、假 Agent 收到与响应头一致的 traceId。

- [x] **O5 compose 增加 observability profile（内网，不对外）**
  - `deploy/cloud/docker-compose.yml` 增 `prometheus`、`grafana`（profile `observability`），挂 `deploy/cloud/observability/prometheus.yml` 与 `grafana/provisioning/`；端口只 `127.0.0.1` 或完全不映射。
  - 面板三块：JVM/HTTP（QPS、P95、5xx、连接池）、业务（下单成功率、券核销失败、支付回调失败、0 元单）、Agent（chat 各 result、耗时、熔断状态）。
  - 验收：`docker compose --profile observability up -d` 后 targets 全 UP；三块面板有真实数据；`docker compose config` 校验通过。
  - **完成记录（2026-12-08）**：新增 `prometheus`（v2.55.1，抓 `backend:8081/actuator/prometheus`，保留 15 天）与 `grafana`（11.2.2，数据源/面板全 provisioning，匿名与注册关闭）；两者端口只绑 `127.0.0.1:9090/3000`，管理端点不映射、不对外。面板 `leomall-overview`（uid 同名）含总 QPS、5xx 占比、chat P95、熔断次数、下单 result、导购 result、安全信号（登录失败/支付异常/0 元单）。`docker compose --env-file <校验用> --profile observability config -q` 通过；实测 Prometheus `/-/ready`=200 且加载 9 条规则，Grafana `/api/search` 能查到 `LeoMall 总览`。注：本机直连 Docker Hub 超时，镜像经 `docker.m.daocloud.io` 镜像源拉取后本地打 tag 验证。

- [x] **O6 告警规则（先 webhook，后接 IM）**
  - `observability/prometheus/rules/leomall.yml`：5xx 比例 >5%/5m、登录失败 >20/5m、0 元单 >0、支付回调失败 >3/5m、Agent 熔断开、chat P95 >30s、备份失败。
  - 验收：`promtool check rules` + `promtool test rules` 通过；人为触发一次 0 元单/熔断，webhook 收到消息（可用本地 echo 服务）。
  - **完成记录（2026-12-08）**：规则落在 `observability/rules/leomall-alerts.yml`（9 条：后端 down、5xx>5%、0 元单>0、登录失败 5m>30、支付回调异常 5m>3、下单拒绝率>30%、chat 错误率>20%、熔断打开、chat P95>30s；备份失败待备份任务产指标后补）。`promtool check rules` SUCCESS，`promtool test rules`（`leomall-alerts_test.yml`，0 元单与登录激增两组）SUCCESS。compose 未配 Alertmanager/webhook，告警目前只在 Prometheus `/alerts` 可见，接 IM 留待后续；0 元单指标已补 `leomall_order_zero_amount_total`（`WxOrderService` 在下单金额为 0 时计数）。
  - 注意：`prometheus.yml` 用显式文件名而非 `rules/*.yml` 通配，避免把 `*_test.yml` 当规则加载导致 Prometheus 起不来。

- [x] **O7 入口观测与文档路径收敛**
  - nginx：`/actuator`、`/v3/api-docs`、`/swagger-ui` 对外 404（即使 `SWAGGER_ENABLED` 误开）；access log 改 JSON（含 `$request_time`、`$upstream_response_time`、`$status`）。
  - 验收：外网 `curl -I /actuator/health` = 404；`/v3/api-docs/admin` = 404；access log 可被 jq 解析。
  - **完成记录（2026-12-08）**：`nginx/leomall.conf` 增 `location ^~ /actuator`、`/v3/api-docs`、`/swagger-ui` 一律 404，并定义 `leomall_json` 日志格式（time/remote/method/uri/args/status/bytes/request_time/upstream_time/trace_id/referer/ua），`access_log` 指向该格式。`nginx -t` 通过（需 `--add-host backend:127.0.0.1`，否则仅因 upstream DNS 报错）；容器实测 `/actuator`、`/actuator/health`、`/v3/api-docs`、`/swagger-ui/index.html` 均 404，日志行是合法单行 JSON 且带 `trace_id` 字段（静态请求为空、经后端请求由 `X-Trace-Id` 回填）。

### 3.2 工作流 S：对象存储与图片链路

- [x] **S1 存储选型与凭据收口**
  - 现状：`application-core.yml` 中 `storage.active: local`；`aliyun.accessKeyId: 111111 / accessKeySecret: xxxxxx`、`qiniu` 同样是占位值（P1-7 只清了 COS）。先定生产 provider（OSS 或 COS），其余模式标“仅兼容保留”。
  - 做法：AK/SK 全改 env 占位（`LEOMALL_OSS_ACCESS_KEY_ID` 等），无值且 `active` 指向该 provider 时启动失败；删除占位常量。
  - 验收：`grep -rn "111111|xxxxxx" server/*/src/main/resources` = 0；缺 env 启动报错文案明确。
  - **完成记录（2026-12-08）**：`storage.active=${LEOMALL_STORAGE_ACTIVE:local}`；aliyun 改 `LEOMALL_OSS_ENDPOINT/ACCESS_KEY_ID/ACCESS_KEY_SECRET/BUCKET`，qiniu 改 `LEOMALL_QINIU_ENDPOINT/ACCESS_KEY/SECRET_KEY/BUCKET`，COS 仍用已有 env。`StorageAutoConfiguration` 对选中的 provider 逐项 `require`，缺项抛 `IllegalStateException` 并指明 env key（如“缺少配置 LEOMALL_OSS_ACCESS_KEY_ID”）；新增 2 条单测覆盖“缺 AK 失败”与“local 零凭据启动”，`mvn -pl leomall-core -am test` 通过。storage 段已无 111111/xxxxxx 占位；全仓其余 `mch-id/mch-key/sms/express/mail` 仍是历史演示值（不属 storage，另案处理）。
  - **未决**：生产 provider 需用户拍板（OSS / COS）。S2-S7 依赖真实 bucket 与凭据，本轮未做真实上传验收，仅完成代码侧可离线部分。

- [ ] **S2 SDK 在 Java 17 + Boot 3.4 的运行时验证（AUDIT 残留 1）**
  - 用真实 bucket 跑 `store / loadAsResource / delete` 各一次（20MB 图 + 小图）；OSS 3.17.4、COS、qiniu 7.2.29 分别验证；失败则锁版本或换 SDK，并在 AUDIT 记录。
  - 验收：三项操作返回成功；对象在控制台可见；删除后 404；日志无 SSL/TLS 告警。

- [x] **S3 直传凭证端点（后端，OSS）**
  - `POST /leomall/wx/storage/sts`（`@LoginUser` + 限流，参照 `AgentChatGuard` 的每用户配额）：返回 `{provider, region, bucket, endpoint, keyPrefix, expireAt, credentials}`；key 前缀固定 `u/{userId}/{yyyyMM}/`；有效期 10 分钟；最小权限（仅 PutObject 到该前缀）。
  - `POST /leomall/admin/storage/sts`（`@PreAuthorize('admin:storage:create')`）。
  - 验收：未登录 501；不同用户前缀不同；凭证过期后上传 403；跨前缀 PutObject 被拒。
  - **完成记录（2026-12-08，代码侧）**：按已定 provider=OSS，实现 `DirectUploadService`：服务端用 bucket AK/SK 现签 **OSS PostObject** 临时策略（10 分钟，policy 锁 `starts-with $key` 前缀、`content-length-range 0..20MB`、`success_action_status=200`），前端无需 ali-oss SDK、也不接触长期密钥；未采用 STS AssumeRole（需要额外 RAM 角色与 STS SDK，当前无凭据无法验收）。新增 `POST /leomall/wx/storage/sts|register`（登录 + 前缀 `u/{userId}/{yyyyMM}/`）与 `POST /leomall/admin/storage/sts|register`（`admin:storage:create` + 前缀 `admin/{yyyyMM}/`）；登记校验前缀归属、图片后缀、≤20MB、`image/*`，并写 `leomall_storage`。开关 `LEOMALL_STORAGE_DIRECT_UPLOAD` 默认 false，关闭时端点返回 **505 直传未启用**，旧 multipart 完全不受影响。`DirectUploadServiceTest` 3 例覆盖开关、policy 条件/签名、伪造前缀/HTML/超 20MB 拒绝；`mvn -pl leomall-core -am test` 5/5 通过，wx/admin 编译通过。未登录返回 501 沿用现有 `ResponseUtil.unlogin()` 语义。

  - **评审修复（2026-12-08，S3 收口）**：policy 由 `starts-with $key` 收紧为 `eq $key` + `eq $Content-Type`（类型按后缀推导，不接受客户端声明），`content-length-range` 下限改 1，响应补 `success_action_status=200`；`issue()` 遇非法/缺失后缀直接 402，不再拼出 `...null` 的 key；登记改为先 `HEAD` 取 bucket 真实 size/type（新增 `AliyunStorage.statObject`），对象不存在或非 `image/*` 一律 402，前端自报 size/type 不再入库；`validateKey` 增加 `key≤63`、`type≤20` 长度校验（对应 `varchar(63)`/`varchar(20)`）；`leomall_storage.key` 加唯一索引（`sql/migration/20261208_storage_key_unique.sql`，先去重再建索引），并发登记撞唯一键后回查已写入记录幂等返回；前缀校验改为当月+上月两个候选，消除 UTC 月首跨月登记必失败的边界。`.gitignore` 第 19 行 `storage/` 后补 `!**/src/**/storage/`，解除对 java 包 `com/leomall/core/storage` 的误伤（否则该包新文件 `git add .` 静默不入库）。`DirectUploadServiceTest` 6 例（开关、policy 条件/签名、非法后缀、前缀/长度/非法字符、size/type 边界、跨月前缀），`mvn -pl leomall-core,leomall-admin-api,leomall-wx-api -am test -Dtest=DirectUploadServiceTest` 6/6 通过、三模块编译通过。

- [ ] **S4 双端改直传 + 登记回调（待凭据）**
  - h5 `src/api/api.js`（`StorageUpload`）与 admin `src/api/storage.js`（`uploadPath`，`el-upload` 需改 `:http-request`）先取 STS → PUT 到对象存储 → 调 `POST /leomall/{wx|admin}/storage/register` 登记 `leomall_storage`（服务端校验 key 前缀、大小 ≤20MB、后缀白名单、Content-Type 探针）。
  - 开关 `leomall.storage.direct-upload`（默认 false 走旧 multipart）；登记失败必须删除已上传对象，避免孤儿。
  - 验收：20MB jpg 直传 + 登记成功；伪造前缀登记被拒；断网重试无孤儿对象（bucket 列表比对）；开关 false 时旧链路可用。
  - **现状（2026-12-08）**：后端 `sts/register` 已就绪；admin 端 8 个页面仍用 `el-upload :action=uploadPath`（旧 multipart），改 `:http-request` 涉及 goods create/edit、brand、category、ad、topic、sys admin 等页面，且无 bucket 无法验收直传，故未改前端。h5 的 `StorageUpload` 常量当前无调用方。

- [ ] **S5 读取 URL 与兼容期**
  - `generateUrl` 直出 CDN/自定义域名（公共读 bucket）；私有读时改签名 URL（15 分钟）；旧 `/fetch/{key}` 保留至少 12 个月做兼容（历史订单、旧前端缓存）。
  - CSP 的 `img-src` 加入对象存储域名（与 G3 一起上线）。
  - 验收：新上传返回直连 URL 200 且 `Content-Type: image/*`；旧 URL 仍 200；私有 bucket 过期 URL 403、刷新后可读。

- [ ] **S6 图片处理流水线（先轻后重）**
  - 第一版用 OSS/COS 图片处理参数（`?x-oss-process=image/resize,w_480/format,webp`），不改存储结构；列表页 480、详情页 750/1080；`<img>` 带宽高防 CLS。
  - 第二版（可选）上传时生成 3 档衍生图并回写 key。
  - 验收：商品列表首屏图片体积下降 ≥50%；视觉无变形；原图仍可下载。

- [ ] **S7 存量迁移与回滚**
  - 脚本 `tools/migrate-storage.ps1`（或 .sh）：`storage/` 目录 → bucket（ossutil/coscli），DB `leomall_storage.url` 批量更新；先 dry-run + 备份表 `leomall_storage_bak_YYYYMMDD`；抽样 100 条校验可访问。
  - compose：生产 `LEOMALL_STORAGE_ACTIVE` 必填且禁止 `local`；本地 volume 保留一个迭代后移除。
  - 验收：抽样 100 条 200；回滚脚本能把 url 还原；迁移后新上传全部走直传。

### 3.3 工作流 T：Testcontainers 测试体系

- [x] **T1 依赖与基类**
  - `server/pom.xml` 加 `testcontainers-bom`（test scope）+ `mysql`、`redis`、`kafka` 模块；新增 `AbstractIntegrationTest`（`@SpringBootTest(webEnvironment = NONE)` + `@DynamicPropertySource` 注入容器地址），统一 `@Tag("integration")`。
  - **完成记录（2026-12-08）**：父 POM 引入 `testcontainers-bom 1.21.4`（1.20.4 在本机 Docker Desktop 29.8 上无法识别引擎管道，升版后正常）；新增 `leomall-test` 模块提供 `AbstractIntegrationTest`：MySQL 8.0 容器、initdb 挂 `sql/leomall_table.sql`、动态注入 `spring.datasource(.druid).*`、统一 `@Tag("integration")`。`-Pintegration -pl leomall-db -am verify` 实测 2/2 通过（约 21s/11s），默认 `mvn verify` 用 `excludedGroups=integration` 跳过。redis/kafka 模块暂未引入，等有对应集成用例再加。

- [ ] **T2 22 个被排除用例分类迁移**
  - **本轮进展（2026-12-08）**：`DbTest`、`DbConfigTest` 已迁为容器用例；其余 20 个保留排除。分类结论：容器可跑但需补种子数据/服务→`StockTest`、`MapperReturnTest`、`StatMapperTest`、`DbUtilTest`、`AsyncTest`、`TaskTest`、`PermissionTest`；外部密钥→`SmsTest`、`MailTest`、`ExpressTest`、`AliyunStorageTest`、`TencentStorageTest`、`QiniuStorageTest`、`CreateShareImageTest`；配置冒烟→`AdminConfigTest`、`CoreConfigTest`、`WxConfigTest`、`AllinoneConfigTest`、`DbConfigTest`（已容器化）；纯逻辑误排除→`BcryptTest`、`LocalStorageTest`（可直接放回 unit）。
  - 容器可跑（优先）：`DbTest`、`StockTest`、`MapperReturnTest`、`StatMapperTest`、`DbUtilTest`、`AsyncTest`、`TaskTest`、`PermissionTest`。
  - 需外部密钥（保留排除或 Mock）：`SmsTest`、`MailTest`、`ExpressTest`、`AliyunStorageTest`、`TencentStorageTest`、`QiniuStorageTest`、`CreateShareImageTest`。
  - 配置冒烟（改 `ApplicationContextRunner` 或 NONE 模式 + 容器）：`*ConfigTest`（Admin/Core/Db/Wx/Allinone）。
  - 验收：迁移清单逐项标注“已容器化 / 保留排除 / 已改冒烟”，无遗漏。

- [x] **T3 构建分层：单测与集成测分离**
  - `mvn test` 只跑 unit（<60s）；`mvn -Pintegration verify` 跑 failsafe + 容器用例；`server/pom.xml` 的 22 条 `<exclude>` 逐步删除，最终仅保留外部密钥类。
  - CI 增加 `integration` job（可 nightly 或 PR 标签触发）。
  - 验收：`mvn -B -ntp verify` 仍快速全绿；`mvn -Pintegration verify` 全绿；CI 两 job 时长记录。
  - **完成记录（2026-12-08）**：surefire 增 `excludedGroups=integration`，父 POM 新增 `integration` profile（failsafe，`groups=integration`、`**/*Test.java`、`failIfNoTests=false`）；`mvn -Pintegration -pl leomall-db -am verify` 2/2 通过。CI 尚未加 job（仓库无 CI 流水线文件），仅完成本地命令分层。

- [ ] **T4 核心安全回归用例（对应 P0/P1 漏洞）**
  - 并发 20 领券（限领 1）→ 仅 1 成功；同 `userCouponId` 二次下单 → 拒绝；他人 `userCouponId` → 拒绝；他人 `cartId` submit → 拒绝；库存并发 → 不超卖；支付回调重复 → 幂等；`0` 与 `0.00` → 行为一致。
  - 验收：上述 7 条全部自动化，失败信息可定位到接口与断言。

- [x] **T5 Agent pytest 存量 15 失败修复并纳入 CI**
  - 失败根因：夹具引用演示目录 P1001/P1006，实际加载 leomall 快照（`test_retrieval` 8 / `test_tools_and_eventbus` 3 / `test_usecases` 4）。
  - 做法：夹具改为按快照真实 goods_id 取数，或显式注入演示目录；修好后 CI 加 `uv run pytest -q` 门禁。
  - 验收：本地 `pytest` 0 失败；CI agent job 跑 pytest 通过。
  - **完成记录（2026-12-08）**：新增 `tests/catalog_fixtures.py` 构造 3 条稳定 leomall 商品（goods_id 1001~1003，覆盖露营灯/行李箱/毛巾），检索、工具、UseCase 三处夹具统一注入，不再依赖随机排序的 238 条快照或已删除的跨境目录。断言改为 leomall 语义：`hits[0].goods_id`、`filtered_out[*].goods_id`、`retail_price`、`currency=CNY`；`ship_to/landed_price` 类断言随契约移除，替换为 category_id / is_new 硬约束用例。演示订单闭环（`test_place_query_cancel_roundtrip`、`test_insufficient_stock_rolls_back`、`test_create_order_tool_and_error_path`）因 D3 下线且 Product 无 SKU，显式 `skip` 并注明原因。`uv run pytest -q` 实测 **288 passed, 2 skipped, 0 failed（14.2s）**。仓库暂无 CI 流水线文件，agent pytest 门禁待 CI 落地时接入。

### 3.4 工作流 D：Agent 数据面与快照一致性

- [ ] **D1 `DATABASE_URL` 切服务型数据库**
  - 现状：默认 SQLite（`agent/app/composition.py`），`SqlSessionStore` 依赖 `create_all` 建表，API 与 worker 双进程共享文件有写锁竞争。
  - 做法：MySQL（复用商城库独立 schema）或 PostgreSQL；用 Alembic 管理 4 张表（session state / conversation session / message / preference / demo order）；compose 注入 `DATABASE_URL`；SQLite 仅 dev。
  - 验收：双进程（agent + worker）并发写无 `database is locked`；重启后会话可恢复；`bootstrap_schema` 不再在生产执行。

- [ ] **D2 商品快照自动同步 + Qdrant 版本一致**
  - 现状：`leomall_catalog.json` 靠 `package.ps1` 手动导出、重启替换；`CATALOG_REFRESH_SECONDS=300` 只热加载 API 进程；Qdrant 重建仍手动。
  - 做法：后端提供导出端点或定时任务写共享卷/对象存储；agent 定时拉取并比对 `version/ETag`，变更才热加载；Qdrant 按版本号做增量 upsert，worker 进程同样刷新。
  - 验收：后台改价后 ≤ 1 个周期召回更新；Qdrant payload 版本与快照一致；快照为空时保留旧目录（P2-11 行为不回退）。

- [x] **D3 演示交易域隔离/下线**
  - `ENABLE_TRADE_TOOLS` 默认 0；`/commerce/orders/**`（查询/取消）改为只读或直接 404；文档明确“演示域，非真实交易”。
  - 验收：demo 下单/取消端点返回 403/404；真实商城下单链路无变化。
  - **完成记录（2026-12-08）**：`enable_trade_tools` 默认 False 已存在；查询/取消两个端点加 `require_trade_enabled` 依赖，开关为 0 时直接 404（`/commerce/orders/{id}` 与 `.../cancel`），无鉴权前置不受影响；真实下单仍走 wx BFF。

- [x] **D4 健康与指标补全**
  - `/health` 保持最小（P2-11 已完成）；`/health/detail` 增 DB/Qdrant/Redis 依赖状态；新增 `/metrics`（prometheus_client）或复用 OTel 导出，供 O5 抓取。
  - 验收：断 Redis/Qdrant 时 readiness 变红、liveness 仍绿；`/metrics` 可抓且含请求计数。
  - **完成记录（2026-12-08）**：新增 `/ready`（DB `select 1`、Redis ping、Qdrant `collection_exists` 任一失败 → 503；`/health` 仍只报 liveness），`/metrics` 按 Prometheus 文本格式输出 `leomall_agent_http_requests_total{method,path,status}`（FastAPI 中间件按路由模板聚合，无额外依赖）；`QdrantProductIndex` 增 `ping()`。`/health/detail` 原有 model/catalog/queue 信息保留，未再加 Qdrant 版本字段。O5 的 Prometheus 目前只抓 backend，agent 抓取待补 job。

### 3.5 工作流 G：数据库治理与传输安全

- [ ] **G1 账号来源限制与最小权限**
  - 现状：P2-12 已去 DDL；仍需限定 `'leomall'@'%'` 的来源（容器网段/内网段），新增只读报表账号（SELECT only）。
  - 验收：从非允许网段连接被拒；应用账号执行 DDL 失败；报表账号写操作失败。

- [ ] **G2 MySQL TLS + 应用侧证书校验**
  - `require_secure_transport=ON` + CA 挂载到 mysql/backend；JDBC 改 `useSSL=true&verifyServerCertificate=true`（当前 compose 里还是 `useSSL=false`）。
  - 验收：`SHOW STATUS LIKE 'Ssl_cipher'` 非空；JDBC 日志无 “SSL handshake failed”；去掉 CA 后启动失败（预期）。

- [ ] **G3 HTTPS/HSTS/CSP + 管理操作审计表**
  - nginx 启用 443 模板（`deploy/cloud/nginx/leomall.conf` 已留注释），80 → 301，加 HSTS；CSP 先 `Report-Only` 两周再 enforce（配合 S5 的 `img-src`）。
  - 审计：登录成功/失败、改价、退款、0 元单、权限变更落表，保留 180 天；与 O6 告警联动。
  - 验收：https 200 + HSTS 头；CSP 报告无高危违规；审计表可按操作人/时间检索。

---

## 4. 里程碑与顺序（单人估算）

| 里程碑 | 内容 | 工期 | 前置 |
|---|---|---|---|
| M0 | 2D-C1~C6 收尾 | 2~3 天 | 无 |
| M1 | O1~O4 观测底座 | 3~4 天 | M0 |
| M2 | O5~O7 面板/告警/入口 | 2~3 天 | M1 |
| M3 | S1~S5 直传与读取 | 5~7 天 | M1（要指标看效果） |
| M4 | S6~S7 图片与迁移 | 3~4 天 | M3 |
| M5 | T1~T5 测试体系 | 5~8 天 | M0（可并行） |
| M6 | D1~D4 Agent 数据面 | 5~7 天 | M3（对象存储就绪后快照可落桶） |
| M7 | G1~G3 治理/TLS | 3~5 天 | M2、M4 |

合计约 **5~6 周**；M5 与 M3 可并行（不同人/不同分支）。

---

## 5. 2E 总验收用例

| # | 用例 | 期望 |
|---|---|---|
| 1 | `curl 127.0.0.1:8081/actuator/prometheus` | 200，含 JVM 与业务指标 |
| 2 | 外网 `curl -I /leomall/actuator/health`、`/v3/api-docs/admin` | 404 |
| 3 | 一次 chat 追踪 | BFF→Agent 两段 span，traceId 贯通日志 |
| 4 | 人为 0 元单 / Agent 熔断 | 5 分钟内告警到达 |
| 5 | 20MB 图片直传 | 成功，DB 记录 url 直连 CDN |
| 6 | 旧 `/fetch/{key}` | 仍 200（兼容期） |
| 7 | 断网直传后重试 | bucket 无孤儿对象 |
| 8 | `mvn -Pintegration verify` | 全绿，含 7 条安全回归 |
| 9 | Agent 重启 | 会话/偏好不丢 |
| 10 | 后台改价 | ≤ 1 个刷新周期召回更新，Qdrant 版本一致 |
| 11 | MySQL 连接 | `Ssl_cipher` 非空，证书校验生效 |
| 12 | 管理端改价/退款 | 审计表有记录，CSP 无高危违规 |

---

## 6. 明确不纳入本轮（防止范围膨胀）

1. **认证体系重构**（短期 access + refresh、`jti` 黑名单、设备绑定、管理端 MFA）：AUDIT 阶段 2 第 2 项，建议单列 **2F**，它改的是登录契约，和 2E 的存储/观测无耦合。
2. Redis 哨兵/集群高可用（当前单容器可接受）。
3. `miniprogram/` 归档（P3-7，等用户决定）。
4. 前端再做一轮视觉迭代（2D 已完成，先验收）。
5. 秒杀链路扩容（Kafka 多副本）——独立容量项目。

---

## 7. 回滚与开关清单

| 项 | 开关/灰度 | 回滚方式 |
|---|---|---|
| O1 观测端点 | `management.endpoints...` 配置 | 删配置重启，无数据迁移 |
| O3 JSON 日志 | `SPRING_PROFILES_ACTIVE`（prod/dev） | 切回 dev pattern |
| S4 直传 | `leomall.storage.direct-upload=false` | 前端回旧 multipart + 保留 `/upload` |
| S5 URL | `generateUrl` 双写（新增 `url_direct` 列或后缀参数） | 回读 `url` 旧值 |
| S7 迁移 | 备份表 `leomall_storage_bak_*` | 脚本反向 UPDATE |
| T3 集成测 | `-Pintegration` profile | 默认 `mvn verify` 不受影响 |
| D1 DB | `DATABASE_URL` 回 SQLite（dev 数据） | 生产不可回退，需先备份 |
| G2 TLS | JDBC 参数 | 回 `useSSL=false`（仅应急） |

---

## 8. 附：常用验证命令

```powershell
# 观测
curl.exe -s http://127.0.0.1:8081/actuator/prometheus | Select-String 'leomall_'
docker compose --profile observability config

# 存储
ossutil ls oss://<bucket>/u/ --limit 10
curl.exe -I "<CDN_URL>"

# 测试
cd server; mvn -B -ntp -Pintegration verify
cd agent;  uv run pytest -q

# 前端
cd admin; npm run build
cd h5;    npm run build
```
