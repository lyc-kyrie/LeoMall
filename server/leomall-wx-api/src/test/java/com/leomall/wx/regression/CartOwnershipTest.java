package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.math.BigDecimal;

import org.junit.jupiter.api.Test;

/**
 * T4-4 资损回归：用他人 cartId 下单 → 拒绝（购物车归属校验）。
 *
 * <p>覆盖 WxOrderService.submit 的 cartService.findById(userId, cartId) 归属查询：
 * B 指定 A 的购物车 ID 必须 402，A 的购物车不被删除、B 无订单。
 */
class CartOwnershipTest extends AbstractWxRegressionTest {

    @Test
    void otherUsersCart_rejected_andCartIntact() {
        int userA = 910005;
        int userB = 910006;
        BigDecimal price = new BigDecimal("100.00");
        int[] gp = goodsWithProduct("CART-" + System.nanoTime(), price, 10);
        int cartA = cartFor(userA, gp[0], gp[1], price);
        int addressB = addressFor(userB);

        String body = "{\"cartId\":" + cartA + ",\"addressId\":" + addressB
                + ",\"couponId\":0,\"userCouponId\":0,\"grouponRulesId\":0,\"grouponLinkId\":0,\"message\":\"\"}";
        Object resp = orderService.submit(userB, body);
        assertEquals(402, errnoOf(resp), "使用他人购物车必须被拒绝(402)");

        Integer cartAlive = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_cart WHERE id=? AND deleted=0", Integer.class, cartA);
        assertEquals(1, cartAlive, "A 的购物车不得被删除");
        Integer ordersB = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_order WHERE user_id=? AND deleted=0", Integer.class, userB);
        assertEquals(0, ordersB, "B 不得产生订单");
    }
}