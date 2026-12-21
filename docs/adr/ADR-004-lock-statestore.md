# ADR-004：分布式锁用 StateStore SETNX+token，不引入 Redisson 锁

- 状态：Accepted（2026-11-30 实施，2026-12-21 补记）
- 关联：`StateStore`/`RedisStateStore`、`CouponClaimLock`、`SeckillReconciliationTask`、
  `SECKILL-INTEGRATION-PLAN.md` D12

## 背景

领券/兑换需要「用户+券」串行锁消除 check-then-act 竞态；对账/归档任务需要
多实例互斥锁。项目已有 StateStore 抽象（Redis 启用走 Redis，未启用降级进程内），
且秒杀方案因布隆过滤器引入了 Redisson 依赖。

## 备选

1. **Redisson 分布式锁**（RLock）：功能全（看门狗续期/可重入）；但与 StateStore
   形成双套锁语义，本地无 Redis 时行为分叉，且 RLock 的 Lua 与本项目锁键命名/
   TTL 治理不一致。
2. **StateStore SETNX + token 释放 + TTL 兜底**（选定）：与现有抽象一致，
   Redis 关闭时进程内锁行为等价（单机开发/测试零依赖）；token 释放防误删他人锁，
   TTL 兜底防持锁实例崩溃死锁。

## 决策

锁一律走 StateStore：`CouponClaimLock`（TTL 10s，短自旋 3s）、对账任务锁
（TTL 25s < 30s 周期）、归档任务锁（TTL 10min）。Redisson 仅用于布隆过滤器
（`RBloomFilter`），不用于锁。

## 后果

- 无看门狗续期：持锁操作必须远短于 TTL（领券事务毫秒级、对账秒级，满足）；
  若未来出现长事务持锁需求，需重评本决策。
- 锁语义可被 InMemoryStateStoreTest 与集成回归覆盖，行为在 Redis 开/关两态一致。