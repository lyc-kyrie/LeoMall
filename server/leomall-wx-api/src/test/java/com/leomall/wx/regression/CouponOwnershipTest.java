package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.math.BigDecimal;

import org.junit.jupiter.api.Test;

/**
 * T4-3 资损回归：用他人 userCouponId 下单 → 拒绝（券归属校验）。
 *
 * <p>覆盖 P0-2 归属校验：CouponVerifyService 校验 couponUser.userId 必须等于
 * 当前下单用户，B 用户持 A 的券记录下单必须 402，且 A 的券不受影响。
 */
class CouponOwnershipTest extends AbstractWxRegressionTest {

    @Test
    void otherUsersCoupon_rejected_andOwnerUnaffected() {
        int userA = 910003;
        int userB = 910004;
        BigDecimal price = new BigDecimal("100.00");
        int[] gp = goodsWithProduct("OWN-" + System.nanoTime(), price, 10);
        int addressB = addressFor(userB);
        cartFor(userB, gp[0], gp[1], price);

        int couponId = coupon(100, 1, new BigDecimal("10.00"), new BigDecimal("0.00"));
        int userCouponIdA = couponUser(userA, couponId);

        Object resp = orderService.submit(userB, submitBody(addressB, couponId, userCouponIdA));
        assertEquals(402, errnoOf(resp), "使用他人券必须被拒绝(402)");

        Integer ordersB = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_order WHERE user_id=? AND deleted=0", Integer.class, userB);
        assertEquals(0, ordersB, "B 不得产生订单");
        Integer statusA = jdbc.queryForObject(
                "SELECT status FROM leomall_coupon_user WHERE id=?", Integer.class, userCouponIdA);
        assertEquals(0, statusA, "A 的券必须仍为可用(0)");
    }
}