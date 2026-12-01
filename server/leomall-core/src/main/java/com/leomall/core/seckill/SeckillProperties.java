package com.leomall.core.seckill;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * 优惠券秒杀配置（leomall.seckill.*）。
 * enabled=false（默认）时秒杀链路全部不装配，现有领券/下单路径零影响；
 * enabled=true 前置要求 leomall.redis.enabled=true 且 Kafka 可达。
 */
@Component
@ConfigurationProperties(prefix = "leomall.seckill")
public class SeckillProperties {

    /** 秒杀总开关 */
    private boolean enabled = false;
    /** Redis 已扣减但领券记录未创建的判定超时(秒) */
    private long claimTimeoutSeconds = 300;
    /** 活动结束多少小时后归档流水并清理 Redis 键（须小于 info 键 TTL 的 7 天兜底） */
    private long archiveAfterHours = 24;
    private RateLimit rateLimit = new RateLimit();

    public static class RateLimit {
        /** 单 IP 每窗口最大秒杀请求数 */
        private int ipLimit = 50;
        /** 单用户每窗口最大秒杀请求数 */
        private int userLimit = 5;
        /** 限流窗口(秒) */
        private int windowSeconds = 1;

        public int getIpLimit() {
            return ipLimit;
        }

        public void setIpLimit(int ipLimit) {
            this.ipLimit = ipLimit;
        }

        public int getUserLimit() {
            return userLimit;
        }

        public void setUserLimit(int userLimit) {
            this.userLimit = userLimit;
        }

        public int getWindowSeconds() {
            return windowSeconds;
        }

        public void setWindowSeconds(int windowSeconds) {
            this.windowSeconds = windowSeconds;
        }
    }

    public boolean isEnabled() {
        return enabled;
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
    }

    public long getClaimTimeoutSeconds() {
        return claimTimeoutSeconds;
    }

    public void setClaimTimeoutSeconds(long claimTimeoutSeconds) {
        this.claimTimeoutSeconds = claimTimeoutSeconds;
    }

    public long getArchiveAfterHours() {
        return archiveAfterHours;
    }

    public void setArchiveAfterHours(long archiveAfterHours) {
        this.archiveAfterHours = archiveAfterHours;
    }

    public RateLimit getRateLimit() {
        return rateLimit;
    }

    public void setRateLimit(RateLimit rateLimit) {
        this.rateLimit = rateLimit;
    }
}