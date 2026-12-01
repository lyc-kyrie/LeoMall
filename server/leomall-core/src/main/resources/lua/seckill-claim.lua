-- ============================================================
-- LeoMall 优惠券秒杀预扣脚本（原子执行）
-- 移植自 hm-dianping seckill.lua，适配点：
--   1) KEYS 显式传入 + hash tag，兼容 Redis Cluster
--   2) 一人一单(Set) 改为 限领N张(Hash计数)，limit 存于 info Hash
--   3) claimed/flow 键 TTL 跟随 info 键，禁止无过期时间的键
-- KEYS[1]=info键 KEYS[2]=claimed键 KEYS[3]=flow键
-- ARGV[1]=userId ARGV[2]=claimId ARGV[3]=nowMillis ARGV[4]=couponId
-- 返回码:
--   0  成功(已扣库存/已记限领计数/已写扣减流水)
--   1  抢购尚未开始
--   2  抢购已经结束
--   3  库存不足
--   4  超过限领数量
--  -1  活动未加载到Redis
-- ============================================================

local userId = ARGV[1]
local claimId = ARGV[2]
local now = tonumber(ARGV[3])
local couponId = ARGV[4]

-- 1.活动是否存在
if (redis.call('exists', KEYS[1]) == 0) then
    return -1
end

-- 2.抢购时间窗校验
local beginTime = tonumber(redis.call('hget', KEYS[1], 'beginTime'))
local endTime = tonumber(redis.call('hget', KEYS[1], 'endTime'))
if (beginTime ~= nil and now < beginTime) then
    return 1
end
if (endTime ~= nil and now > endTime) then
    return 2
end

-- 3.库存校验
local stock = tonumber(redis.call('hget', KEYS[1], 'stock'))
if (stock == nil or stock <= 0) then
    return 3
end

-- 4.限领校验(limit=0 表示不限领；秒杀准入默认要求 limit>=1)
local limit = tonumber(redis.call('hget', KEYS[1], 'limit') or '0')
local claimed = tonumber(redis.call('hget', KEYS[2], userId) or '0')
if (limit > 0 and claimed >= limit) then
    return 4
end

-- 5.扣减库存
redis.call('hincrby', KEYS[1], 'stock', -1)
-- 6.限领计数 +1
redis.call('hincrby', KEYS[2], userId, 1)
-- 7.记录扣减流水: claimId -> userId|couponId|ts|status|retry
redis.call('hset', KEYS[3], claimId, userId .. '|' .. couponId .. '|' .. ARGV[3] .. '|DEDUCTED|0')

-- 8.claimed/flow 键 TTL 跟随 info 键(活动结束+归档窗口的兜底过期)
local ttl = redis.call('pttl', KEYS[1])
if (ttl > 0) then
    redis.call('pexpire', KEYS[2], ttl)
    redis.call('pexpire', KEYS[3], ttl)
end

return 0