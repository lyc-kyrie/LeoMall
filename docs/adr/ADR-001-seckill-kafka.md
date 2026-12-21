# ADR-001：秒杀消息队列选 Kafka 而非 Redis Stream

- 状态：Accepted（2026-11-30 实施，2026-12-21 补记）
- 关联：`docs/SECKILL-INTEGRATION-PLAN.md`、`server/leomall-wx-api/.../mq/`

## 背景

优惠券秒杀需要「Redis 原子预扣 → 异步落库」的削峰链路。预扣与落库之间必须保证
**不丢单**：投递失败要回滚预扣，消费失败要可重投，极端不一致要可对账补偿。
项目已引入 Redis（StateStore），Redis Stream 看似可以省掉一个组件。

## 备选

1. **Redis Stream**（消费组 + XACK + PEL）：零新增组件；但持久化语义依赖 RDB/AOF
   配置，主从切换可能丢未同步消息；DLT/重投/保留策略需自研；与 Redis 单点故障域绑定
   （Redis 宕机同时失去限流/预扣/队列）。
2. **RocketMQ**：事务消息/延迟消息成熟；但团队无运维经验，新增组件成本与 Kafka 相当
   而生态资料少于 Kafka。
3. **Kafka**（选定）：acks=all + 幂等生产者 + 手动 ACK + DLT + 按时间保留，
   可靠性语义完整且可验证；与 Redis 故障域分离。

## 决策

选 Kafka（KRaft 单节点起步）。配套闭环：

- 生产端 `acks=all` + `enable.idempotence=true`，`whenComplete` 投递失败立即回滚预扣；
- 消费端手动 ACK，毒消息（解析失败）直接 ACK 丢弃，业务失败不 ACK 触发重投，
  重试耗尽进 `seckill-claim.DLT`（DLT 消费者永远 ACK + 告警）；
- 30s 对账任务补偿 Redis 流水 ↔ DB 差异（REDIS_ONLY 回滚/重投，DB_ONLY 告警）；
- 消费幂等：claimId 业务键 + `uk_claim_id` 唯一索引兜底。

## 后果

- 新增 Kafka 组件与运维面；单节点副本 1 的可靠性缺口已登记风险（见 ADR-005 风险表），
  对外正式运营需 3 Broker + `min.insync.replicas=2`。
- 可靠性语义可被 jmeter S4/S5/S6/S7 场景实证（停 Kafka 30s 回滚、重复消费幂等、
  对账 27s 补单均已验收通过，2026-12-01）。
- 若未来 Redis 升哨兵/集群且团队评估 Stream 语义足够，可重评本决策（新建 ADR）。