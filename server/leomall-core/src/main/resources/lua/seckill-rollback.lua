-- ============================================================
-- LeoMall 优惠券秒杀回滚脚本（幂等）
-- 用于消息投递/消费失败、超时未落库时恢复库存与限领计数
-- KEYS[1]=info键 KEYS[2]=claimed键 KEYS[3]=flow键
-- ARGV[1]=userId ARGV[2]=claimId
-- 返回码:
--   1  本次执行了回滚
--   0  无需回滚(流水不存在或已回滚, 幂等)
-- ============================================================

local userId = ARGV[1]
local claimId = ARGV[2]

-- 1.读取扣减流水
local rec = redis.call('hget', KEYS[3], claimId)
if (not rec) then
    return 0
end

-- 2.解析 userId|couponId|ts|status|retry
local parts = {}
for part in string.gmatch(rec, '([^|]+)') do
    parts[#parts + 1] = part
end
local status = parts[4]
if (status == 'ROLLED_BACK') then
    return 0
end

-- 3.恢复库存
if (redis.call('exists', KEYS[1]) == 1) then
    redis.call('hincrby', KEYS[1], 'stock', 1)
end
-- 4.限领计数 -1(仅当 >0，防负数)
local claimed = tonumber(redis.call('hget', KEYS[2], userId) or '0')
if (claimed > 0) then
    redis.call('hincrby', KEYS[2], userId, -1)
end
-- 5.流水状态置为 ROLLED_BACK(保留审计)
local retry = parts[5] or '0'
redis.call('hset', KEYS[3], claimId, parts[1] .. '|' .. parts[2] .. '|' .. parts[3] .. '|ROLLED_BACK|' .. retry)

return 1