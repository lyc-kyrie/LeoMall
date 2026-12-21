package com.leomall.wx.regression;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Duration;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.state.StateStore;
import com.leomall.db.domain.LeomallCoupon;
import com.leomall.db.service.LeomallCouponService;
import com.leomall.db.service.LeomallCouponUserService;
import com.leomall.db.service.LeomallSeckillClaimService;
import com.leomall.db.service.LeomallSeckillCouponService;
import com.leomall.wx.mq.SeckillClaimMessage;
import com.leomall.wx.service.SeckillClaimService;

/**
 * N8 资损回归（C3 soak 发现）：消费积压超过 claim-timeout 触发对账回滚后，
 * 迟到消息不得复活已回滚的 claim（幽灵券：Redis 库存已回补但 DB 发券）。
 * 纯 Mockito 单测，不依赖容器；秒杀全链路仍由 jmeter S1~S7 覆盖。
 */
class SeckillClaimRollbackRaceTest {

    private LeomallSeckillClaimService claimService;
    private LeomallSeckillCouponService seckillCouponService;
    private LeomallCouponService couponService;
    private LeomallCouponUserService couponUserService;
    private SeckillRedisOperator redisOperator;
    private StateStore stateStore;
    private SeckillClaimService service;

    @BeforeEach
    void setUp() {
        claimService = mock(LeomallSeckillClaimService.class);
        seckillCouponService = mock(LeomallSeckillCouponService.class);
        couponService = mock(LeomallCouponService.class);
        couponUserService = mock(LeomallCouponUserService.class);
        redisOperator = mock(SeckillRedisOperator.class);
        stateStore = mock(StateStore.class);
        service = new SeckillClaimService(claimService, seckillCouponService,
                couponService, couponUserService, redisOperator, stateStore);
    }

    private SeckillClaimMessage message() {
        SeckillClaimMessage m = new SeckillClaimMessage();
        m.setClaimId(999900000000000001L);
        m.setUserId(3);
        m.setCouponId(903);
        m.setTs(System.currentTimeMillis());
        return m;
    }

    private LeomallCoupon coupon() {
        LeomallCoupon c = new LeomallCoupon();
        c.setLimit((short) 1);
        c.setTimeType((short) 0);
        c.setDays((short) 30);
        return c;
    }

    @Test
    void rolledBackFlow_discardsLateMessage() {
        when(claimService.findByClaimId(anyLong())).thenReturn(null);
        when(redisOperator.getFlowStatus(903, 999900000000000001L))
                .thenReturn(SeckillRedisOperator.FLOW_ROLLED_BACK);

        service.createClaim(message());

        verify(seckillCouponService, never()).reduceStock(anyInt());
        verify(claimService, never()).addClaim(anyInt(), anyInt(), anyLong(), any(), any());
        verify(stateStore, never()).tryLock(anyString(), any(Duration.class));
    }

    @Test
    void deductedFlow_proceedsToInsert() {
        when(claimService.findByClaimId(anyLong())).thenReturn(null);
        when(redisOperator.getFlowStatus(903, 999900000000000001L))
                .thenReturn(SeckillRedisOperator.FLOW_DEDUCTED);
        when(stateStore.tryLock(anyString(), any(Duration.class))).thenReturn("lock-token");
        when(couponService.findById(903)).thenReturn(coupon());
        when(couponUserService.countUserAndCoupon(3, 903)).thenReturn(0);
        when(seckillCouponService.reduceStock(903)).thenReturn(1);

        service.createClaim(message());

        verify(claimService).addClaim(anyInt(), anyInt(), anyLong(), any(), any());
        verify(redisOperator).markConfirmed(903, 999900000000000001L);
        verify(stateStore).unlock(anyString(), anyString());
    }

    @Test
    void missingFlow_archivedActivity_proceeds() {
        when(claimService.findByClaimId(anyLong())).thenReturn(null);
        when(redisOperator.getFlowStatus(903, 999900000000000001L)).thenReturn(null);
        when(stateStore.tryLock(anyString(), any(Duration.class))).thenReturn("lock-token");
        when(couponService.findById(903)).thenReturn(coupon());
        when(couponUserService.countUserAndCoupon(3, 903)).thenReturn(0);
        when(seckillCouponService.reduceStock(903)).thenReturn(1);

        service.createClaim(message());

        verify(claimService).addClaim(anyInt(), anyInt(), anyLong(), any(), any());
    }
}