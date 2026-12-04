# LeoMall 高并发秒杀与缓存治理集成方案

> 参考项目：`C:\Users\LIU\Desktop\hm-dianping`（黑马点评 Lifepulse 改造版）
> 目标项目：`C:\Users\LIU\Desktop\LYCHome\LeoMall`
> 文档性质：**设计方案，不包含任何已执行的代码改动**。所有结论均基于对两个项目源码的完整阅读，关键事实附源码定位。
> 撰写日期：2026-11-30

---

## 0. 结论摘要

1. hm-dianping 的四套机制（秒杀链路 / 消息可靠性 / 对账闭环 / 多级缓存）**可以整体移植到 LeoMall**，但不能照抄：两者存在 **Spring Boot 2.x → 3.4.5、MyBatis-Plus → 原生 MyBatis、long 雪花 ID → Integer 自增主键、单人单券 → 限领 N 张** 四类硬性差异，方案中已逐一给出适配设计。
2. LeoMall 已具备可复用的地基：`StateStore` 抽象（Redis 可开关）、`CouponClaimLock` 领券锁、下单 SETNX 防重、优惠券原子核销。本方案是**在现有"锁 + 事务复查"路径之上叠加一条高并发旁路**，而非推翻重写；功能开关关闭时行为与现状完全一致。
3. 秒杀的业务载体建议映射为**限量优惠券抢购**（`leomall_coupon` + 新增秒杀活动表），落库目标是 `leomall_coupon_user` 领券记录而非订单表，对账三方相应调整为「Redis 扣减流水 ↔ 领券记录 ↔ 对账日志」。
4. hm-dianping 源码中**未找到**项目简介里提到的"优惠券订阅、买家榜单"实现（全量文件清单中无 Subscribe/Rank 相关类），第 8 章按需求语义给出原创设计，而非移植。
5. 建议按 A→F 六个阶段实施，A/B/C/D 为一条完整闭环（先跑通秒杀 + 最终一致性），E（缓存）与 F（运营）可并行或延后。

---

## 1. 两项目事实对比

### 1.1 hm-dianping 已实现机制（源码定位）

| 机制 | 关键实现 | 源码位置（`src/main/` 下） |
|---|---|---|
| 访问前置校验 + 限流 | 登录校验 → IP 维度 → 用户维度，固定窗口 Lua 计数，429 响应 | `java/.../utils/SeckillAccessInterceptor.java`、`RateLimiter.java`、`resources/rate-limit.lua` |
| 全局订单 ID | `(秒级时间戳 - 起点) << 32 \| 当日 Redis 自增序列` | `utils/RedisIdWorker.java` |
| Lua 原子预扣 | 活动存在性 → 时间窗 → 库存 → 一人一单(SISMEMBER) → HINCRBY 扣减 → SADD 资格 → 写流水 `DEDUCTED` | `resources/seckill.lua` |
| 幂等回滚 Lua | 读流水 → 已 `ROLLED_BACK` 则幂等返回 → 恢复库存 + SREM 资格 + 流水置 `ROLLED_BACK` | `resources/seckill-rollback.lua` |
| 生产端可靠性 | `acks=all` + `enable.idempotence=true` + `retries=3`；key=orderId 保序；投递失败回调触发回滚 | `resources/application.yaml:26-34`、`mq/SeckillOrderProducer.java:39-53` |
| 消费端幂等 | 手动 ACK；orderId 主键查重 → Redisson 用户锁 → DB 一人一单兜底 → `stock>0` 乐观扣减 → 落单 → 流水 `CONFIRMED`；毒丸消息直接 ACK 丢弃 | `mq/SeckillOrderConsumer.java`、`service/impl/VoucherOrderServiceImpl.java:78-134` |
| 重试 + 死信 | `SeekToCurrentErrorHandler` + `ExponentialBackOff(1s, ×2, 上限7s)` → `<topic>.DLT`；DLT 消费者回滚 + 写对账日志 + 告警，**永远 ACK** | `config/KafkaConsumerConfig.java`、`mq/SeckillOrderDltConsumer.java` |
| 对账补偿 | 30s 定时；`DEDUCTED`+DB有单→`CONFIRMED`；无单且超时(300s)/重试耗尽(3次)→回滚+告警；否则指数退避重投 `base*(2^n-1)`；DB 有单无流水→`DB_ONLY` 告警 | `task/ReconciliationTask.java`、`service/impl/ReconciliationServiceImpl.java:80-166` |
| 二级缓存 | Caffeine L1(10000/60s) → Redisson 布隆(fail-open) → Redis L2(空值哨兵/30min) → Redisson 互斥锁 `tryLock(3,10)` + L1/L2 双重检查 → DB → 回填两级 | `utils/CacheClient.java:224-306` |
| 缓存失效广播 | 源节点删 L2+本地 L1 → Kafka 广播；**每实例独立消费组**（groupId 拼实例 UUID）实现广播语义；失败靠 TTL 兜底 | `mq/CacheEventProducer.java`、`CacheInvalidationConsumer.java:31` |
| 启动预热 | 秒杀活动 warm 进 Redis（**仅在未加载时写**，防重启覆盖在途扣减）；布隆过滤器 `tryInit` 幂等初始化 | `config/StartupInitializer.java` |
| 告警 | `[ALERT][LEVEL]` 结构化日志 + webhook 空实现扩展点 | `service/impl/AlertServiceImpl.java` |

### 1.2 LeoMall 现状（源码定位）

| 维度 | 现状 | 源码位置（`server/` 下） |
|---|---|---|
| 框架 | **Spring Boot 3.4.5 + Java 17 + jakarta**，Spring Security 6（已移除 Shiro） | `pom.xml:11-13,75` |
| ORM | 原生 MyBatis + Generator（Example 风格），**无 MyBatis-Plus** | `leomall-db/.../dao/*Mapper.java` |
| 模块 | `leomall-core ← leomall-db ← admin-api / wx-api ← leomall-all` | `docs/ARCHITECTURE.md` |
| Redis | `spring-boot-starter-data-redis` 已引入；`StateStore` 双实现按 `leomall.redis.enabled` 条件装配，**默认 false（内存降级）** | `leomall-core/.../state/StateStore.java`、`RedisStateStore.java`、`application-core.yml:15-19` |
| 领券并发控制 | `CouponClaimLock`（用户+券 SETNX 锁，TTL 10s）+ `TransactionTemplate` 锁内复查总量/限领 + 插入；**每次请求 2 次 COUNT 查询 DB** | `leomall-wx-api/.../web/WxCouponController.java:200-262`、`service/CouponClaimLock.java` |
| 下单防重 | 同用户同请求体 MD5 的 SETNX 10s 占位，事务回滚自动释放 | `WxOrderService.java:267-283` |
| 券核销 | 条件更新原子核销（归属+可用），影响行数 0 则整单回滚 | `WxOrderService.java:489-493` |
| 商品库存 | 下单事务内 `reduceStock` 条件更新（DB 乐观扣减已有） | `WxOrderService.java:472-484` |
| 缓存 | `HomeCacheManager`：进程内 ConcurrentHashMap，**ENABLE=false 已停用**；无 Caffeine/布隆/失效广播 | `leomall-wx-api/.../service/HomeCacheManager.java:12` |
| MQ | **无 Kafka 依赖**；docker-compose 已有 mysql/redis/nginx/backend/agent，无 Kafka | `deploy/cloud/docker-compose.yml` |
| 登录态 | `X-Leomall-Token` 请求头 → `UserTokenManager.getUserId(token)`，由 `@LoginUser` 参数解析器注入；**无 UserHolder/ThreadLocal** | `wx/annotation/support/LoginUserHandlerMethodArgumentResolver.java:13-30` |
| 定时任务 | wx-api `@EnableScheduling` 已开启，已有 `OrderUnpaidTask` 等先例 | `wx/Application.java:12` |
| 券表结构 | `leomall_coupon`：`total`(0=不限量)、`limit`(限领张数,默认1,0=不限)、`type/status/time_type/days/start_time/end_time`；`start_time/end_time` 是**使用有效期，不是抢购时间窗** | `sql/leomall_table.sql` |
| 领券记录 | `leomall_coupon_user`：自增 int 主键，**无 (user_id,coupon_id) 唯一约束，无业务凭据号字段** | `sql/leomall_table.sql` |
| 部署 | 云主机 docker-compose，Redis 7 已就位 | `deploy/cloud/docker-compose.yml` |

