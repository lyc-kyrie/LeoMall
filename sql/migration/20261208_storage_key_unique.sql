-- ============================================================
-- leomall_storage.key 唯一索引迁移（2026-12-08）
--   直传登记是 check-then-insert，key 无唯一约束时并发会产生重复行；
--   重复行会让 findByKey（selectOneByExample）抛 TooManyResultsException，
--   连带 /fetch、/download、重复 /register 全部 500。
-- 前置：无
-- 执行：mysql -u<user> -p leomall < 20261208_storage_key_unique.sql
-- 幂等：先去重再加唯一索引；索引已存在时 ALTER 报 1061，可忽略（末尾有说明）
-- ============================================================
SET NAMES utf8mb4;

-- 1. 去重：同 key 只保留 id 最小的一行。重复行本身就是并发写入产生的脏数据。
--    用派生表避免 MySQL 对「子查询同表」的限制。
DELETE FROM `leomall_storage`
WHERE `id` NOT IN (
  SELECT keep_id FROM (
    SELECT MIN(`id`) AS keep_id FROM `leomall_storage` GROUP BY `key`
  ) AS keep
);

-- 2. 唯一索引：让并发登记在第二笔写入时直接冲突，由业务侧回查后幂等返回。
--    若索引已存在（1061 Duplicate key name），本行可跳过，不影响后续。
ALTER TABLE `leomall_storage` ADD UNIQUE KEY `uk_key` (`key`);
