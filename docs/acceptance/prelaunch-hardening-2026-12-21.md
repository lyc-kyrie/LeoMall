# 上线前收口包验收记录（B4-3 + B4-2 + A4，2026-12-21）

> 范围：实施方案排期第 4 周遗留的三项「上线评审前收口包」——① B4-3 用户端 JWT 吊销键；② B4-2 存量富文本回洗 + nginx CSP 切 enforce；③ A4 SLO 表 + Prometheus 告警规则。
> 结论：三项均已落地、单测/规则测试通过，并在本地与服务器（`root@118.31.248.60`，`/opt/leomall`）完成部署与端到端验证；服务器重启后 0 ERROR、健康检查 UP。

---

## 1. 变更清单

| 项 | 文件 | 说明 |
|---|---|---|
| B4-3 | `server/leomall-wx-api/.../util/JwtHelper.java` | 新增 `verifyToken(String)`（验签失败/畸形返回 null），`verifyTokenAndGetUserId` 委托它 |
| B4-3 | `server/leomall-wx-api/.../service/TokenRevocationService.java`（新建） | `leomall:jwt:revoked:<userId>` 存吊销时刻 epoch 秒（TTL `Duration.ofHours(2)`）；`revoke(userId)`、`isRevoked(userId, iatSec)`、`resolveUserId(token)`；坏键值保守按已吊销；`StateStore` 异常 fail-open 并节流 WARN(60s) |
| B4-3 | `.../annotation/support/LoginUserHandlerMethodArgumentResolver.java`、`.../config/WxWebMvcConfiguration.java`、`.../config/SeckillAccessInterceptor.java`、`.../config/SeckillWebMvcConfiguration.java` | 构造注入 `TokenRevocationService`；全仓仅这两处消费 token，统一走 `resolveUserId` |
| B4-3 | `.../web/WxAuthController.java` | `reset()`（短信验证码改密，用户端唯一改密入口；`resetPhone` 不改密）`updateById` 成功后 `revoke(user.getId())` |
| B4-3 | `server/leomall-wx-api/src/test/.../service/TokenRevocationServiceTest.java`（新建） | 8 条单测：无键放行/吊销后旧 token 拒/他人不受影响/新 iat 放行/同秒拒/非法空 token 返回 null/StateStore 异常 fail-open/坏键值按吊销/revoke 写键与 TTL/真实时钟 |
| B4-2 | `h5/src/views/items/{groupon,hot,new}/index.vue` | 3 处 `http://yanxuan.nosdn.127.net/...png` → `https://` |
| B4-2 | `deploy/cloud/nginx/leomall-shared.conf` | 两处（server 级 + 静态资源 location 级）`Content-Security-Policy-Report-Only` → `Content-Security-Policy`，注释更新；策略串保留 `script-src 'unsafe-inline' 'unsafe-eval'` 兼容 tinymce4/内联产物 |
| B4-2 | `server/leomall-admin-api/.../maintenance/RichTextBackwashRunner.java`（新建） | `ApplicationRunner`，属性 `leomall.maintenance.richtext-backwash=off|dry-run|apply`（缺省 off 零影响）、`leomall.maintenance.exit-after-backwash=true`；目标表 `leomall_goods.detail` / `leomall_topic.content` / `leomall_notice.content`；**dangerous-only**：仅命中危险特征（`<script>/<iframe>/<object>/<embed>/<svg>/<form>/<base>/javascript:/vbscript:/data:text/html`、`on*` 事件属性白名单）的行调用 `RichTextUtil.clean` 落库，其余计 `normalizableSkipped` 不改数据（防止全量归一化改坏 litemall `_src`/`<video>` 演示数据） |
| B4-2 | `server/leomall-admin-api/src/test/.../maintenance/RichTextBackwashRunnerTest.java`（新建） | 3 条单测：危险特征识别（script/onerror/javascript:/iframe/svg/大写 ONCLICK/data:text/html）、演示形态不危险、普通富文本/`only =`/`online =` 不误报 |
| A4 | `deploy/cloud/observability/rules/leomall-alerts.yml` | 新增 `leomall-slo` 组 4 条 warning 规则（共 13 条）：`LeomallSeckillClaimLatencyHigh`（claim P99 > 0.1s for 5m）、`LeomallTomcatThreadsHigh`（busy/max > 0.85 for 5m）、`LeomallDruidPoolWaiting`（>0 for 2m）、`LeomallDruidPoolActiveHigh`（active/max > 0.85 for 5m） |
| A4 | `deploy/cloud/observability/rules/leomall-alerts_test.yml` | 追加 3 个 promtool 用例（Druid waiting 告警、Tomcat 90/400 不告警、秒杀 P99=0.199s 告警） |
| A4/文档 | `deploy/cloud/README.md`、`README.md`、`docs/ENTERPRISE-IMPLEMENTATION-PLAN-2026-12-21.md`、`RichTextBackwashRunner.java` 注释 | §6 回洗运维行、§8 边界（JWT/CSP）、§9 SLO 表；根 README 安全/SLO 小节；实施方案 A4/B4 状态块、风险登记、V11；修正松绑定环境变量名注释为 `LEOMALL_MAINTENANCE_RICHTEXTBACKWASH` / `LEOMALL_MAINTENANCE_EXITAFTERBACKWASH`（仅注释改动，不影响已打 jar 行为） |

