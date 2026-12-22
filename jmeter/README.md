# 优惠券秒杀压测（JMeter 5.6.3 + 本机环境）

对应方案 `docs/SECKILL-INTEGRATION-PLAN.md` 第 12 章验收场景。
本机单机压测，目标是**正确性验收**（不超卖/限领/限流/幂等/最终一致），不是吞吐极限。

## 环境拓扑

| 组件 | 地址 | 说明 |
|---|---|---|
| 测试后端 | 127.0.0.1:8081 | `leomall-all-0.1.0-exec.jar`，秒杀开关开启 |
| 现有后端 | 127.0.0.1:8080 | 用户原有实例，**不动** |
| MySQL | 127.0.0.1:3306/leomall | leomall/123456 |
| Redis | 127.0.0.1:6379 | 无密码，`D:\redis\redis-cli.exe` |
| Kafka | 127.0.0.1:9092 | `D:\kafka_2.13-4.3.1`，KRaft 单节点 |
| JMeter | `D:\apache-jmeter-5.6.3` | Java 17 |

测试后端启动（pwsh，环境变量仅当前进程生效）：

```powershell
$env:SERVER_PORT='8081'
$env:LEOMALL_JWT_SECRET='<32位以上测试密钥>'
$env:LEOMALL_REDIS_ENABLED='true'
$env:LEOMALL_SECKILL_ENABLED='true'
$env:LEOMALL_PAY_MOCK='true'   # 压测不接真实支付；pay-mock=false 时 PayConfigValidator 会因演示商户凭据拒启
java -jar server\leomall-all\target\leomall-all-0.1.0-exec.jar
```

> N5 适配（2026-12-21）：秒杀限流 IP 解析改用 `IpUtil` 可信代理边界，压测脚本
> （`gen_jmx.py` 及重新生成的 s1/s2/s3a/s3b.jmx）经 **X-Real-IP** 注入模拟 IP
> （直连 8081 时回环对端属可信代理）；不再使用可被无条件信任的 X-Forwarded-For。

Kafka 启动（本机 bat 依赖 wmic 会失败，用 java 直启）：

```powershell
java -Xmx1G -cp 'D:\kafka_2.13-4.3.1\libs\*' kafka.Kafka D:\kafka_2.13-4.3.1\config\server.properties
```

## 测试数据

- `prepare-testdata.sql`：1000 用户 sk0001..sk1000（密码 user123）+ 券 901/902/903 + 活动。
  - 901：库存 100，限领 1（超卖场景）
  - 902：库存 500，限领 2（限领场景）
  - 903：库存 10000，不限领（限流场景）
- `gen_tokens.py`：批量登录 8081 生成 token CSV（tokens.csv / s2-users.csv / s3a-user.csv / s3b-users.csv）。
- `gen_jmx.py`：生成 4 个 JMX（Java 17 兼容，轮询用 `__groovy`）。

限流说明：拦截器信任 `X-Forwarded-For`。S1/S2 每用户独立 XFF IP（不触发 IP 限流，测真实抢购）；
S3a 单用户同 IP 测用户维度（5/s）；S3b 100 用户同 IP 测 IP 维度（50/s）。

## 场景与预期

| 脚本 | 并发 | 预期 |
|---|---|---|
| s1-oversell.jmx | 1000 用户×1 次，ramp 2s | 恰好 100 个 errno=0；其余 762；成功者轮询 15s 内全 SUCCESS；DB 901 记录=100、活动库存=0、Redis stock=0、无重复 claim_id |
| s2-limit.jmx | 20 用户×6 次，300ms 间隔 | 每用户恰好 2 个 errno=0，其余 763；DB 902 记录=40 |
| s3a-ratelimit-user.jmx | 同用户 30 并发 | ≈5 个通过，≈25 个 HTTP 429(errno 765) |
| s3b-ratelimit-ip.jmx | 100 用户同 IP 并发 | ≈50 个通过，≈50 个 HTTP 429 |