### 1.3 移植兼容性差异表（必须适配的点）

| # | 差异 | hm-dianping | LeoMall | 适配策略 |
|---|---|---|---|---|
| D1 | Boot 代际 | 2.x / javax / spring-kafka 2.x | 3.4.5 / jakarta / 需 spring-kafka 3.3.x | `SeekToCurrentErrorHandler`→`DefaultErrorHandler`；`ListenableFuture` 回调→`CompletableFuture.whenComplete`；`javax.annotation.Resource`→`jakarta.annotation.Resource` 或构造注入 |
| D2 | ORM | MyBatis-Plus（`query().eq().count()` 等） | 原生 MyBatis Generator | 手写 Mapper SQL：条件扣减、COUNT、按 claim_id 查询；不引入 MP 以免与 Generator 双轨 |
| D3 | 主键/ID | long 雪花式 ID 直接做订单主键 | Integer 自增主键（int 上限 21 亿，雪花值溢出） | **不改主键**。`RedisIdWorker` 生成的 long 作为业务凭据号 `claim_id`（新增 BIGINT 列 + 唯一索引），DB 幂等靠唯一索引而非主键 |
| D4 | 限购语义 | 一人一单（SISMEMBER 布尔） | `limit` 可 >1（限领 N 张），0=不限 | Lua 改用 Hash 记 `userId→已领数`，与 `limit` 比较；`limit=0` 跳过校验 |
| D5 | 限量语义 | stock 必有值 | `total=0` 表示不限量 | 秒杀活动表强制 `stock>0`；不限量券不允许配置为秒杀券（准入校验） |
| D6 | 时间窗 | `begin_time/end_time` 即抢购窗口 | 券表无抢购窗口字段 | 新增 `leomall_seckill_coupon` 活动表承载窗口与活动库存，不污染原券语义 |
| D7 | 限流原语 | 首次访问才 `EXPIRE`（真·固定窗口） | `StateStore.increment` 每次重置 TTL（窗口被不断顺延，高压下永不过期） | 移植 `rate-limit.lua` 原语义，新增 `StateStore.tryAcquireFixedWindow()`，不复用现有 increment |
| D8 | 登录态 | `UserHolder` ThreadLocal | `@LoginUser` + `UserTokenManager` | 拦截器内直接读 `X-Leomall-Token` 调 `UserTokenManager.getUserId`，不新造 ThreadLocal |
| D9 | 降级开关 | 无（强依赖 Redis/Kafka） | `leomall.redis.enabled=false` 可无 Redis 启动 | 新增 `leomall.seckill.enabled`（依赖 redis.enabled=true + Kafka 可达）；关闭时秒杀接口返回活动不可用，普通领券走现有 `CouponClaimLock` 路径不变 |
| D10 | 实例数 | 单实例（对账任务无并发保护） | 支持多实例（StateStore 设计目标） | 对账任务用 `StateStore.tryLock` 包裹，同一时刻仅一个实例执行 |
| D11 | Lua key 规范 | key 在脚本内用 ARGV 拼接（不兼容 Redis Cluster） | 未来可能上 Cluster | 移植时改为 `KEYS[1..3]` 显式传入 + hash tag `leomall:seckill:{couponId}:...` 保证同 slot |
| D12 | 分布式锁/布隆 | Redisson（RLock/RBloomFilter） | 无 Redisson；StateStore 有 SETNX 锁 | 互斥锁复用 `StateStore.tryLock`（已具备 token 释放 + TTL）；**布隆过滤器引入 Redisson**（仅用 RBloomFilter，不用其锁，避免两套锁语义并存） |

---

## 2. 业务语义映射与总体架构

### 2.1 语义映射

| hm-dianping | LeoMall 对应物 | 说明 |
|---|---|---|
| 秒杀券 `tb_seckill_voucher` | 新表 `leomall_seckill_coupon` | coupon_id + 活动库存 + 抢购起止时间 |
| 秒杀下单 `tb_voucher_order` | 领券记录 `leomall_coupon_user`（扩展 `claim_id`） | 抢购成功 = 生成一条领券记录 |
| 一人一单 | 限领 `limit` 张（D4） | |
| 订单号 orderId | 领取凭据号 claimId（BIGINT 业务号） | 消息 key、幂等键、流水 field |
| 对账日志 `tb_reconciliation_log` | 新表 `leomall_reconciliation_log` | 结构照搬，voucher_id→coupon_id |
| 商铺二级缓存 cache:shop:{id} | 商品详情 / 优惠券详情 / 首页聚合 | 见第 7 章接入点 |
| 商铺布隆 bloom:shop | `leomall:bloom:goods`、`leomall:bloom:coupon` | |

### 2.2 目标链路（秒杀领券）

```
H5/小程序
  │ POST /leomall/wx/seckill/claim/{couponId}
  ▼
[SeckillAccessInterceptor]  登录校验(X-Leomall-Token) → IP限流 → 用户限流 (rate-limit.lua)
  ▼
[WxSeckillController]  claimId = RedisIdWorker.nextId("seckill")
  ▼
[SeckillRedisOperator.deduct]  seckill-claim.lua 原子：
    活动存在 → 抢购时间窗 → stock>0 → 已领数<limit → 扣库存 → 已领数+1 → 流水DEDUCTED
  │ 返回码≠0 → 直接失败响应（不触 DB）
  ▼
[SeckillClaimProducer]  Kafka topic: leomall-seckill-claim (key=claimId, 幂等生产)
  │ 投递失败回调 → rollback.lua 幂等回滚
  ▼ 立即返回 claimId（前端轮询/查询领取结果）
[SeckillClaimConsumer]  手动ACK；claim_id 唯一索引幂等 → 限领兜底 → DB库存条件扣减
  → INSERT leomall_coupon_user → 流水 CONFIRMED
  │ 失败 → DefaultErrorHandler 指数退避 → DLT
  ▼
[SeckillClaimDltConsumer]  rollback.lua → 写对账日志 → [ALERT] → 永远ACK
  ▲
[ReconciliationTask]  30s（分布式锁包裹）：流水↔领券记录↔日志 三方校验
    一致→CONFIRMED；无记录未超时→指数退避重投；超时/耗尽→回滚+告警；DB_ONLY→告警
```

### 2.3 模块归属与新增包结构

遵循现有依赖方向 `core ← db ← wx-api/admin-api ← all`，通用能力下沉 core，业务落 db/wx：