---

## 2. 构建与单测

| 项 | 结果 |
|---|---|
| `mvn -pl leomall-wx-api,leomall-admin-api -am test` | 全绿：leomall-db 8、leomall-core 38、leomall-wx-api 22（含 `TokenRevocationServiceTest` 8）、leomall-admin-api 9（含 `RichTextBackwashRunnerTest` 3） |
| `mvn -pl leomall-all -am package -DskipTests` | BUILD SUCCESS；`server/leomall-all/target/leomall-all-0.1.0-exec.jar` = 108,196,413 B，sha256 `4fb702e88e85c235100852183471874998d7636c7152d249e2d1b3cf014b70cb` |
| `h5: npm run build` | `✓ built in 7.08s`；`dist/index.html` 存在；`dist/static/*` 中 `http://yanxuan.nosdn.127.net` 命中 **0**、`https://yanxuan.nosdn.127.net` 命中 **3** |
| promtool（本地 docker `prom/prometheus:v2.55.1`，需 `--entrypoint promtool`） | `check rules` → `SUCCESS: 13 rules found`；`test rules` → `SUCCESS` |

---

## 3. 本地验证

### 3.1 富文本回洗（本地 MySQL 127.0.0.1/leomall）

- 先 `mysqldump` 备份三表（工作区 `richtext-backup-before-20261221.sql`，1,482,326 B）。
- 本地规模：`leomall_goods.detail` 非空 170 / `leomall_topic.content` 20 / `leomall_notice` 0。
- `dry-run`：`scanned=190 dangerous=0 normalized=0 updated=0 normalizableSkipped=190`（不写库）。
- **脏行正向路径**：临时备份 id=1006002 行并把 `detail` 改为含 `<script>/onerror` 等脏 HTML（94 字符）→ `apply` 日志 `dirty leomall_goods.detail id=1006002 len 94 -> 36`、`dangerousChanged=1 updated=1 normalizableSkipped=169` → 落库结果 `<p>hi</p><img src="https://x/y.png">`（script/事件属性去除、img 保留）→ 从备份表还原（长度恢复 7193）并 `DROP` 临时表。
- 全量 `apply`：`scanned=190 dangerous=0 updated=0`；`normalizableSkipped=190` 表明 190 条 litemall 演示富文本虽有格式差异但无危险特征，按设计不修改。

### 3.2 JWT 吊销（本地 HTTP，Redis enabled，端口 18081/18082）

