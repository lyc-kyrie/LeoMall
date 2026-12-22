# 生产环境直连容量复测（P0-6，2026-12-22）

> 对应上线评审 v2 P0-6「对外容量口径未实测」与 `loadtest-2026-12-21.md` §7-1 残留：
> 在独立主机上对生产 ECS 做 **≥1000 并发直连（非本机测试栈、非 SSH 隧道）** 复测，
> 并按生产规格（2C4G）给出目标 QPS / SLO 口径。
> 原始结果：`jmeter/run/prod-list-*.json`、`jmeter/run/prod-claim-edge-1000.json`、
> `jmeter/run/prod-list-samples.csv`；客户端：`jmeter/run/async_loadgen.py`。

## 1. 结论摘要

1. **≥1000 并发直连达标**：`GET /leomall/wx/seckill/list` 1000 并发（ramp 2s，预建 TLS 长连接）**1000/1000 HTTP 200 / errno=0**，0 错误；两次复测分别耗时 2.76s / 2.03s（吞吐 361.7 / 493.3 rps），p99 1.81s / 1.32s（闭式突发排队延迟，非常态延迟）。
2. **2C4G 生产持续容量口径（只读列表接口，走 nginx→Tomcat→Druid→MySQL）**：
   - 280.8 rps 60s：**16,987/16,987 成功，0 错误，p50 25.4ms / p95 49.7ms / p99 104.4ms**；
   - 347.4 rps 60s：0 错误但延迟拐点出现，p95 297.1ms / p99 752.6ms（末两个 10s 桶 p99 432ms→1468ms），CPU 采样最高 95%；
   - **建议对外 SLO：稳态 250 rps、P99 ≤ 150ms**（实测在 280 rps 仍满足，留约 10% 余量）；**不建议承诺 >300 rps**。
3. **1000 并发是当前 nginx 默认连接上限，不是后端 CPU 上限**：2000 并发时 523 个连接级错误（454 `eof-on-status` + 69 连接重置），nginx 日志 8 条 `1024 worker_connections are not enough, reusing connections`；后端全程 healthy、0 ERROR、0 5xx、内存未触顶。要稳定承载 >1000 并发需调大 `worker_connections`（或增加 nginx/实例）。
4. **秒杀 claim 入口 1000 并发由边缘限流兜底**：`POST /leomall/wx/seckill/claim/2`（使用旧测试 token，必然 401，不触库存/DB）1000 并发：**118 个到达后端返回 401(errno=501)，882 个被 nginx 返回 429**，0 个 5xx/连接错误，2.01s 内完成，p99 102.7ms；无任何业务数据改动（`leomall_coupon_user` 压测前后均为 2）。
5. **拓扑说明（重要）**：云主机（Ubuntu）到 ECS TCP connect 仅 ~0.3ms，但其出网被 Volcengine `alb-outbound-gateway` 接管 TLS（证书 `CN=default.domain`，响应 `server: envoy`），访问生产 API 出现 envoy 503 或落 HTTP 80 返回 301，无法稳定直连 HTTPS 压测；本次改用**本机 Windows（16 逻辑核）作为独立压测主机直连公网 `118.31.248.60:443`**（非本机测试栈、非 SSH 隧道）。探针 30 次：200/200/200…全 200，RTT min 24.1 / p50 26.7 / p95 34.7 / p99 118.8ms。**该主机与 ECS 不属于同一 VPC/同网段**，严格意义的「同网段压测机」仍属未满足项（见 §7）。

## 2. 测试环境与拓扑

