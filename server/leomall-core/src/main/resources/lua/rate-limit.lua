-- ============================================================
-- LeoMall 固定窗口限流脚本（原子）
-- 注意：与 StateStore.increment 不同，本脚本仅首次访问设置过期时间，
-- 窗口不会被后续请求顺延（真·固定窗口语义）。
-- KEYS[1]=限流键  ARGV[1]=阈值limit  ARGV[2]=窗口秒数
-- 返回码: 1 放行 / 0 触发限流
-- ============================================================

local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])

local current = redis.call('incr', key)
if (current == 1) then
    redis.call('expire', key, window)
end
if (current > limit) then
    return 0
end
return 1