| 步骤 | 结果 |
|---|---|
| `POST /leomall/wx/auth/register`（Redis 预置验证码键） | errno=0，token T1 len=229，uid=2032 |
| `GET /leomall/wx/auth/info` + T1 | errno=0，mobile=13900000001 |
| `POST /leomall/wx/auth/reset`（新验证码 + 新密码） | errno=0 |
| Redis `leomall:jwt:revoked:2032` | exists=1，value=`1797838310`（epoch 秒），TTL=`7200` |
| 旧 T1 调 `/auth/info` | **errno=501 请登录** |
| 等待 1.5s 后新密码 `/auth/login` → T2；T2 调 `/auth/info` | 登录 errno=0；T2 info errno=0 |
| 伪造 token `bad.token.value` | errno=501 |
| 清理 | 删除临时用户与 `leomall_coupon_user`、Redis 吊销键/验证码键；`exists=0`、user_rows=0 |

---

## 4. 服务器部署与验证（`/opt/leomall`）

### 4.1 文件替换与备份

| 对象 | 新文件 | 服务器备份 | 结果 |
|---|---|---|---|
| 后端 jar | `leomall/leomall.jar`（size 108,196,413，sha256 `4fb702e8…70cb`） | `leomall/leomall.jar.bak-20261221-1535`（旧 jar size 108,186,508） | `cat new > target` 原子内容替换，sha256 与本地一致 |
| nginx 共享配置 | `nginx/leomall-shared.conf`（6,466 B，CSP enforce 2 处、Report-Only 0 处） | `nginx/leomall-shared.conf.bak-20261221-1535`（旧 6,301 B） | 原地覆盖保持 bind inode（654349），`docker exec leomall-nginx nginx -t` 成功 |
| 告警规则 | `observability/rules/leomall-alerts.yml`（13 条）、`leomall-alerts_test.yml` | `*.bak-20261221`（12-08 旧版） | 容器内 `promtool check rules` → `SUCCESS: 13 rules found`；`promtool test rules` → `SUCCESS` |
| h5 静态产物 | `/opt/leomall/www/h5`（新构建，http 外链 0 / https 3） | `/opt/leomall/backups/www-h5-20261221-1536.tar.gz`（388,340 B） | 先解压到 `h5.new` 校验 `index.html`，再 `rsync -a --delete` 同步 |

### 4.2 backend 重建

- `docker compose up -d --build backend` → 镜像重建、容器重建，约 33s 后 `healthy`；启动日志 `Started Application in 25.321 seconds`，部署后 `docker logs … | grep -c " ERROR "` = **0**。
- `docker exec leomall-nginx wget -qO- http://backend:8081/actuator/health` → `{"status":"UP","groups":["liveness","readiness"]}`。
- `leomall-backend / mysql / redis / nginx / prometheus` 均 Up，无异常重启。

### 4.3 nginx CSP enforce 响应头（reload 后实测）

`docker exec leomall-nginx nginx -s reload` 后（新 worker 接管，旧 worker 排空瞬间可能仍见旧头，约 1s 后复查）：

| 路径 | HTTP | Content-Security-Policy |
|---|---|---|
| `https://127.0.0.1/` | 200 | `content-security-policy: default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; font-src 'self' data:; connect-src 'self'; frame-ancestors 'self'; base-uri 'self'; object-src 'none'` |
| `/index.html` | 200 | 同上（enforce） |
| `/admin/` | 200 | 同上（enforce） |
| `/static/brand-CnOdMwkx.css`（静态正则 location） | 200 | 同上（enforce） |
| `/leomall/wx/catalog/index`（API 反代） | 200 | 同上（enforce） |
| 公网 `https://118.31.248.60/` | 200 | 同上（enforce） |

所有路径均**不再出现** `content-security-policy-report-only`；HSTS 仍在。

### 4.4 Prometheus 规则热加载

- `POST http://127.0.0.1:9090/-/reload` → HTTP 200；日志 `Completed loading of configuration file`。
- `/api/v1/rules`：`leomall-agent` 3、`leomall-availability` 2、`leomall-business` 4、`leomall-slo` 4，共 **4 组 13 条，health 全部 `ok`**。

### 4.5 服务器存量富文本回洗（一次性容器）

服务器宿主机无 JDK，用 `docker compose run --rm --no-deps -T backend` 透传启动参数（必须 `< /dev/null`，否则 `-T` 容器会消费 SSH `bash -s` 管道 stdin 导致后续脚本不执行）：