| 项 | 值 |
|---|---|
| 生产 ECS | `118.31.248.60`（`iZbp1dojhtw2g9jmzqszy1Z`），2 vCPU / 3.6GB RAM，系统 load 基线 0.3–1.1 |
| 后端容器 | `leomall-backend`，`-Xms512m -Xmx1g`，mem_limit 1.5GB（memswap 3GB），healthy；健康检查期间 0 ERROR |
| Tomcat | `max-threads=400`、`max-connections=10000`、`accept-count=1000`、MBeanRegistry=true |
| Druid | `max=50`、`min_idle=10`、stat filter 开启（慢 SQL 2s） |
| nginx | `nginx:1.27-alpine`，`worker_processes auto`（=2 vCPU），默认 `worker_connections 1024`，HTTPS 443 + HTTP 80→301；mem_limit 128m |
| 数据面 | MySQL 8（leomall 库，1 个已结束秒杀活动 couponId=2，stock=19）、Redis、Kafka 均在 ECS 容器内网；`LEOMALL_SECKILL_ENABLED=true` |
| 压测机 | 本地 Windows 笔记本（独立主机，非 ECS、非测试栈），直连公网 118.31.248.60:443，无隧道；Python 标准库 asyncio 客户端 |
| 客户端能力 | `async_loadgen.py` 新增 `--tls`（不校验证书）、`--host-header`、`--preconnect`（压测前并发建连并统一计时）；`run` 支持 `--method GET --path ...` 复用只读接口；POST claim 仍走 `--tokens` + `X-Leomall-Token/X-Real-IP` |
| 压测时间 | 2026-12-22 14:12–14:20（UTC+8）；指标采样 5s 间隔（`prod-list-samples.csv`） |

### 2.1 被测接口与口径

- **只读容量接口**：`GET /leomall/wx/seckill/list`（公开、无需登录、nginx 秒杀限流键为空不受限）。链路：客户端 → 公网 TLS → nginx → Spring Boot/Tomcat → Druid → MySQL（`seckillCouponService.list()` + 每个活动 `couponService.findById()`，2 次 DB 查询；当前 1 个活动）。选择原因：可在**不写生产数据、不使用生产 JWT** 的前提下压满完整生产读链路，且对应首页秒杀展示真实流量。
- **秒杀交易入口**：`POST /leomall/wx/seckill/claim/2`。因生产仅有一个已失效的演示券且没有 1000 个生产用户 token，本轮仅使用旧本地测试 token（生产验签失败→401/errno=501）验证**边缘限流与连接层**，不触达 Redis Lua/DB/Kafka 写入。
- **客户端计时**：`--preconnect` 后统一开始计时；延迟含公网 RTT（p50 约 26.7ms 地板）。突发（closed）为闭式并发：1000 个连接同时发出、每连接 1 请求，因此 p99 包含服务端处理排队时间；长稳（paced）为每连接响应后 sleep pace_ms，实际速率 = workers / (pace + 平均响应)。
- **数据安全**：全程无写请求；压测前后 `leomall_coupon_user` 均为 2；后端日志 `since 06:10 UTC` 0 ERROR；nginx 窗口内 0 个 5xx（70,556×200、118×401、882×429，其余为静态/探针状态码）。

## 3. 突发容量（closed，预建连接，ramp 2s）

| 工况 | 完成/计划 | 成功 | 错误 | p50 | p95 | p99 | max | 耗时 | 吞吐 | 备注 |
|---|---|---|---|---|---|---|---|---|---|---|
| 500 并发 ×1 | 500/500 | **500** | 0 | 842.2ms | 1414.6ms | 1519.8ms | 1594.4ms | 2.54s | 197.1 rps | 全部 200/errno=0 |
| 1000 并发 ×1 | 1000/1000 | **1000** | 0 | 730.8ms | 1669.5ms | 1806.9ms | 1959.7ms | 2.76s | 361.7 rps | 全部 200/errno=0 |
| 1000 并发 ×1（复测，热态） | 1000/1000 | **1000** | 0 | 414.5ms | 1179.0ms | 1319.6ms | 1397.3ms | 2.03s | 493.3 rps | 全部 200/errno=0 |
| 2000 并发 ×1 | 2000/2000 | **1477** | **523** | 3779.1ms | 6392.0ms | 6709.3ms | 6885.5ms | 7.05s | 209.5 rps | 454 `eof-on-status` + 69 WinError 64；nginx `worker_connections` 上限 |

