package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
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
 * T4-7 资损回归：实付 0 与 0.00 行为一致（P2-1 compareTo 语义）。
 *
 * <p>两条 0 元路径都必须等价放行：
 * <ol>
 *   <li>submit 免单分支：满额券抵扣后 actualPrice.compareTo(ZERO)==0 → 直接完成支付；</li>
 *   <li>payNotify 金额校验：total_fee=0（fenToYuan="0.00"）与订单 actual_price=0
 *       经 compareTo 判等通过——equals 会因 scale 差异误判，此处回归守住该语义。</li>
 * </ol>
 */
class ZeroAmountEquivalenceTest extends AbstractWxRegressionTest {

    @Test
    void zeroAmount_submitAndNotify_behaveEquivalently() {
        BigDecimal price = new BigDecimal("100.00");
        BigDecimal fullDiscount = new BigDecimal("100.00");

        // 路径1：满额券 → 0 元免单分支
        int user1 = 940001;
        int[] gp1 = goodsWithProduct("ZERO1-" + System.nanoTime(), price, 10);
        int addr1 = addressFor(user1);
        cartFor(user1, gp1[0], gp1[1], price);
        int coupon1 = coupon(100, 1, fullDiscount, new BigDecimal("0.00"));
        assertEquals(0, errnoOf(couponController.receive(user1, "{\"couponId\":" + coupon1 + "}")));
        Integer uc1 = jdbc.queryForObject(
                "SELECT id FROM leomall_coupon_user WHERE user_id=? AND coupon_id=? AND deleted=0",
                Integer.class, user1, coupon1);

        Object r1 = orderService.submit(user1, submitBody(addr1, coupon1, uc1));
        assertEquals(0, errnoOf(r1), "0 元单应走免单分支直接成功");
        int order1 = orderIdOf(r1);
        Map<String, Object> row1 = jdbc.queryForMap(
                "SELECT order_status, pay_id, actual_price FROM leomall_order WHERE id=?", order1);
        assertEquals(201, ((Number) row1.get("order_status")).intValue(), "0 元单应直接已支付");
        // 0 元免单分支优先于 pay-mock，走 completePayment(order,false)：不经支付渠道，
        // 按历史行为不写 payId/payTime（见 WxOrderService.completePayment javadoc）。
        assertNull(row1.get("pay_id"), "0 元免单不走支付渠道，payId 应保持 NULL");
        assertEquals(0, new BigDecimal(row1.get("actual_price").toString()).compareTo(BigDecimal.ZERO));

        // 路径2：回调 total_fee=0 与订单实付 0 的 compareTo 判等
        int user2 = 940002;
        int[] gp2 = goodsWithProduct("ZERO2-" + System.nanoTime(), price, 10);
        int addr2 = addressFor(user2);
        cartFor(user2, gp2[0], gp2[1], price);
        int coupon2 = coupon(100, 1, fullDiscount, new BigDecimal("0.00"));
        assertEquals(0, errnoOf(couponController.receive(user2, "{\"couponId\":" + coupon2 + "}")));
        Integer uc2 = jdbc.queryForObject(
                "SELECT id FROM leomall_coupon_user WHERE user_id=? AND coupon_id=? AND deleted=0",
                Integer.class, user2, coupon2);
        Object r2 = orderService.submit(user2, submitBody(addr2, coupon2, uc2));
        assertEquals(0, errnoOf(r2));
        int order2 = orderIdOf(r2);
        String sn2 = jdbc.queryForObject("SELECT order_sn FROM leomall_order WHERE id=?", String.class, order2);
        // 回置未支付并把实付置为 scale=0 的 0（DB decimal 会规范化，compareTo 语义不变）
        jdbc.update("UPDATE leomall_order SET order_status=101, pay_id=NULL, pay_time=NULL, actual_price=0 WHERE id=?", order2);

        Object notify = orderService.payNotify(notifyRequest(signedZeroNotifyXml(sn2)), new MockHttpServletResponse());
        assertTrue(notify.toString().contains("SUCCESS"), "total_fee=0 与实付 0 必须 compareTo 判等通过: " + notify);
        Integer status = jdbc.queryForObject("SELECT order_status FROM leomall_order WHERE id=?", Integer.class, order2);
        assertEquals(201, status, "0 元回调应完成支付");
    }

    private MockHttpServletRequest notifyRequest(String xml) {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setContent(xml.getBytes(StandardCharsets.UTF_8));
        request.setCharacterEncoding("UTF-8");
        return request;
    }

    private String signedZeroNotifyXml(String outTradeNo) {
        TreeMap<String, String> params = new TreeMap<>();
        params.put("appid", TEST_APP_ID);
        params.put("mch_id", TEST_MCH_ID);
        params.put("nonce_str", "regressionnonce002");
        params.put("out_trade_no", outTradeNo);
        params.put("transaction_id", "WX_REGRESSION_ZERO_001");
        params.put("total_fee", "0");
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