- `dry-run`：exit=0，`leomall_goods.detail scanned=170 dangerousChanged=0`；`leomall_topic.content scanned=20 dangerousChanged=0`；`leomall_notice.content scanned=0`；`done mode=dry-run scanned=190 dangerous=0 normalized=0 updated=0 normalizableSkipped=190 (dry-run, not written)`。
- `apply`：exit=0，`done mode=apply scanned=190 dangerous=0 normalized=0 updated=0 normalizableSkipped=190` → 服务器存量数据**无历史危险富文本，零写入**（幂等）。

### 4.6 服务器 JWT 吊销端到端（临时用户，经公网 HTTPS 入口）

| 步骤 | 结果 |
|---|---|
| 注册临时用户 `jwtck_e2e01`（Redis 预置验证码键，nginx → backend） | errno=0，token T1 len=225，uid=3 |
| T1 调 `/auth/info` | errno=0，mobile=13900009999 |
| `/auth/reset` 改密（新验证码 + `NewPass@67890`） | errno=0 成功 |
| Redis `leomall:jwt:revoked:3` | exists=1，value=`1797838794`，TTL=`7200` |
| 旧 T1 调 `/auth/info` | **errno=501 请登录** |
| 等 1.3s 后用新密码登录 → T2；T2 调 `/auth/info` | 登录 errno=0；info errno=0，mobile=13900009999 |
| 伪造 token | errno=501 |
| 清理 | 删除临时用户及 `leomall_coupon_user`、Redis 吊销键/验证码键；`revoked_exists=0`、`user_rows=0` |

---

## 5. 回滚方式

| 项 | 回滚 |
|---|---|
| 后端 jar | `cp /opt/leomall/leomall/leomall.jar.bak-20261221-1535 /opt/leomall/leomall/leomall.jar && cd /opt/leomall && docker compose up -d --build backend` |
| nginx CSP | `cat /opt/leomall/nginx/leomall-shared.conf.bak-20261221-1535 > /opt/leomall/nginx/leomall-shared.conf && docker exec leomall-nginx nginx -t && docker exec leomall-nginx nginx -s reload` |
| h5 静态 | `rm -rf /opt/leomall/www/h5 && tar -xzf /opt/leomall/backups/www-h5-20261221-1536.tar.gz -C /opt/leomall/www` |
| 告警规则 | 用 `.bak-20261221` 覆盖回 `observability/rules/` 后 `POST http://127.0.0.1:9090/-/reload` |

---

## 6. 已知边界与残留

1. **CSP**：保留 `script-src 'unsafe-inline' 'unsafe-eval'`（tinymce4 与打包内联脚本依赖），本次 enforce 只拦截非白名单源/对象嵌入/框架嵌套等；去内联需前端后续重构。
2. **JWT 吊销**：用户端唯一改密入口为 `/wx/auth/reset`（`register` 为新用户无旧 token、`resetPhone` 只换手机号）；`StateStore` 异常时 fail-open（可用性优先，期间旧 token 不会被拒）；吊销键 TTL 2h 与 JWT 寿命一致；多实例部署须 `leomall.redis.enabled=true`。
3. **回洗**：dangerous-only 设计有意保留格式差异（`normalizableSkipped`）；若未来新增危险特征需同步更新 `RichTextBackwashRunner.isDangerous` 与单测。
4. **告警阈值**：`leomall-slo` 组为容量/延迟预警，不自动扩缩容；对外承诺前仍需在服务器同网段压测机直连复测 ≥1000 并发（见 `docs/acceptance/loadtest-2026-12-21.md` §7-1 残留）。
5. 上线评审 v2 已于 2026-12-21 完成（见 `docs/PRELAUNCH-REVIEW-V2-2026-12-21.md`）：内测 GO / 对外正式灰度 NO-GO；B3-2 发布不可变产物、B3-3 双实例、C4 例行演练、A1/A2 等遗留项以评审 v2 §2/§7 为准。