```
leomall-core
  com.leomall.core.seckill        SeckillRedisOperator / RedisIdWorker / SeckillProperties
  com.leomall.core.ratelimit      FixedWindowRateLimiter（或并入 StateStore 扩展）
  com.leomall.core.cache          TwoLevelCacheClient / CacheEventProducer / CacheInvalidationConsumer
                                  / CacheInvalidationEvent / InstanceId
  com.leomall.core.mq             KafkaTopicConfig / KafkaConsumerConfig（条件装配）
  com.leomall.core.alert          AlertService（[ALERT] 日志 + webhook 扩展点）
  resources/lua/                  seckill-claim.lua / seckill-rollback.lua / rate-limit.lua

leomall-db
  com.leomall.db.domain           LeomallSeckillCoupon / LeomallReconciliationLog（+Example/Mapper）
  com.leomall.db.service          LeomallSeckillCouponService / LeomallReconciliationLogService
  （扩展）LeomallCouponUserService：findByClaimId / countUserAndCoupon 复用

leomall-wx-api
  com.leomall.wx.web              WxSeckillController（claim / result 查询）
  com.leomall.wx.service          SeckillClaimService（消费端落库事务）
  com.leomall.wx.mq               SeckillClaimProducer / SeckillClaimConsumer / SeckillClaimDltConsumer
  com.leomall.wx.task             SeckillReconciliationTask
  com.leomall.wx.config           SeckillAccessInterceptor 注册（WxWebMvcConfiguration 追加）

leomall-admin-api
  com.leomall.admin.web           AdminSeckillController（活动创建/上下线 → warm Redis + 布隆增量）
  （复用）AdminCouponController    券变更后触发缓存失效广播
```

> 消费者放 wx-api 而非 core：落库逻辑依赖 db 层的券服务，且与 `@EnableScheduling`、登录体系同模块；`leomall-all` 聚合部署时自然生效。admin-api 单独部署时不消费秒杀消息（避免管理端承担交易流量）。

---

## 3. 阶段 A：基础设施与依赖

### 3.1 依赖变更（server/pom.xml dependencyManagement + 各模块）

| 依赖 | 版本建议 | 引入模块 | 说明 |
|---|---|---|---|
| `spring-kafka` | 由 Boot 3.4.5 BOM 管理（3.3.x） | core（传递到 wx/all） | 不显式写版本，跟随 BOM |
| `caffeine` | 由 Boot BOM 管理（3.1.x） | core | |
| `redisson-spring-boot-starter` | 3.4x（支持 Boot 3.4） | core | 仅使用 `RBloomFilter`；注意其自带 redisson-spring-data 需与 Boot 3.4 对齐（选 redisson-spring-data-34 模块）。**备选**：若不想引 Redisson，可用 `SETBIT/BITCOUNT` 自实现简易布隆或 Guava BloomFilter+Redis 同步，但复杂度更高，不推荐 |

### 3.2 条件装配与开关

```yaml
leomall:
  redis:
    enabled: true            # 秒杀前置条件（现默认 false，生产环境置 true）
  seckill:
    enabled: ${LEOMALL_SECKILL_ENABLED:false}   # 总开关，默认关
    rate-limit:
      ip-limit: 50           # 生产建议值；压测时临时调大（参考项目压测期设 100000）
      user-limit: 5
      window-seconds: 1
    claim-timeout-seconds: 300
  reconcile:
    enabled: true
    fixed-delay: 30000
    max-retry: 3
    backoff-base-seconds: 5
  cache:
    caffeine-max-size: 10000
    caffeine-expire-seconds: 60
    redis-ttl-minutes: 30
    null-ttl-minutes: 2
    bloom-expected-insertions: 1000000
    bloom-false-probability: 0.01
spring:
  kafka:
    bootstrap-servers: ${LEOMALL_KAFKA_SERVERS:localhost:9092}
    producer:
      acks: all
      retries: 3
      properties:
        enable.idempotence: true
        max.in.flight.requests.per.connection: 5
        delivery.timeout.ms: 30000
        request.timeout.ms: 10000
    consumer:
      enable-auto-commit: false
      auto-offset-reset: earliest
      properties: { max.poll.records: 50 }
    listener:
      ack-mode: manual_immediate
      missing-topics-fatal: false
```

装配规则：
- `leomall.seckill.enabled=false` → 不创建 KafkaTemplate/Listener/对账任务/秒杀拦截器，`WxSeckillController` 返回「活动未开放」；**现有领券/下单路径零改动**。
- `leomall.redis.enabled=false` 时 seckill.enabled 强制视为 false（启动时校验并 WARN），沿用项目"本机开发无中间件可启动"的既有约定。
- Kafka 配置类加 `@ConditionalOnProperty(prefix="leomall.seckill", name="enabled", havingValue="true")`，避免无 Kafka 环境启动报错（参考项目用 `missing-topics-fatal:false` 兜底，LeoMall 更进一步直接不装配）。

### 3.3 部署变更（deploy/cloud/docker-compose.yml）

- 新增 `kafka` 服务（建议 bitnami/kafka KRaft 单节点镜像，免 ZooKeeper）；数据卷 `kafka-data`。
- backend 环境变量追加 `LEOMALL_REDIS_ENABLED=true`、`LEOMALL_SECKILL_ENABLED=true`、`LEOMALL_KAFKA_SERVERS=kafka:9092`。
- Topic 由应用 `KafkaAdmin` 自动创建（同参考项目 `KafkaTopicConfig`）：
  - `leomall-seckill-claim`（3 分区）、`leomall-seckill-claim.DLT`（1 分区）
  - `leomall-cache-invalidation`（1 分区）、`leomall-cache-invalidation.DLT`（1 分区）
  - 单节点 replicas=1；**生产多 broker 时改 3 副本 + min.insync.replicas=2**（决策点，见第 11 章）。
- Nginx 层可选加 `limit_req` 作为第一道粗限流（IP 维度），应用内 Lua 限流做精细维度，两层不冲突。

### 3.4 验收标准

- [ ] `seckill.enabled=false` 时：无 Redis/Kafka 环境可正常启动，全部现有接口回归通过。
- [ ] `seckill.enabled=true` 时：4 个 topic 自动创建；应用日志输出预热完成条数。

---

## 4. 阶段 B：秒杀领券链路

### 4.1 数据库变更（新增活动表，不动 leomall_coupon）

```sql
CREATE TABLE `leomall_seckill_coupon` (
  `coupon_id` int(11) NOT NULL COMMENT '关联 leomall_coupon.id',
  `stock` int(11) NOT NULL COMMENT '活动库存（必须>0）',
  `begin_time` datetime NOT NULL COMMENT '抢购开始时间',
  `end_time` datetime NOT NULL COMMENT '抢购结束时间',
  `add_time` datetime DEFAULT NULL,
  `update_time` datetime DEFAULT NULL,
  PRIMARY KEY (`coupon_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠券秒杀活动表';
