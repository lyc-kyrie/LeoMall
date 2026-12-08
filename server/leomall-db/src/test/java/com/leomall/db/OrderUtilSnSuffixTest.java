package com.leomall.db;

import com.leomall.db.util.OrderUtil;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * H3（2026-12-08 生产评审）：短信模板订单号片段的越界防御。
 * 原实现 substring(8, 14) 对长度不足 14 的订单号直接抛异常，
 * 且曾在支付回调 @Transactional 内同步调用，可能回滚整笔支付事务。
 */
public class OrderUtilSnSuffixTest {

    @Test
    public void standardOrderSnTakesSixChars() {
        // 标准单号：yyyyMMddHHmmss + 用户尾号等，长度 >= 14
        assertEquals("123456", OrderUtil.snSuffix("20261208123456789"));
    }

    @Test
    public void exactlyFourteenChars() {
        assertEquals("123456", OrderUtil.snSuffix("20261208123456"));
    }

    @Test
    public void shortOrderSnFallsBackToWhole() {
        assertEquals("ABC123", OrderUtil.snSuffix("ABC123"));
    }

    @Test
    public void nullOrderSnReturnsEmpty() {
        assertEquals("", OrderUtil.snSuffix(null));
    }

    @Test
    public void emptyOrderSnReturnsEmpty() {
        assertEquals("", OrderUtil.snSuffix(""));
    }
}