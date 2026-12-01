package com.leomall.core.ratelimit;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;

import java.util.Collections;

/**
 * 基于 Redis Lua 的固定窗口限流器（原子计数）。
 * 与 StateStore.increment 的区别：仅首次访问设置窗口过期时间，
 * 窗口不会被后续请求顺延，高压下窗口按期滚动。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class FixedWindowRateLimiter {

    private static final DefaultRedisScript<Long> RATE_LIMIT_SCRIPT;

    static {
        RATE_LIMIT_SCRIPT = new DefaultRedisScript<>();
        RATE_LIMIT_SCRIPT.setLocation(new ClassPathResource("lua/rate-limit.lua"));
        RATE_LIMIT_SCRIPT.setResultType(Long.class);
    }

    private final StringRedisTemplate redis;

    public FixedWindowRateLimiter(StringRedisTemplate redis) {
        this.redis = redis;
    }

    /**
     * 尝试获取一次访问许可。
     *
     * @param key           限流键(含维度前缀与维度值)
     * @param limit         窗口内最大放行次数
     * @param windowSeconds 窗口秒数
     * @return true 放行 / false 触发限流
     */
    public boolean tryAcquire(String key, int limit, int windowSeconds) {
        Long result = redis.execute(RATE_LIMIT_SCRIPT, Collections.singletonList(key),
                String.valueOf(limit), String.valueOf(windowSeconds));
        return result != null && result == 1L;
    }
}