```

准入校验（AdminSeckillController 创建活动时）：
- `coupon.total > 0` 且 `stock <= total`（不限量券不可做秒杀，D5）；
- `coupon.type = TYPE_COMMON`、`status = 正常`；
- `limit >= 1`（秒杀场景禁止不限领，防刷；如业务确需 limit=0，Lua 已兼容，但默认拒绝）；
- 创建成功后同事务外调用 `SeckillRedisOperator.loadCoupon(...)` warm 进 Redis（同参考项目 `VoucherServiceImpl.addSeckillVoucher:54` 的时序：先 DB 后 Redis）。

### 4.2 Redis Key 设计（全部带 hash tag，兼容 Cluster，D11）

| Key | 类型 | 内容 | TTL |
|---|---|---|---|
| `leomall:seckill:{couponId}:info` | Hash | stock / beginTime / endTime（毫秒） | 活动结束后由下线任务清理 |
| `leomall:seckill:{couponId}:claimed` | Hash | userId → 已领张数（D4：替代参考项目的 Set） | 同上 |
| `leomall:seckill:{couponId}:flow` | Hash | claimId → `userId|couponId|ts|status|retry` | 同上（终态归档后删除，见 11 章） |
| `leomall:ratelimit:ip:{ip}` / `user:{userId}` | String | 固定窗口计数 | window-seconds |
| `leomall:icr:seckill:{yyyy:MM:dd}` | String | ID 自增序列 | 48h（参考项目未设 TTL，此处修正） |

> 与项目现有约定一致：所有键统一 `leomall:` 前缀（`StateStore.java:12` 注释），且**禁止无过期时间的键**——活动三键在活动结束 + 对账终态归档后由任务删除，warm 时设置 `endTime + 7天` 的兜底 TTL。

### 4.3 seckill-claim.lua（移植 + D4/D11 改造稿）

```lua
-- KEYS[1]=info键 KEYS[2]=claimed键 KEYS[3]=flow键
-- ARGV[1]=userId ARGV[2]=claimId ARGV[3]=nowMillis ARGV[4]=limit(0=不限) ARGV[5]=couponId
-- 返回: 0成功 / 1未开始 / 2已结束 / 3库存不足 / 4超过限领 / -1活动未加载
if redis.call('exists', KEYS[1]) == 0 then return -1 end
local now = tonumber(ARGV[3])
local beginTime = tonumber(redis.call('hget', KEYS[1], 'beginTime'))
local endTime   = tonumber(redis.call('hget', KEYS[1], 'endTime'))
if beginTime and now < beginTime then return 1 end
if endTime   and now > endTime   then return 2 end
local stock = tonumber(redis.call('hget', KEYS[1], 'stock'))
if not stock or stock <= 0 then return 3 end
local limit = tonumber(ARGV[4])
local claimed = tonumber(redis.call('hget', KEYS[2], ARGV[1]) or '0')
if limit > 0 and claimed >= limit then return 4 end
redis.call('hincrby', KEYS[1], 'stock', -1)
redis.call('hincrby', KEYS[2], ARGV[1], 1)
redis.call('hset', KEYS[3], ARGV[2],
  ARGV[1] .. '|' .. ARGV[5] .. '|' .. ARGV[3] .. '|DEDUCTED|0')
return 0
```

> 流水保持与参考项目 `userId|voucherId|ts|status|retry` 一致的五段格式（第 2 段为 couponId），回滚脚本与对账解析逻辑可原样移植。
> `seckill-rollback.lua` 与参考项目语义一致，仅两处改动：① KEYS 显式传入；② `srem` 改为 `hincrby claimed userId -1`（且仅当 >0 时减，防负数）。回滚幂等性由流水状态 `ROLLED_BACK` 保证，原样保留。

### 4.4 访问拦截器（D8 适配）

- 新增 `SeckillAccessInterceptor implements HandlerInterceptor`（jakarta.servlet），注册到 `WxWebMvcConfiguration#addInterceptors`，路径 `/leomall/wx/seckill/**`。
- 登录校验：读 `X-Leomall-Token` → `UserTokenManager.getUserId(token)`，null 则 401（与 `LoginUserHandlerMethodArgumentResolver` 同源，不引入 UserHolder）。
- 限流：移植 `rate-limit.lua`（首次 INCR 才 EXPIRE），封装为 core 的 `FixedWindowRateLimiter.tryAcquire(key, limit, window)`。**不要复用 `StateStore.increment`**（D7：其每次重置 TTL，窗口语义不同）。
- 真实 IP：`X-Forwarded-For` 首段 → `X-Real-IP` → `remoteAddr`（与参考项目一致；Nginx 已反代，需确认 `deploy/cloud/nginx/leomall.conf` 设置了 `proxy_set_header X-Real-IP`，若未设置则列入部署变更）。
- 限流响应：429 + `ResponseUtil.fail` 同构 JSON，保持 LeoMall 前端响应契约（errno/errmsg），**不照抄参考项目的 success/errorMsg 结构**。

### 4.5 Controller 与 ID

- `WxSeckillController`：
  - `POST /leomall/wx/seckill/claim/{couponId}` → 生成 claimId → `deduct` → 失败码翻译（沿用 LeoMall `WxResponseCode` 风格新增错误码）→ 成功发 Kafka → 返回 `{claimId}`。
  - `GET /leomall/wx/seckill/result/{claimId}` → 查 `coupon_user by claim_id`，返回 PROCESSING / SUCCESS / FAILED（前端轮询，异步化后必须有此查询口，参考项目靠前端契约不变省略了该接口，LeoMall 前端需配套改造）。
- `RedisIdWorker` 原样移植（时间戳<<32 | 日自增），key 加 `leomall:` 前缀 + 48h TTL；产出仅用作 `claim_id`，**不触碰任何表的自增主键**（D3）。

### 4.6 预热与下线

- `StartupInitializer`（wx-api，ApplicationRunner）：`seckill.enabled=true` 时 warm 全部活动（**仅未加载时写**，防重启覆盖在途扣减，照搬参考项目 `isLoaded` 判断）；初始化 goods/coupon 布隆（阶段 E）。
- 活动下线/结束任务：结束时间过后延迟 7 天（覆盖对账周期）归档流水到对账日志后删除三个活动键。

### 4.7 验收标准

- [ ] JMeter 并发 5000 请求抢 stock=100、limit=1 的券：Redis 扣减恰好 100，`coupon_user` 最终恰好 100 条，无超领。
- [ ] 同一用户并发 10 次请求：最多成功 1 次（limit=1）。
- [ ] 未开始/已结束/库存不足/超限 四类请求全部在 Lua 层拒绝，DB 零查询（可通过 SQL 日志验证）。
- [ ] 应用重启后在途库存不被覆盖（warm 仅补缺）。

---

## 5. 阶段 C：消息可靠性与幂等

### 5.1 生产端（Boot 3 API 适配，D1）

```java
// SeckillClaimProducer（示意，非最终代码）
kafkaTemplate.send(TOPIC, String.valueOf(claimId), json)
    .whenComplete((result, ex) -> {
        if (ex != null) {
            log.error("秒杀消息投递失败，触发回滚 claimId={}", claimId, ex);
            seckillRedisOperator.rollback(couponId, userId, claimId);
        }
    });
```

- key=claimId：同一凭据落同一分区，重投/重试有序。
- 幂等生产 + acks=all + retries 由 yaml 承担（3.1 节）。
- 消息体：`{claimId, userId, couponId, ts}`（对齐参考项目 `SeckillOrderMessage` 四字段）。

### 5.2 消费端幂等落库（D2/D3 适配后的事务）

`SeckillClaimService.createClaim(message)`，`@Transactional(rollbackFor=Exception.class)`：

1. **幂等 1**：`couponUserMapper.selectByClaimId(claimId)` 非空 → `markConfirmed` 后直接返回（重复消费）。
2. **兜底锁**：`StateStore.tryLock("leomall:lock:seckill:claim:"+userId, 10s)`；拿不到抛异常交给 Kafka 重试（替代参考项目 Redisson `tryLock`，语义等价）。
3. **幂等 2**：`countUserAndCoupon(userId, couponId) >= limit` → markConfirmed 返回（限领兜底，D4）。
4. **DB 库存条件扣减**：`UPDATE leomall_seckill_coupon SET stock = stock - 1 WHERE coupon_id = ? AND stock > 0`，影响行数 0 → 抛异常触发重试/DLT（Redis 已预扣，正常不应发生）。
5. INSERT `leomall_coupon_user`（含 `claim_id`、按券 time_type 计算 start/end，逻辑照搬 `WxCouponController.receive:246-256`）。**claim_id 唯一索引**是最后一道幂等防线：并发穿透 1-3 步时插入会抛 DuplicateKey → 事务回滚 → 消费端按"已存在"处理。
6. `markConfirmed`（try-catch 包裹，Redis 异常不影响落库，交对账补偿——参考项目 `VoucherOrderServiceImpl:125-129` 的关键取舍，原样保留）。

消费者外壳照搬参考项目 `SeckillOrderConsumer`：手动 ACK；JSON 解析失败（毒丸）直接 ACK 丢弃 + ERROR 日志；业务异常抛出走重试。`concurrency=3` 对齐 3 分区。

### 5.3 重试 + DLT（D1 核心适配）

