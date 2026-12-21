package com.leomall.core.seckill;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * 秒杀对账补偿配置（leomall.reconcile.*）。
 */
@Component
@ConfigurationProperties(prefix = "leomall.reconcile")
public class ReconcileProperties {

    /** 对账任务开关（受 leomall.seckill.enabled 约束） */
    private boolean enabled = true;
    /** 对账任务间隔(毫秒) */
    private long fixedDelay = 30000;
    /** 单笔异常最大重投次数 */
    private int maxRetry = 3;
    /** 指数退避基数(秒)，第 n 次重投等待 base*(2^n-1) 秒 */
    private long backoffBaseSeconds = 5;
    /**
     * 重投最小账龄(秒)（N6）：retry=0 时退避公式值为 0，burst 期间会把尚在
     * 消费途中的流水立即重投（压测观察到冗余 REDRIVE）。任何重投前流水账龄
     * 必须不小于该值，给消费端留出正常处理窗口。
     */
    private long minRedriveAgeSeconds = 5;

    public boolean isEnabled() {
        return enabled;
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
    }

    public long getFixedDelay() {
        return fixedDelay;
    }

    public void setFixedDelay(long fixedDelay) {
        this.fixedDelay = fixedDelay;
    }

    public int getMaxRetry() {
        return maxRetry;
    }

    public void setMaxRetry(int maxRetry) {
        this.maxRetry = maxRetry;
    }

    public long getBackoffBaseSeconds() {
        return backoffBaseSeconds;
    }

    public void setBackoffBaseSeconds(long backoffBaseSeconds) {
        this.backoffBaseSeconds = backoffBaseSeconds;
    }

    public long getMinRedriveAgeSeconds() {
        return minRedriveAgeSeconds;
    }

    public void setMinRedriveAgeSeconds(long minRedriveAgeSeconds) {
        this.minRedriveAgeSeconds = minRedriveAgeSeconds;
    }
}