package com.leomall.wx.mq;

/**
 * 秒杀领券异步落库消息。
 * claimId 为业务唯一标识：Kafka 消息 key（同凭据同分区保序）+ 消费端幂等键。
 */
public class SeckillClaimMessage {
    private long claimId;
    private int userId;
    private int couponId;
    private long ts;

    public SeckillClaimMessage() {
    }

    public SeckillClaimMessage(long claimId, int userId, int couponId, long ts) {
        this.claimId = claimId;
        this.userId = userId;
        this.couponId = couponId;
        this.ts = ts;
    }

    public long getClaimId() {
        return claimId;
    }

    public void setClaimId(long claimId) {
        this.claimId = claimId;
    }

    public int getUserId() {
        return userId;
    }

    public void setUserId(int userId) {
        this.userId = userId;
    }

    public int getCouponId() {
        return couponId;
    }

    public void setCouponId(int couponId) {
        this.couponId = couponId;
    }

    public long getTs() {
        return ts;
    }

    public void setTs(long ts) {
        this.ts = ts;
    }
}