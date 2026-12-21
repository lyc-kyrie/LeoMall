package com.leomall.wx.regression;

import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.LocalDateTime;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import com.leomall.core.alert.AlertService;
import com.leomall.core.seckill.ReconcileProperties;
import com.leomall.core.seckill.SeckillProperties;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.db.domain.LeomallReconciliationLog;
import com.leomall.db.domain.LeomallSeckillCoupon;
import com.leomall.db.domain.SeckillClaimRecord;
import com.leomall.db.service.LeomallReconciliationLogService;
import com.leomall.db.service.LeomallSeckillClaimService;
import com.leomall.db.service.LeomallSeckillCouponService;
import com.leomall.wx.mq.SeckillClaimProducer;
import com.leomall.wx.service.SeckillReconciliationService;

/**
 * 对账告警前单条复核回归（C3 soak 观察项）：全量快照（先读流水、后读 DB）与消费端落库存在毫秒级
 * 时序差，复验期出现 3 条瞬态 DB_ONLY 告警。修复后 DB_ONLY / REDIS_ONLY 回滚告警前都按 claimId
 * 复核一次流水现状与 DB 单条记录：已收敛的不告警、不回滚；确认仍异常的照常告警。
 * 纯 Mockito 单测，不依赖容器。
 */
class SeckillReconciliationRecheckTest {

    private static final int COUPON = 903;

    private LeomallSeckillCouponService seckillCouponService;
    private LeomallSeckillClaimService claimService;
    private LeomallReconciliationLogService logService;
    private SeckillRedisOperator redis;
    private SeckillClaimProducer producer;
    private AlertService alertService;
    private SeckillReconciliationService service;

    @BeforeEach
    void setUp() {
        seckillCouponService = mock(LeomallSeckillCouponService.class);
        claimService = mock(LeomallSeckillClaimService.class);
        logService = mock(LeomallReconciliationLogService.class);
        redis = mock(SeckillRedisOperator.class);
        producer = mock(SeckillClaimProducer.class);
        alertService = mock(AlertService.class);

        LeomallSeckillCoupon activity = new LeomallSeckillCoupon();
        activity.setCouponId(COUPON);
        activity.setEndTime(LocalDateTime.now().plusHours(1));
        when(seckillCouponService.list()).thenReturn(Collections.singletonList(activity));
        when(redis.getFlows(COUPON)).thenReturn(new HashMap<>());
        when(claimService.listByCoupon(COUPON)).thenReturn(Collections.emptyList());

        service = new SeckillReconciliationService(seckillCouponService, claimService, logService,
                redis, producer, alertService, new SeckillProperties(), new ReconcileProperties());
    }

    private SeckillClaimRecord record(long claimId, int userId) {
        SeckillClaimRecord r = new SeckillClaimRecord();
        r.setClaimId(claimId);
        r.setUserId(userId);
        r.setCouponId(COUPON);
        return r;
    }

    /** 一条已超时（ts 远早于 claim-timeout）的 DEDUCTED 流水快照 */
    private Map<Object, Object> staleDeductedFlow(long claimId, int userId) {
        Map<Object, Object> flows = new HashMap<>();
        long oldTs = System.currentTimeMillis() - 600_000L;
        flows.put(String.valueOf(claimId), userId + "|" + COUPON + "|" + oldTs + "|DEDUCTED|0");
        return flows;
    }

    // ---------- DB_ONLY 分支 ----------

    @Test
    void dbOnly_snapshotTransient_recheckFlowDeducted_resolvesWithoutAlert() {
        when(claimService.listByCoupon(COUPON)).thenReturn(List.of(record(111L, 5)));
        when(redis.getFlowStatus(COUPON, 111L)).thenReturn(SeckillRedisOperator.FLOW_DEDUCTED);

        service.reconcile();

        verify(redis).markConfirmed(COUPON, 111L);
        verify(logService).add(eq(COUPON), eq(111L), eq(5), anyString(), anyString(),
                eq(LeomallReconciliationLog.DIFF_MATCHED), eq(LeomallReconciliationLog.ACTION_NONE),
                anyInt(), anyString());
        verify(alertService, never()).alert(anyString(), anyString());
    }

    @Test
    void dbOnly_snapshotTransient_recheckFlowConfirmed_noAlert() {
        when(claimService.listByCoupon(COUPON)).thenReturn(List.of(record(112L, 6)));
        when(redis.getFlowStatus(COUPON, 112L)).thenReturn(SeckillRedisOperator.FLOW_CONFIRMED);

        service.reconcile();

        verify(alertService, never()).alert(anyString(), anyString());
        verify(redis, never()).markConfirmed(anyInt(), anyLong());
    }