> 解释：500/1000 并发下客户端同时压入，Tomcat 400 工作线程 + accept 队列形成排队，所以 p99 秒级属预期；**无连接拒绝、无 5xx、无业务错误**。
> 2000 并发失败的根因证据：nginx 日志 `2026/12/22 06:12:46 [warn] ... 1024 worker_connections are not enough, reusing connections`（共 8 条），同时 ECS 后端 healthy、0 ERROR、后端日志无异常、内存未触顶（采样见 §5）。两个 worker × 1024 连接，且每条代理请求同时占用客户端侧与 upstream 侧 fd，实际同时可承载的客户端长连接约 1000 量级，与 1000 成功 / 2000 失败吻合。

## 4. 持续容量（paced，workers 固定、响应后 sleep，60s）

| 目标档位（workers×pace） | 实际吞吐 | 完成请求 | 错误 | p50 | p95 | p99 | max | 10s 分桶观察 |
|---|---|---|---|---|---|---|---|---|
| 50×1000ms（≈50 rps） | 47.6 rps | 2,904 | 0 | 27.8ms | 72.5ms | 109.8ms | 133.4ms | 全程平稳，首桶略高（冷启） |
| 50×500ms（≈100 rps） | 93.7 rps | 5,669 | 0 | 24.7ms | 42.1ms | 72.3ms | 276.8ms | 6 桶 p99 38–87ms |
| 50×333ms（≈150 rps） | 136.3 rps | 8,220 | 0 | 26.1ms | 42.1ms | 62.9ms | 284.1ms | 6 桶 p99 44–75ms |
| 100×500ms（≈200 rps） | 187.7 rps | 11,352 | 0 | 24.8ms | 37.0ms | 65.1ms | 279.8ms | 6 桶 p99 39–232ms（首桶冷启） |
| 150×500ms（≈300 rps） | **280.8 rps** | 16,987 | 0 | 25.4ms | 49.7ms | **104.4ms** | 268.3ms | 6 桶 p99 53–190ms；末桶 67ms |
| 200×500ms（≈400 rps） | 347.4 rps | 21,018 | 0 | 28.3ms | 297.1ms | **752.6ms** | 1519.4ms | 末两桶 p50 39.9/48.1ms、p99 432.3/1467.6ms，吞吐从 3700 降至 2737/10s → 达到拐点 |

> 实际吞吐低于 nominal（如 300→280.8、400→347.4）是 pace 模型在响应耗时后额外 sleep 导致；这是客户端模型的正常差异，不影响拐点判断。
> **容量结论**：2C4G 单实例对当前读接口的稳定上限约 **280 rps（p99 ≈104ms）**；从 300→350 rps 延迟开始非线性恶化（347 rps 时 p95 297ms、p99 753ms，CPU 采样 83–95%），**SLO 建议定为 250 rps / P99 ≤150ms**，扩容需线性评估但须在新规格复测。

## 5. 服务端指标采样（5s 粒度，ECS 本机采集）

采集脚本：`/tmp/p06_sample.sh`（采样 `/proc/loadavg`、`free -m`、`/proc/stat` CPU 差分、容器内 `/actuator/prometheus` 的 `process_cpu_usage`、`jvm_memory_used_bytes{area="heap"}`、`tomcat_threads_busy/current`、`druid_pool_active/waiting/idle`），原始 CSV 归档 `jmeter/run/prod-list-samples.csv`。

- **基线（压测前）**：load1 0.95–1.13，内存 used ~2.58GB / avail ~760MB，heap ~116MB，Tomcat current 10，Druid idle 10。
- **500/1000/2000 突发窗口**：load1 峰值 8.28（1min 均值，2000 并发后）；内存 used 2.62–2.72GB、avail 最低约 621MB；heap 峰值 213MB（限额 1024MB）；Tomcat current 最高 118（峰值瞬时 busy 45，5s 采样会低估短突发）；Druid active 最高 21 / 50、waiting 采样 0、idle 最低 9；无 OOM、无重启、无 5xx。
- **300 rps 档**：CPU 采样 7–78%（5s 平均，含采样器自身 `docker exec wget` 开销），JVM process_cpu 0.08–0.29（占全机 CPU 比例口径），load1 1.6–2.5；延迟仍稳定。
- **400 rps 档**：CPU 采样 56–95%，load1 升至 3.4–4.8；延迟出现拐点（p99 753ms）；内存/heap/连接池无异常，说明瓶颈为 2 vCPU 计算资源，而非内存或 DB 池打满。
- **收尾**：采样结束（14:20 后）ECS `docker ps` 全部 healthy；`curl https://127.0.0.1/leomall/wx/seckill/list` 200（13ms）；`free -m` available ~624MB（压测期间线程池保留导致可用内存较基线少约 140MB，属 Tomcat 线程池/连接池缓存，观察长稳即可）。

