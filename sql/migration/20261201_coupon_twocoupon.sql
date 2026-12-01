-- ============================================================
-- 优惠券结构收敛为「两张券」迁移脚本（2026-12-01）
--   券1(id=1) 全场通用券：total=0（不限量），每人限领 1 张，直接领取
--   券2(id=2) 限时秒杀券：total=20（限量），仅可通过秒杀页抢购
-- 前置：已执行 20261130_seckill.sql（秒杀表与 claim_id 字段存在）
-- 执行：mysql -u<user> -p leomall < 20261201_coupon_twocoupon.sql
-- 幂等：UPDATE / INSERT..NOT EXISTS 均可重复执行
-- ============================================================
SET NAMES utf8mb4;

-- 1. 券1：普通券，不限量（total=0 即无限量）
UPDATE `leomall_coupon`
SET `name` = '全场通用券',
    `desc` = '全场通用，不限量领取',
    `tag` = '不限量',
    `total` = 0,
    `discount` = 5.00,
    `min` = 99.00,
    `limit` = 1,
    `type` = 0,
    `status` = 0,
    `time_type` = 0,
    `days` = 30,
    `deleted` = 0,
    `update_time` = NOW()
WHERE `id` = 1;

-- 2. 券2：秒杀券，限量 20 张（复用存量 id=2，避免历史领券记录失去关联）
UPDATE `leomall_coupon`
SET `name` = '限时秒杀券',
    `desc` = '秒杀专享，限量抢购',
    `tag` = '限量',
    `total` = 20,
    `discount` = 10.00,
    `min` = 99.00,
    `limit` = 1,
    `type` = 0,
    `status` = 0,
    `time_type` = 0,
    `days` = 7,
    `deleted` = 0,
    `update_time` = NOW()
WHERE `id` = 2;

-- 3. 秒杀活动：绑定券2，初始库存 20，窗口 3 天（存量活动直接重置）
INSERT INTO `leomall_seckill_coupon`
(`coupon_id`, `stock`, `begin_time`, `end_time`, `add_time`, `update_time`)
SELECT 2, 20, NOW(), DATE_ADD(NOW(), INTERVAL 3 DAY), NOW(), NOW()
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM `leomall_seckill_coupon` WHERE `coupon_id` = 2);

UPDATE `leomall_seckill_coupon`
SET `stock` = 20,
    `begin_time` = NOW(),
    `end_time` = DATE_ADD(NOW(), INTERVAL 3 DAY),
    `update_time` = NOW()
WHERE `coupon_id` = 2;

-- 4. 其余券逻辑下架（含压测遗留的 901/902/903），保证领券列表只剩两张
UPDATE `leomall_coupon`
SET `deleted` = 1, `update_time` = NOW()
WHERE `id` NOT IN (1, 2);

-- 5. 清掉非目标券的秒杀活动配置（压测遗留 901/902/903），避免秒杀页继续展示测试活动
DELETE FROM `leomall_seckill_coupon` WHERE `coupon_id` NOT IN (1, 2);

-- 6. 校验结果
SELECT `id`, `name`, `total`, `discount`, `min`, `limit`, `days`, `deleted`
FROM `leomall_coupon` WHERE `deleted` = 0 ORDER BY `id`;

SELECT `coupon_id`, `stock`, `begin_time`, `end_time` FROM `leomall_seckill_coupon`;

-- 注意：DB 已更新，但 Redis 可能残留旧活动键（旧库存/旧窗口）。
-- 重启 wx-api 会触发 SeckillStartupInitializer 预热；如需不重启立即生效，先清旧键：
--   redis-cli --scan --pattern 'leomall:seckill:*' | xargs -r redis-cli del