    @Test
    void dbOnly_recheckFlowMissing_stillAlerts() {
        when(claimService.listByCoupon(COUPON)).thenReturn(List.of(record(113L, 7)));
        when(redis.getFlowStatus(COUPON, 113L)).thenReturn(null);

        service.reconcile();

        verify(logService).add(eq(COUPON), eq(113L), eq(7), eq(LeomallReconciliationLog.REDIS_MISSING),
                eq(LeomallReconciliationLog.DB_EXISTS), eq(LeomallReconciliationLog.DIFF_DB_ONLY),
                eq(LeomallReconciliationLog.ACTION_NONE), eq(0), anyString());
        verify(alertService).alert(eq(AlertService.LEVEL_WARN), anyString());
    }

    @Test
    void dbOnly_recheckFlowRolledBack_stillAlerts() {
        // 流水已回滚但 DB 有记录 = 幽灵券，属真实不一致，必须告警
        when(claimService.listByCoupon(COUPON)).thenReturn(List.of(record(114L, 8)));
        when(redis.getFlowStatus(COUPON, 114L)).thenReturn(SeckillRedisOperator.FLOW_ROLLED_BACK);

        service.reconcile();

        verify(logService).add(eq(COUPON), eq(114L), eq(8), eq(LeomallReconciliationLog.REDIS_MISSING),
                eq(LeomallReconciliationLog.DB_EXISTS), eq(LeomallReconciliationLog.DIFF_DB_ONLY),
                eq(LeomallReconciliationLog.ACTION_NONE), eq(0), anyString());
        verify(alertService).alert(eq(AlertService.LEVEL_WARN), anyString());
    }

    // ---------- REDIS_ONLY 回滚分支 ----------

    @Test
    void redisOnly_timeoutButRecordLanded_recheckConfirmsWithoutRollbackOrAlert() {
        when(redis.getFlows(COUPON)).thenReturn(staleDeductedFlow(221L, 9));
        when(claimService.listByCoupon(COUPON)).thenReturn(Collections.emptyList());
        when(redis.getFlowStatus(COUPON, 221L)).thenReturn(SeckillRedisOperator.FLOW_DEDUCTED);
        when(claimService.findByClaimId(221L)).thenReturn(record(221L, 9));

        service.reconcile();

        verify(redis).markConfirmed(COUPON, 221L);
        verify(redis, never()).rollback(anyInt(), anyInt(), anyLong());
        verify(alertService, never()).alert(anyString(), anyString());
        verify(logService).add(eq(COUPON), eq(221L), eq(9), anyString(), anyString(),
                eq(LeomallReconciliationLog.DIFF_MATCHED), eq(LeomallReconciliationLog.ACTION_NONE),
                anyInt(), anyString());
    }

    @Test
    void redisOnly_timeoutRecheckStillMissing_rollsBackAndAlerts() {
        when(redis.getFlows(COUPON)).thenReturn(staleDeductedFlow(222L, 10));
        when(claimService.listByCoupon(COUPON)).thenReturn(Collections.emptyList());
        when(redis.getFlowStatus(COUPON, 222L)).thenReturn(SeckillRedisOperator.FLOW_DEDUCTED);
        when(claimService.findByClaimId(222L)).thenReturn(null);
        when(redis.rollback(COUPON, 10, 222L)).thenReturn(1L);

        service.reconcile();

        verify(redis).rollback(COUPON, 10, 222L);
        verify(logService).add(eq(COUPON), eq(222L), eq(10), eq(SeckillRedisOperator.FLOW_DEDUCTED),
                eq(LeomallReconciliationLog.DB_MISSING), eq(LeomallReconciliationLog.DIFF_REDIS_ONLY),
                eq(LeomallReconciliationLog.ACTION_ROLLBACK), eq(0), anyString());
        verify(alertService).alert(eq(AlertService.LEVEL_ERROR), anyString());
    }

    @Test
    void redisOnly_staleSnapshotFlowAlreadyConfirmed_noRollbackNoAlert() {
        when(redis.getFlows(COUPON)).thenReturn(staleDeductedFlow(223L, 11));
        when(claimService.listByCoupon(COUPON)).thenReturn(Collections.emptyList());
        when(redis.getFlowStatus(COUPON, 223L)).thenReturn(SeckillRedisOperator.FLOW_CONFIRMED);

        service.reconcile();

        verify(redis, never()).rollback(anyInt(), anyInt(), anyLong());
        verify(alertService, never()).alert(anyString(), anyString());
    }
}