## 6. 秒杀 claim 入口 1000 并发（边缘限流验证）

`POST /leomall/wx/seckill/claim/2`，workers=1000、total=1000、ramp=2s、`--preconnect`、tokens 为 `jmeter/tokens.csv` 旧本地测试 token（生产验签失败，不会写库）：

| 指标 | 结果 |
|---|---|
| 完成请求 | 1000 / 1000，0 客户端错误 |
| HTTP 状态 | **118×401（errno=501 未登录） + 882×429（nginx 边缘限流）** |
| 延迟 | p50 30.4ms / p90 47.1ms / p95 76.3ms / p99 102.7ms / max 127.4ms |
| 耗时/吞吐 | 2.01s / 498.5 rps（含 429 即时返回） |
| 业务副作用 | 无：`leomall_coupon_user` 前后均为 2；`errno=0` 为 0；后端 0 ERROR |
| nginx 日志 | 882 条 `limiting requests, excess: 100.050 by zone "leomall_seckill"`，无 5xx / worker_connections 警告 |

结论：生产 `zone=leomall_seckill`（per-IP 50r/s、burst=100 nodelay）在 1000 并发冲击下正确削峰（仅约 118 个进入后端，其余 429 快速返回），保护了 Redis Lua/Kafka 写链路。

## 7. 目标 QPS / SLO 口径（2C4G 当前生产规格）

| 维度 | 当前可承诺口径 | 实测依据 | 备注/前提 |
|---|---|---|---|
| 只读列表接口持续容量 | **250 rps 稳态，P99 ≤150ms，错误率 0** | 280.8 rps 60s：0 错误、p99 104.4ms；347 rps 时 p99 753ms | 2C4G 单实例；含 nginx TLS 终结、MySQL 两次查询；不含大促缓存命中变化 |
| 读接口突发并发 | **1000 并发（ramp 2s）零错**；p99 ≤2s（闭式排队） | 1000/1000 两次；2000 并发因 nginx 连接上限失败 | 1000 并发已贴近 nginx 默认连接上限；>1000 需先调大 `worker_connections` 并复测 |
| 秒杀 claim 单 IP 入口 | **50 rps 持续 + 100 burst/秒级**（边缘限流设计值） | 1000 并发 118 放行 + 882 个 429；§8.3 415 req/s 测试 | 这是单 IP 防护口径，不是全站 claim 容量；多 IP 全站 claim 容量需专门压测（本轮未做生产写入） |
| 可用性 | 内测期单机 ≥99.5% | 全程 0 5xx、0 ERROR、无重启 | 单实例/单点风险见评审 P1-5 |
| 资源余量 | 当前 2C4G 内存约 620–760MB 可用；heap 峰值 213MB/1024MB | 采样 CSV | 不支持无上限并发；1000 并发以上需先解决 nginx 连接数并考虑升配/多实例 |

**对 A4 对外 SLO 表的修订建议**：把「秒杀突发与持续容量：16 核持续 850–1000 rps」改为分规格表述——生产 2C4G 单实例读链路 250 rps / P99≤150ms、1000 并发突发零错；16 核开发机 850–1000 rps 仅作扩容线性参考，不作为生产承诺。

## 8. 结论与后续动作

