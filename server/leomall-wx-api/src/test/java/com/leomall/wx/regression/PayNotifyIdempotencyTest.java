package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.TreeMap;

import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

import com.github.binarywang.wxpay.util.SignUtils;

/**
 * T4-6 资损回归：支付回调重复投递 → 幂等；金额不符 → 拒绝。
 *
 * <p>构造真实签名的 v2 回调报文（SignUtils 与线上验签同一实现），走完整
 * payNotify 链路：验签 → appid/mch_id 校验 → 已支付幂等 → 金额 compareTo → 乐观锁。
 * 订单先经演示支付创建，再 SQL 回置为未支付(101)模拟真实待回调状态。
 */
class PayNotifyIdempotencyTest extends AbstractWxRegressionTest {

    @Test
    void duplicateNotify_idempotent_andAmountMismatchRejected() {
        int userId = 930001;
        BigDecimal price = new BigDecimal("100.00");
        int[] gp = goodsWithProduct("NOTIFY-" + System.nanoTime(), price, 10);
        int addressId = addressFor(userId);
        cartFor(userId, gp[0], gp[1], price);

        Object resp = orderService.submit(userId, submitBody(addressId, 0, 0));
        assertEquals(0, errnoOf(resp));
        int orderId = orderIdOf(resp);
        String orderSn = jdbc.queryForObject(
                "SELECT order_sn FROM leomall_order WHERE id=?", String.class, orderId);

        // 回置未支付，模拟真实微信支付待回调
        jdbc.update("UPDATE leomall_order SET order_status=101, pay_id=NULL, pay_time=NULL WHERE id=?", orderId);

        String xml = signedNotifyXml(orderSn, "WX_REGRESSION_TXN_001", 10000);

        // 首次回调：支付成功
        Object r1 = orderService.payNotify(notifyRequest(xml), new MockHttpServletResponse());
        assertTrue(r1.toString().contains("SUCCESS"), "首次回调应返回成功: " + r1);
        Map<String, Object> row = jdbc.queryForMap(
                "SELECT order_status, pay_id, pay_time FROM leomall_order WHERE id=?", orderId);
        assertEquals(201, ((Number) row.get("order_status")).intValue());
        assertEquals("WX_REGRESSION_TXN_001", row.get("pay_id"));
        Object payTime1 = row.get("pay_time");

        // 重复回调：幂等返回成功，pay_id/pay_time 不变
        Object r2 = orderService.payNotify(notifyRequest(xml), new MockHttpServletResponse());
        assertTrue(r2.toString().contains("SUCCESS"), "重复回调应幂等返回成功: " + r2);
        assertTrue(r2.toString().contains("订单已经处理成功"), "应命中已处理分支: " + r2);
        Map<String, Object> row2 = jdbc.queryForMap(
                "SELECT pay_id, pay_time FROM leomall_order WHERE id=?", orderId);
        assertEquals("WX_REGRESSION_TXN_001", row2.get("pay_id"));
        assertEquals(payTime1, row2.get("pay_time"), "重复回调不得改写支付时间");

        // 金额不符：另一笔订单回置未支付后，用错误金额回调必须拒绝且状态不变。
        // 换 message 避开同用户 10 秒防重提交 SETNX（与首单 body 相同会先被 721 拦截）。
        cartFor(userId, gp[0], gp[1], price);
        Object resp2 = orderService.submit(userId, submitBody(addressId, 0, 0, "second-order"));
        assertEquals(0, errnoOf(resp2));
        int orderId2 = orderIdOf(resp2);
        String orderSn2 = jdbc.queryForObject(
                "SELECT order_sn FROM leomall_order WHERE id=?", String.class, orderId2);
        jdbc.update("UPDATE leomall_order SET order_status=101, pay_id=NULL, pay_time=NULL WHERE id=?", orderId2);

        Object r3 = orderService.payNotify(
                notifyRequest(signedNotifyXml(orderSn2, "WX_REGRESSION_TXN_002", 1)),
                new MockHttpServletResponse());
        assertTrue(r3.toString().contains("FAIL"), "金额不符必须返回失败: " + r3);
        Integer status2 = jdbc.queryForObject(
                "SELECT order_status FROM leomall_order WHERE id=?", Integer.class, orderId2);
        assertEquals(101, status2, "金额不符不得改变订单状态");
    }

    private MockHttpServletRequest notifyRequest(String xml) {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setContent(xml.getBytes(StandardCharsets.UTF_8));
        request.setCharacterEncoding("UTF-8");
        return request;
    }

    /** 用线上同一 SignUtils 构造 MD5 签名报文，保证验签链路真实生效 */
    private String signedNotifyXml(String outTradeNo, String transactionId, int totalFee) {
        TreeMap<String, String> params = new TreeMap<>();
        params.put("appid", TEST_APP_ID);
        params.put("mch_id", TEST_MCH_ID);
        params.put("nonce_str", "regressionnonce001");
        params.put("out_trade_no", outTradeNo);
        params.put("transaction_id", transactionId);
        params.put("total_fee", String.valueOf(totalFee));
        params.put("return_code", "SUCCESS");
        params.put("result_code", "SUCCESS");
        params.put("time_end", "20261221120000");
        String sign = SignUtils.createSign(params, "MD5", TEST_MCH_KEY, null);

        StringBuilder xml = new StringBuilder("<xml>");
        for (Map.Entry<String, String> e : params.entrySet()) {
            xml.append('<').append(e.getKey()).append("><![CDATA[").append(e.getValue())
                    .append("]]></").append(e.getKey()).append('>');
        }
        xml.append("<sign><![CDATA[").append(sign).append("]]></sign></xml>");
        return xml.toString();
    }
}