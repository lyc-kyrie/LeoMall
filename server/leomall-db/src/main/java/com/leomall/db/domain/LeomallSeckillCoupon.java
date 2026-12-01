package com.leomall.db.domain;

import java.time.LocalDateTime;

/**
 * 优惠券秒杀活动（leomall_seckill_coupon）。
 * 秒杀改造新增表，字段少且无逻辑删除，采用手写紧凑域对象（非 MBG 生成）。
 */
public class LeomallSeckillCoupon {
    /** 关联 leomall_coupon.id */
    private Integer couponId;
    /** 活动库存（必须>0） */
    private Integer stock;
    /** 抢购开始时间 */
    private LocalDateTime beginTime;
    /** 抢购结束时间 */
    private LocalDateTime endTime;
    private LocalDateTime addTime;
    private LocalDateTime updateTime;

    public Integer getCouponId() {
        return couponId;
    }

    public void setCouponId(Integer couponId) {
        this.couponId = couponId;
    }

    public Integer getStock() {
        return stock;
    }

    public void setStock(Integer stock) {
        this.stock = stock;
    }

    public LocalDateTime getBeginTime() {
        return beginTime;
    }

    public void setBeginTime(LocalDateTime beginTime) {
        this.beginTime = beginTime;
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

    public LocalDateTime getUpdateTime() {
        return updateTime;
    }

    public void setUpdateTime(LocalDateTime updateTime) {
        this.updateTime = updateTime;
    }
}