-- ============================================================
-- 秒杀压测造数脚本（仅本机测试用，配套 jmeter/README.md）
-- 内容：1000 测试用户 + 3 张测试券(901/902/903) + 3 个秒杀活动
-- 可重复执行：用户 INSERT IGNORE；券/活动先删后插（会重置活动库存）
-- 注意：重跑本脚本后需重启 8081 测试实例（或删除 Redis 秒杀键）重新 warm
-- ============================================================

-- 1. 测试用户 sk0001..sk1000，密码统一 user123（BCrypt 哈希取自 sql/leomall_data.sql 种子数据）
INSERT IGNORE INTO leomall_user (username, password, nickname, add_time, update_time)
WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 1000)
SELECT CONCAT('sk', LPAD(n, 4, '0')),
       '$2a$10$lTu9qi0hr19OC800Db.eludFr0AXuJUSrMHi/iPYhKRlPFeqJxlye',
       CONCAT('秒杀测试', n), NOW(), NOW()
FROM seq;

-- 2. 清理上一轮压测痕迹（仅限测试券 901/902/903）
DELETE FROM leomall_coupon_user WHERE coupon_id IN (901, 902, 903);
DELETE FROM leomall_reconciliation_log WHERE coupon_id IN (901, 902, 903);
DELETE FROM leomall_seckill_coupon WHERE coupon_id IN (901, 902, 903);
DELETE FROM leomall_coupon WHERE id IN (901, 902, 903);

-- 3. 测试券：901 超卖场景(限领1) / 902 限领场景(限领2) / 903 限流场景(不限领)
--    time_type=1 固定有效期；total=0 表示券本身不限量，活动库存由秒杀表控制
INSERT INTO leomall_coupon
  (id, name, `desc`, tag, total, discount, min, `limit`, type, status,
   goods_type, goods_value, time_type, days, start_time, end_time, add_time, update_time, deleted)
VALUES
  (901, '秒杀测试-超卖100', '压测专用券', '压测', 0, 10.00, 100.00, 1, 0, 0,
   0, '[]', 1, 0, DATE_SUB(NOW(), INTERVAL 1 DAY), DATE_ADD(NOW(), INTERVAL 30 DAY), NOW(), NOW(), 0),
  (902, '秒杀测试-限领2', '压测专用券', '压测', 0, 10.00, 100.00, 2, 0, 0,
   0, '[]', 1, 0, DATE_SUB(NOW(), INTERVAL 1 DAY), DATE_ADD(NOW(), INTERVAL 30 DAY), NOW(), NOW(), 0),
  (903, '秒杀测试-限流', '压测专用券', '压测', 0, 10.00, 100.00, 0, 0, 0,
   0, '[]', 1, 0, DATE_SUB(NOW(), INTERVAL 1 DAY), DATE_ADD(NOW(), INTERVAL 30 DAY), NOW(), NOW(), 0);

-- 4. 秒杀活动：窗口 now-5min ~ now+3h（覆盖整轮压测）
INSERT INTO leomall_seckill_coupon (coupon_id, stock, begin_time, end_time, add_time, update_time)
VALUES
  (901, 100,   DATE_SUB(NOW(), INTERVAL 5 MINUTE), DATE_ADD(NOW(), INTERVAL 3 HOUR), NOW(), NOW()),
  (902, 500,   DATE_SUB(NOW(), INTERVAL 5 MINUTE), DATE_ADD(NOW(), INTERVAL 3 HOUR), NOW(), NOW()),
  (903, 10000, DATE_SUB(NOW(), INTERVAL 5 MINUTE), DATE_ADD(NOW(), INTERVAL 3 HOUR), NOW(), NOW());