package com.leomall.wx.regression;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;

/**
 * T4-5 资损回归：库存 10，20 并发下单各 1 件 → 成功 ≤10、库存不为负、失败单无残留。
 *
 * <p>覆盖货品库存条件扣减（number >= n 的 UPDATE）+ 失败整单事务回滚：
 * 成功订单数 == 库存扣减数 == order_goods 行数，库存终值 = 10 - 成功数 >= 0。
 */
class StockConcurrencyTest extends AbstractWxRegressionTest {

    @Test
    void stockTen_twentyConcurrent_noOversell_noResidue() throws Exception {
        int stock = 10;
        int threads = 20;
        BigDecimal price = new BigDecimal("100.00");
        int[] gp = goodsWithProduct("STOCK-" + System.nanoTime(), price, stock);

        // 每个并发用户独立的购物车与地址（用户 ID 段隔离，避免跨用例串扰）
        int userBase = 920000 + (int) (System.nanoTime() % 10000);
        List<Integer> userIds = new ArrayList<>();
        List<Integer> addressIds = new ArrayList<>();
        for (int i = 0; i < threads; i++) {
            int uid = userBase + i;
            userIds.add(uid);
            addressIds.add(addressFor(uid));
            cartFor(uid, gp[0], gp[1], price);
        }

        ExecutorService pool = Executors.newFixedThreadPool(threads);
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch done = new CountDownLatch(threads);
        AtomicInteger success = new AtomicInteger();
        AtomicInteger failed = new AtomicInteger();

        for (int i = 0; i < threads; i++) {
            final int idx = i;
            pool.submit(() -> {
                try {
                    start.await();
                    Object resp = orderService.submit(userIds.get(idx),
                            submitBody(addressIds.get(idx), 0, 0));
                    if (errnoOf(resp) == 0) {
                        success.incrementAndGet();
                    } else {
                        failed.incrementAndGet();
                    }
                } catch (RuntimeException e) {
                    // 库存不足：条件扣减影响行数 0 → 抛异常整单回滚
                    failed.incrementAndGet();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally {
                    done.countDown();
                }
            });
        }
        start.countDown();
        assertTrue(done.await(120, TimeUnit.SECONDS), "并发下单未在时限内完成");
        pool.shutdown();

        int ok = success.get();
        assertTrue(ok <= stock, "成功订单数不得超过库存: ok=" + ok);
        assertEquals(threads, ok + failed.get(), "每个请求必须有确定结果");

        Integer remaining = jdbc.queryForObject(
                "SELECT number FROM leomall_goods_product WHERE id=?", Integer.class, gp[1]);
        assertEquals(stock - ok, remaining, "库存终值必须等于 初始-成功数");
        assertTrue(remaining >= 0, "库存不得为负");

        Integer orders = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_order WHERE user_id>=? AND user_id<? AND deleted=0",
                Integer.class, userBase, userBase + threads);
        assertEquals(ok, orders, "订单数必须等于成功数（失败单整单回滚）");

        Integer orderGoods = jdbc.queryForObject(
                "SELECT COUNT(*) FROM leomall_order_goods og JOIN leomall_order o ON og.order_id=o.id "
                        + "WHERE o.user_id>=? AND o.user_id<? AND og.deleted=0 AND o.deleted=0",
                Integer.class, userBase, userBase + threads);
        assertEquals(ok, orderGoods, "order_goods 不得有失败单残留");
    }
}