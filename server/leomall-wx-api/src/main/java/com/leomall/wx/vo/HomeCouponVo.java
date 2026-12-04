package com.leomall.wx.vo;

import java.math.BigDecimal;

/**
 * 首页优惠券区展示对象。
 *
 * 与 CouponVo（我的优惠券，带 couponUser 主键与有效期）不同：
 * 首页展示的是「可领取的券」，额外用 claimed 标记当前用户是否已经领过，
 * 前端据此把已领取的券置灰，避免全部领完后整个区块变成空白。
 */
public class HomeCouponVo {
    private Integer id;
    private String name;
    private String desc;
    private String tag;
    private Short days;
    private BigDecimal discount;
    private BigDecimal min;
    private boolean claimed;

    public Integer getId() {
        return id;
    }

    public void setId(Integer id) {
        this.id = id;
    }

    public String getName() {
        return name;
    }

    public void setName(String name) {
        this.name = name;
    }

    public String getDesc() {
        return desc;
    }

    public void setDesc(String desc) {
        this.desc = desc;
    }

    public String getTag() {
        return tag;
    }

    public void setTag(String tag) {
        this.tag = tag;
    }

    public Short getDays() {
        return days;
    }

    public void setDays(Short days) {
        this.days = days;
    }

    public BigDecimal getDiscount() {
        return discount;
    }

    public void setDiscount(BigDecimal discount) {
        this.discount = discount;
    }

    public BigDecimal getMin() {
        return min;
    }

    public void setMin(BigDecimal min) {
        this.min = min;
    }

    public boolean isClaimed() {
        return claimed;
    }

    public void setClaimed(boolean claimed) {
        this.claimed = claimed;
    }
}