```java
// KafkaConsumerConfig（Boot 3 / spring-kafka 3.x 写法）
DefaultErrorHandler errorHandler = new DefaultErrorHandler(
    new DeadLetterPublishingRecoverer(kafkaTemplate),   // 默认投 <topic>.DLT
    new ExponentialBackOff(1000L, 2.0));               // 1s→2s→4s，累计上限约7s
// ExponentialBackOff.setMaxElapsedTime(7000L)
factory.getContainerProperties().setAckMode(AckMode.MANUAL_IMMEDIATE);
factory.setCommonErrorHandler(errorHandler);
```

DLT 消费者职责与参考项目逐条对齐：**幂等回滚 → 写 `leomall_reconciliation_log`（REDIS_ONLY/ROLLBACK）→ AlertService CRITICAL → finally 永远 ACK**（内部吞异常，杜绝死信循环）。

### 5.4 数据库变更

```sql
ALTER TABLE `leomall_coupon_user`
  ADD COLUMN `claim_id` bigint DEFAULT NULL COMMENT '秒杀领取凭据号（业务幂等键）' AFTER `coupon_id`,
  ADD UNIQUE KEY `uk_claim_id` (`claim_id`);
-- NULL 不参与唯一约束，普通领券路径 claim_id 为 NULL，完全不受影响
```

### 5.5 验收标准

- [ ] 人为重复投递同一消息 3 次：`coupon_user` 仅 1 条，流水 CONFIRMED。
- [ ] 消费端 mock 抛异常：观察 1s/2s/4s 退避后入 DLT；Redis 库存与限领计数恢复；对账日志有 ROLLBACK 记录；`[ALERT]` 日志出现。
- [ ] 停 Kafka 后发起秒杀：delivery.timeout 30s 后投递失败回调回滚，用户资格恢复可再次抢购。
- [ ] 毒丸消息不阻塞分区后续消息。

---

## 6. 阶段 D：数据一致性闭环（对账补偿）

### 6.1 新表（结构对齐参考项目 reconciliation_log）

