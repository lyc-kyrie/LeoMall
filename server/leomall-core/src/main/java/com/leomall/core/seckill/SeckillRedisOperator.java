package com.leomall.core.seckill;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 秒杀 Redis Lua 脚本执行器。
 * 统一封装「预扣减」与「幂等回滚」两段脚本，供秒杀服务、生产者失败回调、
 * 死信消费者、对账补偿任务复用。
 *
 * Key 设计（hash tag 保证同活动三键同 slot，兼容 Redis Cluster）：
 *   leomall:seckill:{couponId}:info    Hash  stock/beginTime/endTime/limit
 *   leomall:seckill:{couponId}:claimed Hash  userId -> 已领张数
 *   leomall:seckill:{couponId}:flow    Hash  claimId -> userId|couponId|ts|status|retry
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillRedisOperator {
    private static final Log logger = LogFactory.getLog(SeckillRedisOperator.class);

    public static final String FLOW_DEDUCTED = "DEDUCTED";
    public static final String FLOW_CONFIRMED = "CONFIRMED";
    public static final String FLOW_ROLLED_BACK = "ROLLED_BACK";

    private static final DefaultRedisScript<Long> CLAIM_SCRIPT;
    private static final DefaultRedisScript<Long> ROLLBACK_SCRIPT;

    static {
        CLAIM_SCRIPT = new DefaultRedisScript<>();
        CLAIM_SCRIPT.setLocation(new ClassPathResource("lua/seckill-claim.lua"));
        CLAIM_SCRIPT.setResultType(Long.class);

        ROLLBACK_SCRIPT = new DefaultRedisScript<>();
        ROLLBACK_SCRIPT.setLocation(new ClassPathResource("lua/seckill-rollback.lua"));
        ROLLBACK_SCRIPT.setResultType(Long.class);
    }

    private final StringRedisTemplate redis;

    public SeckillRedisOperator(StringRedisTemplate redis) {
        this.redis = redis;
    }

    public static String infoKey(Integer couponId) {
        return "leomall:seckill:{" + couponId + "}:info";
    }

    public static String claimedKey(Integer couponId) {
        return "leomall:seckill:{" + couponId + "}:claimed";
    }

    public static String flowKey(Integer couponId) {
        return "leomall:seckill:{" + couponId + "}:flow";
    }

    private static List<String> keys(Integer couponId) {
        return Arrays.asList(infoKey(couponId), claimedKey(couponId), flowKey(couponId));
    }

    /**
     * 秒杀预扣减(原子)：活动状态校验 + 库存扣减 + 限领计数 + 扣减流水记录。
     *
     * @return 0成功 / 1未开始 / 2已结束 / 3库存不足 / 4超过限领 / -1活动未加载
     */
    public long deduct(Integer couponId, Integer userId, Long claimId) {
        Long result = redis.execute(CLAIM_SCRIPT, keys(couponId),
                userId.toString(), claimId.toString(),
                String.valueOf(System.currentTimeMillis()), couponId.toString());
        return result == null ? -1L : result;
    }

    /**
     * 幂等回滚：恢复库存 + 限领计数 -1 + 流水状态置 ROLLED_BACK。
     *
     * @return 1执行了回滚 / 0无需回滚(流水不存在或已回滚)
     */
    public long rollback(Integer couponId, Integer userId, Long claimId) {
        Long result = redis.execute(ROLLBACK_SCRIPT, keys(couponId),
                userId.toString(), claimId.toString());
        return result == null ? 0L : result;
    }

    /**
     * 将秒杀活动写入 Redis Hash，供 Lua 原子校验。
     * beginTime/endTime 以毫秒时间戳存储，与 System.currentTimeMillis() 对齐。
     * info 键 TTL = 距活动结束时长 + 7 天归档窗口（兜底防泄漏，遵循项目「禁止无过期键」约定）；
     * claimed/flow 键的 TTL 由 Lua 在首次写入时跟随 info 键设置。
     */
    public void loadCoupon(Integer couponId, Integer stock, LocalDateTime beginTime,
                           LocalDateTime endTime, Integer limit) {
        String key = infoKey(couponId);
        Map<String, String> map = new HashMap<>(4);
        map.put("stock", String.valueOf(stock == null ? 0 : stock));
        map.put("beginTime", String.valueOf(toEpochMilli(beginTime)));
        map.put("endTime", String.valueOf(toEpochMilli(endTime)));
        map.put("limit", String.valueOf(limit == null ? 1 : limit));
        redis.opsForHash().putAll(key, map);

        Duration ttl = Duration.ofDays(7);
        if (endTime != null) {
            Duration untilEnd = Duration.between(LocalDateTime.now(), endTime);
            if (!untilEnd.isNegative()) {
                ttl = untilEnd.plusDays(7);
            }
        }
        redis.expire(key, ttl);
        logger.debug("秒杀活动已加载到Redis couponId=" + couponId + ", stock=" + stock);
    }

    /** 活动是否已加载(Hash存在)。供启动 warm 使用：仅在未加载时写入，避免重启覆盖在途扣减。 */
    public boolean isLoaded(Integer couponId) {
        return Boolean.TRUE.equals(redis.hasKey(infoKey(couponId)));
    }

    /** 删除活动三键（活动未开始即删除/下线时使用） */
    public void evictActivity(Integer couponId) {
        redis.delete(keys(couponId));
    }

    /** 读取某活动的全部扣减流水：field=claimId, value=userId|couponId|ts|status|retry */
    public Map<Object, Object> getFlows(Integer couponId) {
        return redis.opsForHash().entries(flowKey(couponId));
    }

    /** 读取单条流水的状态段；流水不存在返回 null */
    public String getFlowStatus(Integer couponId, Long claimId) {
        Object rec = redis.opsForHash().get(flowKey(couponId), claimId.toString());
        if (rec == null) {
            return null;
        }
        String[] parts = rec.toString().split("\\|", -1);
        return parts.length >= 5 ? parts[3] : null;
    }

    /** 领券记录落库成功后，流水由 DEDUCTED 推进为 CONFIRMED(不覆盖已回滚记录) */
    public void markConfirmed(Integer couponId, Long claimId) {
        String key = flowKey(couponId);
        Object rec = redis.opsForHash().get(key, claimId.toString());
        if (rec == null) {
            return;
        }
        String[] parts = rec.toString().split("\\|", -1);
        if (parts.length < 5 || !FLOW_DEDUCTED.equals(parts[3])) {
            return;
        }
        String newRec = parts[0] + "|" + parts[1] + "|" + parts[2] + "|" + FLOW_CONFIRMED + "|" + parts[4];
        redis.opsForHash().put(key, claimId.toString(), newRec);
    }

    /** 重投时递增流水的重试计数，返回递增后的值；记录不存在返回 -1 */
    public int incrementRetry(Integer couponId, Long claimId) {
        String key = flowKey(couponId);
        Object rec = redis.opsForHash().get(key, claimId.toString());
        if (rec == null) {
            return -1;
        }
        String[] parts = rec.toString().split("\\|", -1);
        if (parts.length < 5) {
            return -1;
        }
        int retry;
        try {
            retry = Integer.parseInt(parts[4]);
        } catch (NumberFormatException e) {
            retry = 0;
        }
        retry++;
        String newRec = parts[0] + "|" + parts[1] + "|" + parts[2] + "|" + parts[3] + "|" + retry;
        redis.opsForHash().put(key, claimId.toString(), newRec);
        return retry;
    }

    private static long toEpochMilli(LocalDateTime time) {
        return time == null ? 0L : time.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli();
    }
}