运行（在本目录）：

```powershell
& 'D:\apache-jmeter-5.6.3\bin\jmeter.bat' -n -t s1-oversell.jmx -l s1.jtl -Jsample_variables=username,errno,claimId,pollStatus
```

校验：`verify.sql`（MySQL）+ Redis：

```powershell
& 'D:\redis\redis-cli.exe' HGET 'leomall:seckill:{901}:info' stock   # 应为 0
& 'D:\redis\redis-cli.exe' HLEN 'leomall:seckill:{901}:claimed'      # 应为 100
```

## 手工场景（S5/S6/S7）

- **S5 投递失败回滚**：停 Kafka → 单用户 claim 903 → 生产端 30s 投递超时回调 →
  Redis stock 回补、流水 ROLLED_BACK、result=FAILED → 重启 Kafka。
- **S6 重复消费幂等**：取 S1 一个已 CONFIRMED 的 claimId，用 console-producer 重发同一条消息 →
  消费端日志"领取记录已存在"，DB 记录数不变。
- **S7 对账补偿**：压测收敛后 `leomall_reconciliation_log` 应全 MATCHED；
  可用 redis-cli 手工 HSET 一条 DEDUCTED 流水（无 DB 记录）→ 30s 内对账 REDRIVE → 消费端补单 → MATCHED。

## 实测结果（2026-12-01）

7 场景全部通过：S1 恰好 100/1000 成功无超卖（p50=13ms）、S2 每用户恰好 2 张、
S3a/S3b 限流精确命中 5/25 与 50/50、S5 投递失败 30s 回滚、S6 重复消费幂等、S7 对账 27s 补单。
完整验收表与调优发现见 `docs/SECKILL-INTEGRATION-PLAN.md`「压测验收记录」节。

注意：本机后台 shell PATH 缺 System32，kafka/jmeter 的 bat 会失败，一律用 java 直启
（JMeter：`java -jar D:\apache-jmeter-5.6.3\bin\ApacheJMeter.jar -n -t ...`）；
javac 编译 SendMsg.java 需 `-encoding UTF-8`。

## 清理

```sql
DELETE FROM leomall_coupon_user WHERE coupon_id IN (901,902,903);
DELETE FROM leomall_reconciliation_log WHERE coupon_id IN (901,902,903);
DELETE FROM leomall_seckill_coupon WHERE coupon_id IN (901,902,903);
DELETE FROM leomall_coupon WHERE id IN (901,902,903);
DELETE FROM leomall_user WHERE username LIKE 'sk%';
```

Redis：`DEL 'leomall:seckill:{901}:info' 'leomall:seckill:{901}:claimed' 'leomall:seckill:{901}:flow'`（902/903 同理）。
**键名含 hash-tag 花括号 `{901}`**（Redis Cluster 同槽设计），漏写花括号 DEL 不命中任何键，
会导致重启暖机跳过（warm 只加载缺失键）、库存/限领计数残留旧值。

## 异机复测（2026-12-21 晚，C3 验收 §7 五项）

压测客户端 `run/async_loadgen.py`（纯 Python 标准库 asyncio，无需 JMeter）：
先建立全部连接并等 `all_ready` 屏障后才开始计时（只计请求-响应延迟），支持 `GET list` 探针与固定头（`X-Leomall-Token`、`X-Real-IP`）的 claim 压测。

```powershell
python jmeter/run/async_loadgen.py probe --base http://127.0.0.1:8081/leomall --samples 60 --out run/probe.json
python jmeter/run/async_loadgen.py run --mode closed --base http://127.0.0.1:8081/leomall --workers 500 --total 500 --ramp 2 --tokens run/tokens.csv --coupon 903 --out run/b500.json
python jmeter/run/async_loadgen.py run --mode paced  --base ... --workers 100 --pace-ms 500 --duration 120 --tokens run/tokens.csv --coupon 903 --out run/paced100.json
```