1. **P0-6 容量口径已实测归档**：独立主机直连公网 ≥1000 并发（1000/1000 零错）+ 60s 多档长稳 + 服务端采样 + nginx 边缘限流 1000 并发验证；2C4G 目标 QPS/SLO 已在 §7 给出。
2. **严格「同网段」复测仍缺**：本环境云主机被 Volcengine 出网网关 MITM（envoy 503/301），无法直连生产 443；本机直连属近距离公网（RTT p50 26.7ms）。如验收要求必须同 VPC，请提供阿里云同地域 ECS/ACK 压测 Pod 后再跑同一套脚本（约 5 分钟）。
3. **需排期的生产优化（本轮未改生产配置）**：
   - **nginx `worker_connections`**：默认 1024×2 worker 限制 ~1000 并发；建议在 `deploy/cloud/docker-compose.yml` 挂载自定义 `/etc/nginx/nginx.conf`（`worker_processes auto; worker_connections 4096;` 或更高），`nginx -t` 后 `docker compose up -d nginx` 重建，并复测 2000 并发；当前 `leomall-nginx` 仅 128m mem_limit，需同步评估。
   - **全站 claim 容量**：本轮因生产仅 1 个已结束演示券且无 1000 生产 token，未做真实 claim 写入压测；若对外承诺全站抢购容量，需在隔离测试券 + 多源 IP（多台压测机/多出口）下验证 Redis Lua/Kafka 落库链路（预计 2C4G 约 90–120 rps，基于单请求 ≈13ms CPU 估算，待实测）。
   - **2000 并发重测**：完成 nginx 连接数调优后再压 2000 并发，确认失败点迁移到后端 CPU 或内存，并据此决定升配/多实例阈值。
   - **监控告警复核**：现有 `LeomallTomcatThreadsHigh`（busy/max）、`LeomallDruidPoolWaiting`、`LeomallHttp5xxRateHigh` 在本轮均未触发（0 ERROR/0 5xx）；建议新增 nginx 连接数/worker_connections 告警（`nginx_upstream_*` 或日志告警）以提前发现 §3 的连接上限问题。

## 9. 证据归档

> 说明：`jmeter/run/` 在仓库 `.gitignore` 中，上述原始 JSON/CSV 与扩展后的客户端脚本保存在本机工作目录，不随提交入库；复现命令见文末。

| 文件 | 内容 |
|---|---|
| `jmeter/run/prod-list-500.json` | 500 并发闭式突发 |
| `jmeter/run/prod-list-1000.json` / `prod-list-1000-run2.json` | 1000 并发闭式突发两次 |
| `jmeter/run/prod-list-2000.json` | 2000 并发闭式突发（nginx 连接上限失败记录） |
| `jmeter/run/prod-list-paced-50/100/150/200/300/400.json` | 6 档 60s 恒定 pace 长稳 |
| `jmeter/run/prod-claim-edge-1000.json` | claim/2 入口 1000 并发边缘限流 |
| `jmeter/run/prod-list-samples.csv` | ECS 5s 粒度 CPU/内存/JVM/Tomcat/Druid 采样 |
| `jmeter/run/async_loadgen.py` | 支持 TLS/GET/预建连接的客户端脚本（已更新并归档） |

复现命令（本地独立主机直连生产）：

```powershell
python jmeter/run/async_loadgen.py probe --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --path /leomall/wx/seckill/list -n 30
python jmeter/run/async_loadgen.py run --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --method GET --path /leomall/wx/seckill/list --mode closed --workers 1000 --total 1000 --ramp 2 --preconnect --timeout 20 --out jmeter/run/prod-list-1000.json
python jmeter/run/async_loadgen.py run --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --method GET --path /leomall/wx/seckill/list --mode paced --workers 150 --pace-ms 500 --duration 60 --preconnect --timeout 20 --out jmeter/run/prod-list-paced-300.json
python jmeter/run/async_loadgen.py run --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --method POST --tokens jmeter/tokens.csv --coupon 2 --mode closed --workers 1000 --total 1000 --ramp 2 --preconnect --timeout 20 --out jmeter/run/prod-claim-edge-1000.json
```