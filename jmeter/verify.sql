-- ============================================================
-- 秒杀压测校验 SQL（配合 jmeter/README.md 各场景预期）
-- ============================================================

-- S1 超卖校验：db_records_901 必须 = 100；remaining_stock_901 必须 = 0
SELECT COUNT(*) AS db_records_901 FROM leomall_coupon_user WHERE coupon_id = 901 AND deleted = 0;
SELECT stock AS remaining_stock_901 FROM leomall_seckill_coupon WHERE coupon_id = 901;
-- 重复 claim_id / 同用户多领：两个结果集都必须为空
SELECT claim_id, COUNT(*) c FROM leomall_coupon_user
 WHERE coupon_id = 901 GROUP BY claim_id HAVING c > 1;
SELECT user_id, COUNT(*) c FROM leomall_coupon_user
 WHERE coupon_id = 901 AND deleted = 0 GROUP BY user_id HAVING c > 1;

-- S2 限领校验：total_902 = 40（20用户×2张）；max_per_user = 2
SELECT COUNT(*) AS total_902, COUNT(DISTINCT user_id) AS users_902
  FROM leomall_coupon_user WHERE coupon_id = 902 AND deleted = 0;
SELECT MAX(c) AS max_per_user FROM (
  SELECT user_id, COUNT(*) c FROM leomall_coupon_user
   WHERE coupon_id = 902 AND deleted = 0 GROUP BY user_id) t;

-- S3 限流校验：903 落库数 = 通过限流的请求数（s3a≈5 + s3b≈50，以 JTL 为准）
SELECT COUNT(*) AS db_records_903 FROM leomall_coupon_user WHERE coupon_id = 903 AND deleted = 0;

-- 对账校验：对账日志为追加式历史——正常落库由消费端直接 markConfirmed，
-- 对账循环对终态流水跳过，故 MATCHED 行仅出现在「DB 已落但流水仍 DEDUCTED」的竞态/崩溃场景。
-- 收敛判据：无 DB_ONLY 行、无卡死 DEDUCTED 流水（HVALS 全为 CONFIRMED/ROLLED_BACK）；
-- 故障场景(S5/S7)产生的 REDRIVE/ROLLBACK 行属预期历史证据，不算残留异常。
SELECT coupon_id, diff_type, action, COUNT(*) AS cnt
  FROM leomall_reconciliation_log
 WHERE coupon_id IN (901, 902, 903)
 GROUP BY coupon_id, diff_type, action;

-- 残留异常明细：仅 DB_ONLY 与未收敛 REDIS_ONLY 需人工介入（故障演练历史行除外）
SELECT * FROM leomall_reconciliation_log
 WHERE coupon_id IN (901, 902, 903) AND diff_type = 'DB_ONLY'
 ORDER BY id DESC LIMIT 20;