**隧道拓扑**（云主机压测 → 经 ECS 跳板 → 本机 8081 测试栈）：
云主机 `ssh -N -i <key> -L 127.0.0.1:18082:127.0.0.1:18082 root@118.31.248.60`；
笔记本 `ssh -N -R 127.0.0.1:18082:127.0.0.1:8081 leomall-ecs`；
ECS `authorized_keys` 临时行 `restrict,port-forwarding,permitopen="127.0.0.1:18082" ssh-ed25519 AAAA…`，测完删除并清 `/tmp` 临时文件。

## 生产直连复测（2026-12-22，P0-6）

`async_loadgen.py` 已扩展支持 HTTPS 直连、GET 只读路径与预建连接计时（`--tls`、`--host-header`、`--preconnect`；`run --method GET --path ...`）。结果与容量口径见 `docs/acceptance/prod-loadtest-2026-12-22.md`，原始 JSON 为 `run/prod-list-*.json`、`run/prod-claim-edge-1000.json`。

```powershell
# 单机直连生产列表接口（1000 并发突发）
python jmeter/run/async_loadgen.py run --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --method GET --path /leomall/wx/seckill/list --mode closed --workers 1000 --total 1000 --ramp 2 --preconnect --timeout 20 --out run/prod-list-1000.json
# 恒定 pace 长稳（150 workers × 500ms ≈ 300 rps nominal）
python jmeter/run/async_loadgen.py run --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --method GET --path /leomall/wx/seckill/list --mode paced --workers 150 --pace-ms 500 --duration 60 --preconnect --timeout 20 --out run/prod-list-paced-300.json
# 秒杀 claim 入口边缘限流（--method POST 才会命中 claim 路径）
python jmeter/run/async_loadgen.py run --host 118.31.248.60 --port 443 --tls --host-header 118.31.248.60 --method POST --tokens tokens.csv --coupon 2 --mode closed --workers 1000 --total 1000 --ramp 2 --preconnect --timeout 20 --out run/prod-claim-edge-1000.json
```

**结果摘要**（归档 `run/offhost-*.json`、`run/diag-local-*.json`、`run/offhost_cpu.csv`，报告 §8.4）：

| 场景 | 结果 |
|---|---|
| 隧道地板（长连接 GET list，n=60） | p50 40.6 / p95 51.4 / p99 59.5 ms |
| 隧道 b500（500 并发×1，ramp 2s） | 500/500 零错，p50 360.4 / p99 622.0 ms，249.7 rps |
| 隧道 paced100（100 连接×500ms×120s） | 21,208 请求零错，p50 64.5 / p99 114.7 ms，无漂移 |
| 隧道 1000/2000 并发、p300 | 出现 `eof-on-status`（隧道通道建立失败，见下） |
| 本机直连轻客户端 500×4 / 1000×1 / 2000×1 / 300×20 | 全部零错，最高 **848.2 rps**（300×20，后端 ≈11.4/16 核，单请求 ≈13ms CPU） |

**隧道限制提示**：经 Windows 笔记本 OpenSSH `-R` 反向转发时，≥500 并发突发的部分连接会在隧道通道层失败
（ECS `auth.log`：`channel open failed: administratively prohibited`；笔记本隧道日志 `connect to 127.0.0.1 port 8081 failed: No error`），
后端日志无 ERROR、成功请求全部 errno=0；低并发（≤100 长连接）稳定。**≥500 并发的服务端天花板复测请用服务器同网段压测机直连，不要依赖反向隧道。**

**采集 CPU**（本机测试栈归因）：`Win32_PerfFormattedData_PerfProc_Process` 每秒采集 java 进程 `PercentProcessorTime`（除以 100 为「核」），两份 java 进程行会双写，统计按秒取 max；采样文件 `run/offhost_cpu.csv`。