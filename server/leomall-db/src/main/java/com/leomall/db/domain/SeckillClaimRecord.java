package com.leomall.db.domain;

import java.time.LocalDateTime;

/**
 * 秒杀领取记录视图（leomall_coupon_user 中 claim_id 非空的行）。
 * 不改动 MBG 生成的 LeomallCouponUser，秒杀链路用本视图读写 claim_id 相关字段。
 */
public class SeckillClaimRecord {
    private Integer id;
    private Integer userId;
    private Integer couponId;
    private Long claimId;
    private Short status;
    private LocalDateTime startTime;
    private LocalDateTime endTime;
    private LocalDateTime addTime;

    public Integer getId() {
        return id;
    }

    public void setId(Integer id) {
        this.id = id;
    }

    public Integer getUserId() {
        return userId;
    }

    public void setUserId(Integer userId) {
        this.userId = userId;
    }

    public Integer getCouponId() {
        return couponId;
    }

    public void setCouponId(Integer couponId) {
        this.couponId = couponId;
    }

    public Long getClaimId() {
        return claimId;
    }

    public void setClaimId(Long claimId) {
        this.claimId = claimId;
    }

    public Short getStatus() {
        return status;
    }

    public void setStatus(Short status) {
        this.status = status;
    }

    public LocalDateTime getStartTime() {
        return startTime;
    }

    public void setStartTime(LocalDateTime startTime) {
        this.startTime = startTime;
    }

    public LocalDateTime getEndTime() {
        return endTime;
    }

    public void setEndTime(LocalDateTime endTime) {
        this.endTime = endTime;
    }

    public LocalDateTime getAddTime() {
        return addTime;
    }

    public void setAddTime(LocalDateTime addTime) {
        this.addTime = addTime;
    }
}