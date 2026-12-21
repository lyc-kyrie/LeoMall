package com.leomall.wx.service;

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
import com.leomall.wx.mq.SeckillClaimMessage;
import com.leomall.wx.mq.SeckillClaimProducer;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;

import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 数据一致性对账服务：逐活动比对 Redis 扣减流水与 DB 领券记录。
 * - flow=DEDUCTED 且 DB 有记录 -> 流水推进 CONFIRMED，记 MATCHED；
 * - DEDUCTED 且 DB 无记录且未超时/未耗尽重试 -> 指数退避重投 Kafka，记 REDRIVE；
 * - 超时或重试耗尽仍无记录 -> 幂等回滚 Lua，记 REDIS_ONLY/ROLLBACK + 告警；
 * - DB 有记录但无 flow -> 记 DB_ONLY 异常 + 告警(人工介入，不自动删记录)。
 */
@Service
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillReconciliationService {
    private static final Log logger = LogFactory.getLog(SeckillReconciliationService.class);

    private final LeomallSeckillCouponService seckillCouponService;
    private final LeomallSeckillClaimService seckillClaimService;
    private final LeomallReconciliationLogService reconciliationLogService;
    private final SeckillRedisOperator seckillRedisOperator;
    private final SeckillClaimProducer seckillClaimProducer;
    private final AlertService alertService;
    private final SeckillProperties seckillProperties;
    private final ReconcileProperties reconcileProperties;

    public SeckillReconciliationService(LeomallSeckillCouponService seckillCouponService,
                                        LeomallSeckillClaimService seckillClaimService,
                                        LeomallReconciliationLogService reconciliationLogService,
                                        SeckillRedisOperator seckillRedisOperator,
                                        SeckillClaimProducer seckillClaimProducer,
                                        AlertService alertService,
                                        SeckillProperties seckillProperties,
                                        ReconcileProperties reconcileProperties) {
        this.seckillCouponService = seckillCouponService;
        this.seckillClaimService = seckillClaimService;
        this.reconciliationLogService = reconciliationLogService;
        this.seckillRedisOperator = seckillRedisOperator;
        this.seckillClaimProducer = seckillClaimProducer;
        this.alertService = alertService;
        this.seckillProperties = seckillProperties;
        this.reconcileProperties = reconcileProperties;
    }

    public void reconcile() {
        if (!reconcileProperties.isEnabled()) {
            return;
        }
        List<LeomallSeckillCoupon> activities = seckillCouponService.list();
        if (activities == null || activities.isEmpty()) {
            return;
        }
        // 已过归档窗口的活动：流水由归档任务转存日志后清理，
        // 不再参与对账（否则清键后全部记录会被误报 DB_ONLY）
        java.time.LocalDateTime archiveThreshold = java.time.LocalDateTime.now()
                .minusHours(seckillProperties.getArchiveAfterHours());
        for (LeomallSeckillCoupon activity : activities) {
            if (activity.getEndTime() != null && activity.getEndTime().isBefore(archiveThreshold)) {
                continue;
            }
            try {
                reconcileCoupon(activity.getCouponId());
            } catch (Exception e) {
                // 单活动异常不影响其余活动对账
                logger.error("对账处理异常 couponId=" + activity.getCouponId(), e);
            }
        }
    }

    private void reconcileCoupon(Integer couponId) {
        // Redis 扣减流水：claimId -> userId|couponId|ts|status|retry
        Map<Object, Object> flows = seckillRedisOperator.getFlows(couponId);
        // DB 领券记录(一次查出，兼作 DEDUCTED 命中判断与 DB_ONLY 检测)
        List<SeckillClaimRecord> records = seckillClaimService.listByCoupon(couponId);
        Map<Long, SeckillClaimRecord> recordMap = new HashMap<>(records.size());
        for (SeckillClaimRecord r : records) {
            recordMap.put(r.getClaimId(), r);
        }

        Set<Long> flowClaimIds = new HashSet<>();
        long now = System.currentTimeMillis();
        long timeoutSeconds = seckillProperties.getClaimTimeoutSeconds();
        int maxRetry = reconcileProperties.getMaxRetry();
        long backoffBase = reconcileProperties.getBackoffBaseSeconds();

        for (Map.Entry<Object, Object> entry : flows.entrySet()) {
            Long claimId;
            try {
                claimId = Long.valueOf(entry.getKey().toString());
            } catch (NumberFormatException e) {
                logger.warn("非法流水field, 跳过 couponId=" + couponId + ", field=" + entry.getKey());
                continue;
            }
            flowClaimIds.add(claimId);

            String[] parts = entry.getValue().toString().split("\\|", -1);
            if (parts.length < 5) {
                logger.warn("流水格式异常, 跳过 couponId=" + couponId + ", claimId=" + claimId);
                continue;
            }
            int userId = (int) parseLong(parts[0], 0L);
            long ts = parseLong(parts[2], now);
            String status = parts[3];
            int retry = (int) parseLong(parts[4], 0);

            // 终态(CONFIRMED/ROLLED_BACK)与未知状态跳过
            if (!SeckillRedisOperator.FLOW_DEDUCTED.equals(status)) {
                continue;
            }

            if (recordMap.containsKey(claimId)) {
                // 一致：推进流水为 CONFIRMED，记 MATCHED(仅首次，后续因终态被跳过)
                seckillRedisOperator.markConfirmed(couponId, claimId);
                reconciliationLogService.add(couponId, claimId, userId,
                        SeckillRedisOperator.FLOW_DEDUCTED, LeomallReconciliationLog.DB_EXISTS,
                        LeomallReconciliationLog.DIFF_MATCHED, LeomallReconciliationLog.ACTION_NONE,
                        retry, "对账确认:DB已落记录，流水推进CONFIRMED");
                continue;
            }

            // DB 无记录 -> REDIS_ONLY，判断超时/重试耗尽
            long ageSeconds = (now - ts) / 1000;
            if (ageSeconds > timeoutSeconds || retry >= maxRetry) {
                // 回滚/告警前的单条复核（C3 soak 观察项）：全量快照与消费端落库/确认存在毫秒级时序差，
                // 快照里「DEDUCTED 且 DB 无记录」的 claim 此刻可能已落库并确认。先按 claimId 复核
                // 流水现状与 DB 单条记录，已收敛则不再回滚、不再告警；确认仍超时才执行回滚。
                if (convergedOnRecheck(couponId, claimId, userId, retry)) {
                    continue;
                }
                long rolled = seckillRedisOperator.rollback(couponId, userId, claimId);
                reconciliationLogService.add(couponId, claimId, userId,
                        SeckillRedisOperator.FLOW_DEDUCTED, LeomallReconciliationLog.DB_MISSING,
                        LeomallReconciliationLog.DIFF_REDIS_ONLY, LeomallReconciliationLog.ACTION_ROLLBACK,
                        retry, "REDIS_ONLY回滚:age=" + ageSeconds + "s,retry=" + retry + ",rollback=" + rolled);
                alertService.alert(AlertService.LEVEL_ERROR,
                        "对账回滚REDIS_ONLY claimId=" + claimId + ",couponId=" + couponId
                                + ",userId=" + userId + ",age=" + ageSeconds + "s,retry=" + retry);
                continue;
            }

            // 未超时且重试未耗尽：指数退避(base*(2^n-1) 累计)，未到下次重投时间则跳过。
            // N6：最小账龄守卫——retry=0 时退避公式值为 0，burst 期间会把尚在消费途中的
            // 流水立即重投（压测观察到冗余 REDRIVE）；任何重投至少等待 minRedriveAgeSeconds
            long backoffSeconds = Math.max(reconcileProperties.getMinRedriveAgeSeconds(),
                    backoffBase * ((1L << Math.min(retry, 30)) - 1));
            if (ageSeconds < backoffSeconds) {
                continue;
            }
            int newRetry = seckillRedisOperator.incrementRetry(couponId, claimId);
            seckillClaimProducer.send(new SeckillClaimMessage(claimId, userId, couponId, ts));
            reconciliationLogService.add(couponId, claimId, userId,
                    SeckillRedisOperator.FLOW_DEDUCTED, LeomallReconciliationLog.DB_MISSING,
                    LeomallReconciliationLog.DIFF_REDIS_ONLY, LeomallReconciliationLog.ACTION_REDRIVE,
                    newRetry, "REDIS_ONLY重投:age=" + ageSeconds + "s,retry=" + newRetry);
        }

        // DB_ONLY：数据库有领取记录但 Redis 无扣减流水(异常，需人工介入)
        for (SeckillClaimRecord r : records) {
            if (flowClaimIds.contains(r.getClaimId())) {
                continue;
            }
            // 告警前的单条复核（C3 soak 观察项）：流水快照（先读）与 DB 全量读（后读）之间存在时间窗，
            // 期间新扣减的 claim 会被瞬态误判为 DB_ONLY。按 claimId 复核流水现状：
            //   DEDUCTED -> 推进 CONFIRMED（收敛）；CONFIRMED -> 已收敛；仅缺失或已回滚才告警。
            String flowStatus = seckillRedisOperator.getFlowStatus(couponId, r.getClaimId());
            if (SeckillRedisOperator.FLOW_DEDUCTED.equals(flowStatus)) {
                seckillRedisOperator.markConfirmed(couponId, r.getClaimId());
                reconciliationLogService.add(couponId, r.getClaimId(), r.getUserId(),
                        SeckillRedisOperator.FLOW_DEDUCTED, LeomallReconciliationLog.DB_EXISTS,
                        LeomallReconciliationLog.DIFF_MATCHED, LeomallReconciliationLog.ACTION_NONE,
                        0, "单条复核确认:快照未见流水，复核流水在(DEDUCTED→CONFIRMED)");
                continue;
            }
            if (SeckillRedisOperator.FLOW_CONFIRMED.equals(flowStatus)) {
                reconciliationLogService.add(couponId, r.getClaimId(), r.getUserId(),
                        SeckillRedisOperator.FLOW_CONFIRMED, LeomallReconciliationLog.DB_EXISTS,
                        LeomallReconciliationLog.DIFF_MATCHED, LeomallReconciliationLog.ACTION_NONE,
                        0, "单条复核确认:快照未见流水，复核流水已CONFIRMED");
                continue;
            }
            reconciliationLogService.add(couponId, r.getClaimId(), r.getUserId(),
                    LeomallReconciliationLog.REDIS_MISSING, LeomallReconciliationLog.DB_EXISTS,
                    LeomallReconciliationLog.DIFF_DB_ONLY, LeomallReconciliationLog.ACTION_NONE,
                    0, flowStatus == null
                            ? "DB_ONLY异常:数据库有领取记录但Redis无扣减流水(已单条复核)"
                            : "DB_ONLY异常:数据库有领取记录但流水已回滚(已单条复核)");
            alertService.alert(AlertService.LEVEL_WARN,
                    "对账发现DB_ONLY claimId=" + r.getClaimId() + ",couponId=" + couponId
                            + ",userId=" + r.getUserId());
        }
    }

    /**
     * REDIS_ONLY 回滚/告警前的单条复核：只对「快照为 DEDUCTED 且 DB 无记录」的 claim 调用。
     *
     * @return true = 复核后已收敛（流水已 CONFIRMED，或流水仍 DEDUCTED 但 DB 单条记录已落库并已推进确认），
     *         本次不回滚、不告警；false = 复核后仍为异常（流水缺失/已回滚/仍是 DEDUCTED 且 DB 无记录），
     *         按既有流程回滚并告警。
     */
    private boolean convergedOnRecheck(Integer couponId, Long claimId, Integer userId, int retry) {
        String status = seckillRedisOperator.getFlowStatus(couponId, claimId);
        if (SeckillRedisOperator.FLOW_CONFIRMED.equals(status)) {
            return true;
        }
        if (!SeckillRedisOperator.FLOW_DEDUCTED.equals(status)) {
            // 已回滚（回滚幂等，重跑仍应告警）或流水缺失（归档/异常，DB 若有记录属资损）：
            // 均保持原流程，不回滚前静默丢弃。
            return false;
        }
        SeckillClaimRecord rec = seckillClaimService.findByClaimId(claimId);
        if (rec == null) {
            return false;
        }
        seckillRedisOperator.markConfirmed(couponId, claimId);
        reconciliationLogService.add(couponId, claimId, userId,
                SeckillRedisOperator.FLOW_DEDUCTED, LeomallReconciliationLog.DB_EXISTS,
                LeomallReconciliationLog.DIFF_MATCHED, LeomallReconciliationLog.ACTION_NONE,
                retry, "单条复核确认:快照未见DB记录，复核已落库(DEDUCTED→CONFIRMED)");
        return true;
    }

    private static long parseLong(String s, long def) {
        try {
            return Long.parseLong(s.trim());
        } catch (Exception e) {
            return def;
        }
    }
}