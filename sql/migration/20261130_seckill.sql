-- ============================================================
-- 优惠券秒杀改造 迁移脚本（2026-11-30）
-- 对应方案：docs/SECKILL-INTEGRATION-PLAN.md 第 4/5/6 章
-- 执行方式：mysql -u<user> -p leomall < 20261130_seckill.sql
-- 幂等性：重复执行前请自行确认（ALTER 不可重复执行）
-- ============================================================

-- 1. 秒杀活动表（承载抢购时间窗与活动库存，不改动 leomall_coupon 原语义）
CREATE TABLE IF NOT EXISTS `leomall_seckill_coupon` (
  `coupon_id` int(11) NOT NULL COMMENT '关联 leomall_coupon.id',
  `stock` int(11) NOT NULL COMMENT '活动库存（必须>0）',
  `begin_time` datetime NOT NULL COMMENT '抢购开始时间',
  `end_time` datetime NOT NULL COMMENT '抢购结束时间',
  `add_time` datetime DEFAULT NULL COMMENT '创建时间',
  `update_time` datetime DEFAULT NULL COMMENT '更新时间',
  PRIMARY KEY (`coupon_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠券秒杀活动表';

-- 2. 领券记录扩展：秒杀领取凭据号（业务幂等键）
--    NULL 不参与唯一约束，普通领券路径 claim_id 为 NULL，存量数据零影响
ALTER TABLE `leomall_coupon_user`
  ADD COLUMN `claim_id` bigint DEFAULT NULL COMMENT '秒杀领取凭据号（业务幂等键）' AFTER `coupon_id`,
  ADD UNIQUE KEY `uk_claim_id` (`claim_id`);

-- 3. 秒杀对账日志表（Redis 扣减流水 / DB 领券记录 / 日志 三方校验）
CREATE TABLE IF NOT EXISTS `leomall_reconciliation_log` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `coupon_id` int(11) NOT NULL COMMENT '优惠券ID',
  `claim_id` bigint NOT NULL COMMENT '领取凭据号',
  `user_id` int(11) NOT NULL COMMENT '用户ID',
  `redis_state` varchar(31) DEFAULT NULL COMMENT 'DEDUCTED/CONFIRMED/ROLLED_BACK/MISSING',
  `db_state` varchar(31) DEFAULT NULL COMMENT 'EXISTS/MISSING',
  `diff_type` varchar(31) NOT NULL COMMENT 'MATCHED/REDIS_ONLY/DB_ONLY',
  `action` varchar(31) NOT NULL COMMENT 'NONE/REDRIVE/ROLLBACK',
  `retry_count` int NOT NULL DEFAULT '0' COMMENT '重投次数',
  `detail` varchar(511) DEFAULT NULL COMMENT '明细',
  `add_time` datetime DEFAULT NULL COMMENT '创建时间',
  PRIMARY KEY (`id`),
  KEY `idx_coupon_claim` (`coupon_id`,`claim_id`),
  KEY `idx_diff_type` (`diff_type`,`add_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='秒杀对账日志表';