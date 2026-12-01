package com.leomall.core.seckill;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;

/**
 * 全局唯一 ID 生成器：(秒级时间戳 - 起点) << 32 | 当日 Redis 自增序列。
 * 产出仅用作秒杀领取凭据号 claim_id（BIGINT 业务号），不触碰任何表的自增主键。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class RedisIdWorker {
    /** 起点时间戳：2026-01-01T00:00:00Z */
    private static final long BEGIN_TIMESTAMP = 1767225600L;
    /** 序列号位数 */
    private static final int COUNT_BITS = 32;

    private final StringRedisTemplate redis;

    public RedisIdWorker(StringRedisTemplate redis) {
        this.redis = redis;
    }

    public long nextId(String keyPrefix) {
        LocalDateTime now = LocalDateTime.now();
        long timestamp = now.toEpochSecond(ZoneOffset.UTC) - BEGIN_TIMESTAMP;

        String date = now.format(DateTimeFormatter.ofPattern("yyyy:MM:dd"));
        String key = "leomall:icr:" + keyPrefix + ":" + date;
        Long count = redis.opsForValue().increment(key);
        if (count != null && count == 1L) {
            // 首次创建时设置 48h 过期，跨天键自然滚动，遵循「禁止无过期键」约定
            redis.expire(key, Duration.ofHours(48));
        }
        return timestamp << COUNT_BITS | (count == null ? 0L : count);
    }
}