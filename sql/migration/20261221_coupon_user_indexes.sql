-- ============================================================
-- 领券记录表索引补全（2026-12-21，C3 soak 发现）
-- 背景：leomall_coupon_user 仅有 PRIMARY(id) 与 uk_claim_id。
--   1) 消费端限领兜底 countUserAndCoupon(user_id, coupon_id, deleted) 全表扫描，
--      持续压测下记录数增长 -> 消费吞吐死亡螺旋（30min soak 实测 lag 从 3k 扩到 100k+）；
--   2) 对账 listByCoupon(coupon_id, deleted) 每 30s 全表扫描。
-- 消费 lag 超过 claim-timeout-seconds(300s) 会触发对账回滚在途 claim，
-- 配合 SeckillClaimService 的 N8 流水状态防护（同日代码修复）闭环资损竞态。
-- 执行：mysql -u<user> -p leomall < 20261221_coupon_user_indexes.sql
-- 幂等性：ALTER 不可重复执行（重复执行报 Duplicate key name，先 SHOW INDEX 确认）。
-- ============================================================

ALTER TABLE `leomall_coupon_user`
  ADD KEY `idx_user_coupon` (`user_id`,`coupon_id`,`deleted`),
  ADD KEY `idx_coupon_deleted` (`coupon_id`,`deleted`);