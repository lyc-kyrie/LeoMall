package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;

/**
 * T4-1 资损回归：并发领券（限领 1）→ 恰好 1 次成功。
 *
 * <p>覆盖 CouponClaimLock（用户+券 SETNX 串行锁）+ 锁内事务复查限领的竞态消除：
 * 同一用户 20 并发领取限领 1 张的券，无论锁竞争结果如何，
 * 成功数与 coupon_user 落库数都必须恰好为 1。
 */
class CouponClaimConcurrencyTest extends AbstractWxRegressionTest {

    @Test
    void concurrentClaim_limitOne_exactlyOneSucceeds() throws Exception {
        int userId = 910001;
        int couponId = coupon(100, 1, new BigDecimal("5.00"), new BigDecimal("0.00"));

        int threads = 20;
        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch done = new CountDownLatch(threads);
        AtomicInteger success = new AtomicInteger();
        List<Integer> errnos = Collections.synchronizedList(new ArrayList<>());

        for (int i = 0; i < threads; i++) {
            pool.submit(() -> {
                try {
                    start.await();
                    Object resp = couponController.receive(userId, "{\"couponId\":" + couponId + "}");
                    int errno = errnoOf(resp);
                    errnos.add(errno);
                    if (errno == 0) {
                        success.incrementAndGet();
                    }
                } catch (Exception e) {
                    errnos.add(-999);
                } finally {
                    done.countDown();
                }
            });
        }
        start.countDown();
        assertTrue(done.await(60, TimeUnit.SECONDS), "并发领券未在时限内完成");
        pool.shutdown();

        assertEquals(1, success.get(), "限领1张时20并发必须恰好1次成功, errnos=" + errnos);
        Integer records = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_coupon_user WHERE coupon_id=? AND deleted=0",
                Integer.class, couponId);
        assertEquals(1, records, "coupon_user 落库数必须恰好为 1");
    }
}