```sql
CREATE TABLE `leomall_reconciliation_log` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `coupon_id` int(11) NOT NULL,
  `claim_id` bigint NOT NULL,
  `user_id` int(11) NOT NULL,
  `redis_state` varchar(31) DEFAULT NULL COMMENT 'DEDUCTED/CONFIRMED/ROLLED_BACK/MISSING',
  `db_state` varchar(31) DEFAULT NULL COMMENT 'EXISTS/MISSING',
  `diff_type` varchar(31) NOT NULL COMMENT 'MATCHED/REDIS_ONLY/DB_ONLY',
  `action` varchar(31) NOT NULL COMMENT 'NONE/REDRIVE/ROLLBACK',
  `retry_count` int NOT NULL DEFAULT 0,
  `detail` varchar(511) DEFAULT NULL,
  `add_time` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_coupon_claim` (`coupon_id`,`claim_id`),
  KEY `idx_diff_type` (`diff_type`,`add_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='秒杀对账日志';
```

### 6.2 对账逻辑（移植 `ReconciliationServiceImpl`，目标表替换）

逐活动比对 `flow` Hash 与 `coupon_user where coupon_id=? and claim_id is not null`：

| 场景 | 判定 | 动作 |
|---|---|---|
| 流水 DEDUCTED + DB 有记录 | 一致 | markConfirmed + 记 MATCHED |
| DEDUCTED + DB 无 + age≤300s 且 retry<3 | 在途/丢失 | 到指数退避点（`5*(2^n-1)` 秒）则 incrementRetry + 重投 Kafka + 记 REDRIVE |
| DEDUCTED + DB 无 + 超时或耗尽 | 悬挂扣减 | rollback.lua + 记 REDIS_ONLY/ROLLBACK + ERROR 告警 |
| DB 有记录 + 无流水 | 异常（人工介入） | 记 DB_ONLY + WARN 告警，**不自动删单** |
| CONFIRMED / ROLLED_BACK | 终态 | 跳过 |

与参考项目的差异：
- **D10 多实例防重**：任务入口 `StateStore.tryLock("leomall:lock:reconcile", 25s)`，拿不到直接 return（任务间隔 30s，锁 TTL 略小于间隔）。参考项目单实例无此保护，LeoMall 必须加。
- DB_ONLY 查询限定 `claim_id IS NOT NULL`：普通领券记录本来就没有流水，不能误报。
- 单活动异常 catch 后继续下一活动（保留参考项目隔离设计）。
- 对账日志保留策略：新增按 `add_time` 清理 90 天前 MATCHED 记录的周任务（REDIS_ONLY/DB_ONLY 永久保留待审计）。

### 6.3 告警

移植 `AlertService`：`[ALERT][CRITICAL|ERROR|WARN]` 结构化日志（便于云主机日志采集关键字告警）+ webhook 空扩展点。可选对接项目已有 `leomall.notify.mail/sms` 配置体系（`application-core.yml:43-76`）作为通知通道，列入 F 阶段可选项。

### 6.4 验收标准

- [ ] 手动删除一条 DB 领券记录（模拟落库失败）：30s 内对账重投，记录恢复，日志出现 REDRIVE→MATCHED 链。
- [ ] 手动构造超时流水（ts 改 300s 前）：回滚 + 告警 + 库存恢复。
- [ ] 双实例同时运行：对账日志无重复处理（分布式锁生效）。

---

## 7. 阶段 E：多级缓存治理

### 7.1 通用组件移植（core）

`TwoLevelCacheClient.queryWithTwoLevelCache(keyPrefix, id, type, dbFallback, ttl)` 逐段对齐参考项目 `CacheClient.java:224-306`：

```
L1 Caffeine 命中(含 NULL_HOLDER 空值哨兵)
→ 布隆拦截(Redisson RBloomFilter, fail-open：布隆不可用放行)
→ L2 Redis(空串=空值标记 → L1 写哨兵)
→ StateStore.tryLock 互斥(等待上限3s, TTL 10s) + 双重检查 L1/L2
→ 回源 DB → 空值短 TTL(2min) / 正常回填 L2(30min)+L1(60s)
```

适配点：
- 互斥锁用 `StateStore.tryLock`（D12），释放走 token 校验，比参考项目 `CacheClient.tryLock/unlock` 的裸 SETNX/DEL 更安全（其旧方法 `unlock` 直接 delete，存在误删；移植时统一走 token 版）。
- 未抢到锁：sleep 50ms 降级重查 L2，仍无则返回 null（保留参考项目行为；调用方对 null 需回源或报错，接入点各自处理）。
- JSON 序列化用项目已有 `JacksonUtil`（core），不引入 hutool JSONUtil（LeoMall 已有 hutool 依赖但 JSON 统一走 Jackson，遵循现有惯例）。
- 布隆参数：expectedInsertions=100 万、fpp=0.01（同参考项目）；`tryInit` 幂等。

### 7.2 失效广播（多节点 L1 收敛）

- `CacheEventProducer.publishEvict(cacheName, key)`：源节点先删 L2 + 本地 L1，再广播；广播失败仅 ERROR 日志，靠 TTL 兜底（参考项目取舍，保留）。
- `CacheInvalidationConsumer`：groupId = `leomall-cache-evict-{InstanceId}`（进程启动生成 UUID），实现每实例独立消费组的广播语义；只清本地 L1；异常吞掉永远 ACK。
- **注意**：该消费者属于缓存体系，装配条件建议独立开关 `leomall.cache.broadcast-enabled`（依赖 Kafka），与 seckill.enabled 解耦——只开缓存不开秒杀时也能工作；若 Kafka 未启用则退化为「源节点删 L2 + 各节点 L1 60s TTL 自然收敛」，一致性窗口从秒级放宽到 ≤60s，可接受。

### 7.3 LeoMall 接入点（按收益排序）

| 接入点 | 现状 | 改造 | 失效触发源 |
|---|---|---|---|
| 商品详情 `WxGoodsController.detail`（含 goods/product/spec/attribute 聚合） | 每次 5+ 次 DB 查询，热点商品击穿风险最高 | 聚合 VO 整体走二级缓存，key `leomall:cache:goods:{id}`；布隆 `leomall:bloom:goods` | AdminGoodsController 更新/上下架/删除；**库存变更不失效详情**（库存实时性走下单 DB 校验，详情页库存展示容忍 ≤60s 延迟）——决策点见 11 章 |
| 券列表/券详情 `WxCouponController.list` + `couponService.findById` | 每次查 DB | 单券缓存 `leomall:cache:coupon:{id}`；布隆 `leomall:bloom:coupon` | AdminCouponController 增删改 |
| 首页聚合 `WxHomeController.index`、类目 `WxCatalogController` | HomeCacheManager 已停用（ENABLE=false），每次全量查询 | 用二级缓存替换 HomeCacheManager（key 固定 `leomall:cache:home:index` 等，非数值 id 不参与布隆）；HomeCacheManager 标记 @Deprecated 保留过渡 | 广告/专题/类目/品牌管理端变更 |
| 秒杀活动信息 | Lua 直读 Redis Hash | **不进二级缓存**（库存强一致由 Lua 保证），仅活动元数据展示可走券缓存 | — |

启动预热：`StartupInitializer` 全量载入 goods/coupon id 进布隆（分页批量 add，百万级 id 注意启动耗时，可异步线程执行）；管理端新增商品/券时增量 `add`。

### 7.4 验收标准

- [ ] 不存在的 goodsId 高频请求：布隆拦截，DB 零查询；伪造绕过布隆的 id（fpp 命中）由空值缓存兜底。
- [ ] 热点 key 删除瞬间 200 并发：仅 1 次 DB 回源（互斥锁 + 双检生效）。
- [ ] 双实例部署：实例 A 管理端改商品 → 实例 B 本地 L1 在 1s 内失效（广播）；停 Kafka 时 ≤60s 收敛（TTL 兜底）。

---

## 8. 阶段 F：运营扩展（优惠券订阅 / 买家榜单）

> 事实说明：hm-dianping 当前源码中**不存在**这两个模块的实现（全量文件核对无 Subscribe/Rank 类），以下为按需求语义的原创设计，复用本方案已建成的基础设施。

### 8.1 优惠券订阅（开抢提醒）

```sql
CREATE TABLE `leomall_coupon_subscribe` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `user_id` int(11) NOT NULL,
  `coupon_id` int(11) NOT NULL,
  `notify_status` smallint NOT NULL DEFAULT 0 COMMENT '0待提醒 1已提醒 2已取消',
  `add_time` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_user_coupon` (`user_id`,`coupon_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='秒杀券订阅表';
```

- 接口：`POST /leomall/wx/seckill/subscribe/{couponId}`（幂等：唯一索引 + INSERT IGNORE 语义）、`DELETE` 取消。
- 提醒任务：`@Scheduled` 每分钟扫描 `begin_time ∈ (now, now+5min]` 的活动 → 查订阅用户 → 通知。通道复用 `leomall.notify`（邮件/短信）或小程序订阅消息（`wx.token` 体系已有配置位）；发送成功置 notify_status=1，失败重试 3 次后告警。
- 防重：多实例下任务同样用 StateStore 锁包裹。

### 8.2 买家榜单

- 数据源：秒杀落库成功（`SeckillClaimService` 第 6 步后）与正常订单支付成功回调处，`ZINCRBY leomall:rank:buyer:{yyyyMMdd} 1 {userId}`（日榜）；周/月榜由日榜 `ZUNIONSTORE` 聚合。
- 读取：`GET /leomall/wx/rank/buyer?type=day|week|month&limit=10` → `ZREVRANGE WITHSCORES` → 关联用户昵称/头像（走二级缓存）。
- 一致性：榜单是运营展示数据，允许最终一致；Redis 丢失时可由 `coupon_user`/`order` 表按时间窗重算（提供管理端重建接口）。
- Key TTL：日榜 8 天、周榜 35 天，符合"禁止无过期键"约定。

---

## 9. 数据库变更汇总

| # | 变更 | 阶段 | 风险 |
|---|---|---|---|
| 1 | 新表 `leomall_seckill_coupon` | B | 无（纯新增） |
| 2 | `leomall_coupon_user` 加 `claim_id` BIGINT NULL + 唯一索引 | C | 低：NULL 不参与唯一约束，存量数据与普通领券零影响；大表 ALTER 需评估锁表窗口（当前表 AUTO_INCREMENT=3，量级极小） |
| 3 | 新表 `leomall_reconciliation_log` | D | 无 |
| 4 | 新表 `leomall_coupon_subscribe` | F | 无 |

对应同步更新 `sql/leomall_table.sql` 与新增迁移脚本（建议 `sql/migration/2026xx_seckill.sql`，与现有 sql 目录 README 约定对齐）。

## 10. 配置与开关汇总

| 开关 | 默认 | 作用 |
|---|---|---|
| `leomall.redis.enabled` | false（现状不变） | 秒杀/分布式缓存的前置条件 |
| `leomall.seckill.enabled` | false | 秒杀链路总开关（拦截器/Producer/Consumer/对账） |
| `leomall.cache.two-level-enabled` | false | 二级缓存开关（关闭走原直查 DB 路径） |
| `leomall.cache.broadcast-enabled` | false | 缓存失效广播（依赖 Kafka） |
| `leomall.reconcile.enabled` | true（受 seckill.enabled 约束） | 对账任务 |
| `leomall.alert.enabled` | true | [ALERT] 日志 |

全部默认关闭 ⇒ 合入主干后对现有行为零影响，按环境逐项点亮。

## 11. 风险与开放决策点（实施前需确认）

| # | 决策点 | 建议 | 备选 |
|---|---|---|---|
| R1 | 秒杀载体选券还是商品 | **券**（本方案主线）：改造面最小，`coupon_user` 天然幂等落点；商品秒杀涉及订单/支付/购物车异步化，改造面大 10 倍 | 若目标就是商品秒杀，需把 `WxOrderService.submit` 拆为「预扣+异步建单」，本方案 B/C/D 骨架可复用，但消费端事务要重写（地址/价格复核/团购逻辑无法异步简单化），建议二期 |
| R2 | Kafka 单节点 replicas=1 | 学习/演示环境够用（与参考项目一致） | 生产 3 broker + rf=3 + min.insync=2，否则 acks=all 无实际冗余意义 |
| R3 | 限流阈值 | 参考项目 100000/1s 是**压测放行值**，不可当生产值；建议 IP 50/s、用户 5/s 起步压测调优 | 接入 Nginx limit_req 双层限流 |
| R4 | 商品详情缓存与库存展示 | 详情缓存不含实时库存（下单时 DB 校验兜底），容忍 ≤60s 展示延迟 | 库存字段单独实时查（每次 1 次 DB），或详情页不展示库存 |
| R5 | 流水 Hash 无限增长 | 活动结束+7 天归档删除（4.6 节）；单活动百万级流水时 HGETALL 对账会阻塞 Redis，需改 HSCAN 分批 | 流水改 Stream/独立 String 键（改造大，暂不建议） |
| R6 | Redisson 引入 | 仅为布隆引入，锁继续用 StateStore，避免双锁体系 | 自研 SETBIT 布隆（省依赖但开发/测试成本高） |
| R7 | 前端配套 | 异步化后 H5/小程序需增加「领取结果轮询」交互（4.5 节 result 接口），`h5/` 与 `miniprogram/` 均需小改 | 同步等待消费结果（长轮询），体验差且占连接，不建议 |
| R8 | 对账重投与消费端并发 | 重投消息与原消息可能并发消费，靠 claim_id 唯一索引 + 用户锁兜底（5.2 节第 5 步），需重点测试该竞态 | — |

## 12. 测试与验收计划

压测工具沿用参考项目 `jmeter/` 目录的脚本思路（LeoMall 需新建 `jmeter/` 或复用脚本改域名/Token 头）：

| 场景 | 方法 | 通过标准 |
|---|---|---|
| 超卖/超领 | stock=100，5000 并发 claim | Redis 扣减=DB 记录=100；无负库存 |
| 限领 | limit=1/3 两组，同用户 20 并发 | 成功数 ≤ limit |
| 限流 | 单用户 >user-limit 请求/秒 | 超出部分 429，业务零触达 |
| 消息丢失 | 消费前 kill 消费者/停 Kafka | 对账重投或超时回滚，最终一致 |
| 重复消费 | 手动重投同消息 | 记录唯一，流水 CONFIRMED |
| 消费失败 | mock DB 异常 | 退避重试→DLT→回滚→告警→日志完整 |
| 悬挂扣减 | 手工造 DEDUCTED 无 DB 记录 | 300s 后回滚 + REDIS_ONLY 日志 |
| 缓存穿透 | 不存在 id 1000 QPS | DB 零查询 |
| 缓存击穿 | 删热点 key + 200 并发 | DB 回源 1 次 |
| 多节点收敛 | 双实例 + 管理端改数据 | 对端 L1 秒级失效；停 Kafka ≤60s |
| 降级回归 | 全部开关关闭 | 现有全接口回归通过（重点：领券/下单/核销） |
| 重启预热 | 扣减在途时重启应用 | 库存不被 warm 覆盖 |

## 13. 实施顺序与工作量预估

| 阶段 | 内容 | 预估 | 依赖 |
|---|---|---|---|
| A | 依赖/开关/Kafka 部署/条件装配 | 1 天 | — |
| B | 活动表 + Lua + 拦截器 + Controller + 预热 | 2 天 | A |
| C | 生产/消费/DLT + claim_id 幂等 | 1.5 天 | B |
| D | 对账表 + 任务 + 告警 | 1 天 | C |
| E | 二级缓存 + 布隆 + 广播 + 3 个接入点 | 2 天 | A（可与 B/C/D 并行） |
| F | 订阅 + 榜单 + 前端轮询配套 | 1.5 天 | B |
| 联调 | 第 12 章全场景压测验收 | 1.5 天 | 全部 |

合计约 **10.5 人天**。里程碑：A+B+C+D 完成即形成「秒杀 → 异步落库 → 最终一致性」完整闭环，可先行演示/压测；E/F 独立增量。

---

## 附：本方案阅读过的关键源码清单

**hm-dianping**：VoucherOrderServiceImpl / VoucherServiceImpl / SeckillRedisOperator / SeckillAccessInterceptor / RateLimiter / RedisIdWorker / seckill.lua / seckill-rollback.lua / rate-limit.lua / SeckillOrderProducer / SeckillOrderConsumer / SeckillOrderDltConsumer / KafkaConsumerConfig / KafkaTopicConfig / ReconciliationServiceImpl / ReconciliationTask / CacheClient / CacheEventProducer / CacheInvalidationConsumer / StartupInitializer / AlertServiceImpl / application.yaml

**LeoMall**：ARCHITECTURE.md / server/pom.xml / application-core.yml / StateStore / RedisStateStore / CouponClaimLock / WxCouponController / WxOrderService（submit/库存/核销段）/ HomeCacheManager / LoginUserHandlerMethodArgumentResolver / leomall_table.sql（coupon 两表 DDL）/ deploy/cloud/docker-compose.yml

---

## 实施记录（2026-11-30，阶段 A+B+C+D 已落码）

范围确认：**只做优惠券秒杀**（R1=券），E（多级缓存）/F（订阅/榜单）未实施。全模块 `mvn compile` 通过。

### 新增/修改文件清单

**SQL**
- 新增 `sql/migration/20261130_seckill.sql`（活动表 + claim_id 扩展 + 对账日志表）
- 修改 `sql/leomall_table.sql`（同步上述结构）

**leomall-db**（手写注解 Mapper，先例 AgentStatMapper；不触碰 MBG 生成代码）
- domain：`LeomallSeckillCoupon` / `LeomallReconciliationLog` / `SeckillClaimRecord`
- dao：`SeckillCouponMapper`（含 stock>0 乐观扣减）/ `SeckillClaimMapper`（claim_id 读写）/ `ReconciliationLogMapper`
- service：`LeomallSeckillCouponService` / `LeomallSeckillClaimService` / `LeomallReconciliationLogService`

**leomall-core**
- `seckill/SeckillProperties` / `ReconcileProperties`（常驻）；`SeckillRedisOperator` / `RedisIdWorker`（条件装配）
- `ratelimit/FixedWindowRateLimiter`、`alert/AlertService`、`mq/KafkaTopicConfig` / `KafkaConsumerConfig`（DefaultErrorHandler，Boot3 适配）
- `resources/lua/seckill-claim.lua`（限领N张 + KEYS/hash tag + TTL 跟随）/ `seckill-rollback.lua` / `rate-limit.lua`
- `JacksonUtil` 增加 `toBean(String, Class)`；pom 增加 `spring-kafka`（Boot BOM 管版本）
- `application-core.yml`：spring.kafka 可靠性配置 + leomall.seckill/reconcile/alert 开关（默认全关）

**leomall-wx-api**
- `web/WxSeckillController`（POST claim/{couponId}、GET result；ObjectProvider 探测，关闭态返回 764 而非 404）
- `service/SeckillService`（热路径零 DB）/ `SeckillClaimService`（消费端幂等事务）/ `SeckillReconciliationService`
- `mq/SeckillClaimMessage` / `SeckillClaimProducer`（CompletableFuture 回调回滚）/ `SeckillClaimConsumer`（手动ACK + DuplicateKey 幂等）/ `SeckillClaimDltConsumer`（永远ACK）
- `config/SeckillAccessInterceptor`（X-Leomall-Token 同源登录校验 + IP/用户限流）/ `SeckillWebMvcConfiguration` / `SeckillStartupInitializer`（warm 仅补缺）
- `task/SeckillReconciliationTask`（StateStore 锁包裹，多实例防重）
- `util/WxResponseCode` 新增 760–765

**leomall-admin-api**
- `web/AdminSeckillController`（list/read/create/update/delete；准入校验；开始前才允许改/删；权限串 admin:seckill:*，超级管理员 `*` 直接可用）

**deploy**
- `deploy/cloud/docker-compose.yml`：新增 kafka 服务（bitnami/kafka:3.7 KRaft，profile=seckill）+ backend 环境变量

### 启用步骤

1. 执行 `sql/migration/20261130_seckill.sql`
2. 环境：Redis + Kafka 就绪（云端 `docker compose --profile cache --profile seckill up -d --build`）
3. 配置 `LEOMALL_REDIS_ENABLED=true`、`LEOMALL_SECKILL_ENABLED=true`（Kafka 地址默认 kafka:9092 / localhost:9092）
4. 管理端创建秒杀活动（自动 warm Redis）→ H5 调 `POST /leomall/wx/seckill/claim/{couponId}` → 轮询 `GET /leomall/wx/seckill/result?claimId=&couponId=`

### 遗留事项进展（2026-12-01 更新：压测验收完成）

**已完成：**
- ✅ 流水归档清理任务：`wx/task/SeckillFlowArchiveTask`（活动结束 `archive-after-hours=24h` 后，终态流水转存对账日志 ARCHIVED/ARCHIVE，再删 Redis 三键；存在 DEDUCTED 流水则本轮跳过；附带 cleanupMatched 90 天）。配套给 `SeckillReconciliationService.reconcile()` 加"已过归档窗口的活动跳过对账"守卫，防止删键后误报 DB_ONLY。
- ✅ wx 展示接口：`GET /leomall/wx/seckill/list`、`GET /leomall/wx/seckill/info/{couponId}`（允许未登录；拦截器只拦 claim/** 与 result）。
- ✅ h5 秒杀页：`src/views/items/seckill/index.vue`（活动列表 + 抢购 + 1s×15 轮询，SUCCESS 跳我的优惠券）；路由 `/items/seckill`；api.js 四个函数（silentError 由页面处理 429/业务错误）；我的优惠券页入口 banner。`npm run build` 通过。
- ✅ 小程序秒杀页：`pages/seckill/seckill` 四件套 + app.json 注册 + config/api.js 四端点 + coupon 页入口 banner。**未做运行验证**（需微信开发者工具）。
- ✅ 后端增量改动编译通过（leomall-db / leomall-core / leomall-wx-api）。
- ✅ **本机 leomall 库已执行迁移** `sql/migration/20261130_seckill.sql`（leomall_seckill_coupon、leomall_reconciliation_log、coupon_user.claim_id+唯一索引均已验证存在）。

- ✅ **压测验收（2026-12-01，7 场景全部通过）**——详见下节「压测验收记录」。

**仅剩遗留：** 小程序页面运行验证（需微信开发者工具导入 miniprogram/wx，无本地编译手段）。

### 压测验收记录（2026-12-01，本机单机实测）

**环境**：测试后端 8081（leomall-all exec jar，`LEOMALL_SECKILL_ENABLED=true` + `LEOMALL_REDIS_ENABLED=true`，用户 8080 现有实例未动）；MySQL 3306/leomall、Redis 6379、Kafka 4.3.1 KRaft 单节点（9092）均在本机；JMeter 5.6.3 + Java 17。
**资产**：`jmeter/`（prepare-testdata.sql 造数、gen_tokens.py 批量登录、gen_jmx.py 脚本生成器、s1~s3b 四个 JMX、verify.sql、SendMsg.java、README.md）。
**数据**：1000 测试用户 sk0001~sk1000；券 901（库存 100/限领 1）、902（库存 500/限领 2）、903（库存 10000/不限领）。限流用默认配置（IP 50/s、用户 5/s），JMeter 以 X-Forwarded-For 模拟多 IP。

| # | 场景 | 做法 | 结果 | 判定 |
|---|---|---|---|---|
| S1 | 超卖防护 | 1000 用户各抢 1 次券 901（ramp 10s），成功者 1s×15 轮询 | 1000/1000 到达；恰好 100 个 errno=0 + 900 个 762；100 次轮询全部 SUCCESS；DB 记录=100、活动库存=0、Redis stock=0、claimed=100、flow 全 CONFIRMED；无重复 claim_id、无同用户多领 | ✅ |
| S2 | 限领 N 张 | 20 用户各抢 6 次券 902（300ms 间隔） | 每用户恰好 2 个成功（共 40）+ 80 个 763；DB=40 | ✅ |
| S3a | 用户维度限流 | 同一用户 30 并发同 IP | 5 个通过 + 25 个 HTTP 429(errno 765)，精确命中 5/s | ✅ |
| S3b | IP 维度限流 | 100 不同用户同 IP 并发 | 50 个通过 + 50 个 429，精确命中 50/s | ✅ |
| S5 | 投递失败回滚 | 停 Kafka 后 claim 券 903 | Lua 预扣成功（stock 9944→9943）→ 30s 投递超时 → 生产端回调回滚：stock 回补 9944、流水 ROLLED_BACK、result=FAILED、DB 无脏记录 | ✅ |
| S6 | 重复消费幂等 | 用 SendMsg 向 topic 重发已 CONFIRMED 的 claimId | 消费端"领取记录已存在，跳过重复消费"，DB 记录数不变 | ✅ |
| S7 | 对账补偿闭环 | redis-cli 手工构造 DEDUCTED 流水（无 DB 记录）模拟消息丢失 | 对账 27s 检出 REDIS_ONLY → REDRIVE 重投 → 消费端补单成功 → 流水推进 CONFIRMED，Redis/DB 库存一致 | ✅ |

**性能参考**（单机，非吞吐极限测试）：S1 claim 热路径 p50=13ms、avg=113ms、p95≈1.0s、max≈1.1s（尾部延迟来自单机 1000 线程争抢 Tomcat 线程池与压测机自身开销）。

**终态一致性**：901 flow 100 CONFIRMED；902 flow 40 CONFIRMED；903 flow 56 CONFIRMED + 1 ROLLED_BACK（S5）；对账日志无 ROLLBACK 异常、无 DB_ONLY，全部收敛。

**实测发现（不影响正确性，供调优参考）：**
1. **对账首轮重投无退避**：退避公式 `base*(2^retry-1)` 在 retry=0 时为 0，秒杀 burst 期间对账任务会把尚在消费途中的 DEDUCTED 流水立即重投（S1 产生 100 条 REDRIVE）。消费端幂等保证不重复下单，但产生冗余 Kafka 流量。建议后续给重投加最小账龄守卫（如 age≥5s 才重投）或改公式为 `base*2^retry`。
2. **压测机连接风暴**：ramp=2s 时 1000 并发瞬时建连超过 Tomcat accept 队列，471 个连接被拒（非业务错误）；ramp=10s 后 0 拒绝。生产部署关注 Tomcat `accept-count`/`max-connections` 与 Nginx 限流配合。
3. **本机工具链坑**（已写入 jmeter/README.md）：后台 shell PATH 缺 System32，kafka/jmeter 的 bat 脚本失败，均改 java 直启；Kafka Windows 残留 `.checkpoint.deleted` 文件需清理后才能启动；javac 需 `-encoding UTF-8`。

**测试环境现状**：8081 测试实例与 Kafka 仍在运行（可直接联调 h5 秒杀页）；测试数据清理脚本见 jmeter/README.md「清理」节。

### 事故记录：运行中 exec jar 被原地覆盖（2026-12-01 下午）

**现象**：小程序「我的优惠券」三个 tab 全 0、列表空，但 DB 中 user123/sk0001 的领券记录完好。
**根因**：8080（用户实例）与 8081（测试实例）均从 `server/leomall-all/target/leomall-all-0.1.0-exec.jar` 启动；
11:23 的一次 `mvn package` **原地覆盖**了该 jar。Windows 下 Java 以共享写方式打开 zip，覆盖可成功，
但运行中 JVM 按旧偏移懒加载类随即失效 → `NoClassDefFoundError`（8081 返回 500）/请求挂起（8080 超时）→
小程序 mylist 请求失败，页面静默显示空列表。**非业务代码缺陷**（mylist/change/限领逻辑均验证正常）。
**修复**：按原配置重启两实例——8080 用其原环境变量（JWT secret + agent internal token，从 PSReadLine 历史恢复，
未开 Redis/秒杀开关）；8081 改从拷贝 jar `jmeter/run/leomall-8081.jar` 启动（免疫后续重编译）。
重启后验证：8080 coupon/list 返回 2 张券、sk0001 mylist 返回 8 张、home/index 200。
**防复发**：① 重编译后必须重启正在运行该 jar 的实例，禁止"边跑边 package"；
② 长驻实例从拷贝 jar 启动（8081 已照此办理）；③ 排查同类"接口静默失败"先看后端日志有无
`NoClassDefFoundError`/`ClassNotFoundException`，再怀疑业务逻辑。
**附带事实**：user123 密码于 15:23 被修改（非本次事故相关）；券 901-903 于 11:53 被逻辑删除
（清理操作），已领取记录仍可在 mylist 展示（findById 不过滤 deleted），属预期行为。