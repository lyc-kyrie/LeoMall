# 架构决策记录（ADR）

记录 LeoMall 关键架构决策的「背景 → 备选 → 决策 → 后果」，便于追溯与复评。
新增决策按编号递增；决策被推翻时新建 ADR 并将旧篇标记为 Superseded，不删除历史。

| 编号 | 决策 | 状态 |
|---|---|---|
| [ADR-001](ADR-001-seckill-kafka.md) | 秒杀消息队列选 Kafka 而非 Redis Stream | Accepted |
| [ADR-002](ADR-002-pay-v2-to-v3.md) | 微信支付 v2 现状与 v3 迁移决策 | Accepted |
| [ADR-003](ADR-003-pay-mock.md) | pay-mock 演示口径与转正条件 | Accepted |
| [ADR-004](ADR-004-lock-statestore.md) | 分布式锁用 StateStore SETNX+token，不引入 Redisson 锁 | Accepted |
| [ADR-005](ADR-005-single-compose.md) | 单机 docker-compose 而非 K8s/微服务 | Accepted |