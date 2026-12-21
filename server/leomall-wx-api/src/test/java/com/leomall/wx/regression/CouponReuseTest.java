package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.math.BigDecimal;

import org.junit.jupiter.api.Test;

/**
 * T4-2 资损回归：同一 userCouponId 二次下单 → 拒绝（券不可复用）。
 *
 * <p>覆盖 P0-2 的原子核销链路：首单 markUsed 条件更新成功后券状态=1，
 * 二次下单时 CouponVerifyService 因状态非「可用」拒绝（402），
 * 不得产生第二笔订单。
 */
class CouponReuseTest extends AbstractWxRegressionTest {

    @Test
    void usedCoupon_secondSubmit_rejected() {
        int userId = 910002;
        BigDecimal price = new BigDecimal("100.00");
        int[] gp = goodsWithProduct("REUSE-" + System.nanoTime(), price, 10);
        int addressId = addressFor(userId);
        cartFor(userId, gp[0], gp[1], price);

        int couponId = coupon(100, 1, new BigDecimal("10.00"), new BigDecimal("0.00"));
        assertEquals(0, errnoOf(couponController.receive(userId, "{\"couponId\":" + couponId + "}")));
        Integer userCouponId = jdbc.queryForObject(
                "SELECT id FROM leomall_coupon_user WHERE user_id=? AND coupon_id=? AND deleted=0",
                Integer.class, userId, couponId);

        // 首单：券核销成功
        Object first = orderService.submit(userId, submitBody(addressId, couponId, userCouponId));
        assertEquals(0, errnoOf(first), "首单应成功");
        Integer status = jdbc.queryForObject(
                "SELECT status FROM leomall_coupon_user WHERE id=?", Integer.class, userCouponId);
        assertEquals(1, status, "首单后券必须为已使用(1)");

        // 补一条购物车（首单已清空勾选商品），用同一张券二次下单。
        // 换 message 以避开 10 秒防重提交 SETNX（相同 body 会先被 721 拦截），直达券校验层。
        cartFor(userId, gp[0], gp[1], price);
        Object second = orderService.submit(userId, submitBody(addressId, couponId, userCouponId, "reuse-attempt"));
        assertEquals(402, errnoOf(second), "已使用券二次下单必须被拒绝(402)");

        Integer orders = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_order WHERE user_id=? AND deleted=0", Integer.class, userId);
        assertEquals(1, orders, "不得产生第二笔订单");
    }
}