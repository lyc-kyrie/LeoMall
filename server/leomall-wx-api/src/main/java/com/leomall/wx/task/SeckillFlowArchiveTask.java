package com.leomall.wx.task;

import com.leomall.core.seckill.SeckillProperties;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.state.StateStore;
import com.leomall.db.domain.LeomallReconciliationLog;
import com.leomall.db.domain.LeomallSeckillCoupon;
import com.leomall.db.domain.SeckillClaimRecord;
import com.leomall.db.service.LeomallReconciliationLogService;
import com.leomall.db.service.LeomallSeckillClaimService;
import com.leomall.db.service.LeomallSeckillCouponService;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 秒杀流水归档清理任务：
 * 活动结束 archive-after-hours（默认24h，远大于对账超时300s，此时流水均已终态）后，
 * 将终态流水(CONFIRMED/ROLLED_BACK)转存对账日志(ARCHIVED)，再删除 Redis 活动三键，
 * 防止流水 Hash 无限增长；info 键 TTL(结束+7天) 仅作归档失败时的兜底过期。
 * 同时定期清理 90 天前的 MATCHED 一致性日志（异常/归档日志永久保留待审计）。
 * 多实例防重：StateStore 分布式锁包裹。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillFlowArchiveTask {
    private static final Log logger = LogFactory.getLog(SeckillFlowArchiveTask.class);

    private static final String LOCK_KEY = "leomall:lock:seckill:archive";
    /** MATCHED 一致性日志保留天数 */
    private static final int MATCHED_LOG_RETENTION_DAYS = 90;

    private final LeomallSeckillCouponService seckillCouponService;
    private final LeomallSeckillClaimService seckillClaimService;
    private final LeomallReconciliationLogService reconciliationLogService;
    private final SeckillRedisOperator seckillRedisOperator;
    private final SeckillProperties seckillProperties;
    private final StateStore stateStore;

    public SeckillFlowArchiveTask(LeomallSeckillCouponService seckillCouponService,
                                  LeomallSeckillClaimService seckillClaimService,
                                  LeomallReconciliationLogService reconciliationLogService,
                                  SeckillRedisOperator seckillRedisOperator,
                                  SeckillProperties seckillProperties,
                                  StateStore stateStore) {
        this.seckillCouponService = seckillCouponService;
        this.seckillClaimService = seckillClaimService;
        this.reconciliationLogService = reconciliationLogService;
        this.seckillRedisOperator = seckillRedisOperator;
        this.seckillProperties = seckillProperties;
        this.stateStore = stateStore;
    }

    @Scheduled(fixedDelayString = "${leomall.seckill.archive-check-delay:3600000}")
    public void run() {
        String token = stateStore.tryLock(LOCK_KEY, Duration.ofMinutes(10));
        if (token == null) {
            return;
        }
        try {
            archiveExpiredActivities();
            reconciliationLogService.cleanupMatched(MATCHED_LOG_RETENTION_DAYS);
        } catch (Exception e) {
            logger.error("流水归档任务执行异常", e);
        } finally {
            stateStore.unlock(LOCK_KEY, token);
        }
    }

    private void archiveExpiredActivities() {
        List<LeomallSeckillCoupon> activities = seckillCouponService.list();
        LocalDateTime archiveThreshold = LocalDateTime.now()
                .minusHours(seckillProperties.getArchiveAfterHours());
        for (LeomallSeckillCoupon activity : activities) {
            if (activity.getEndTime() == null || activity.getEndTime().isAfter(archiveThreshold)) {
                continue;
            }
            try {
                archiveCoupon(activity.getCouponId());
            } catch (Exception e) {
                // 单活动异常不影响其余活动归档
                logger.error("流水归档异常 couponId=" + activity.getCouponId(), e);
            }
        }
    }

    private void archiveCoupon(Integer couponId) {
        Map<Object, Object> flows = seckillRedisOperator.getFlows(couponId);
        if (flows.isEmpty()) {
            // 已归档或从未有扣减：确保键清理（幂等）
            seckillRedisOperator.evictActivity(couponId);
            return;
        }

        // 存在未终态流水说明对账尚未收敛，本轮跳过，交给对账任务处理后下轮再归档
        for (Map.Entry<Object, Object> entry : flows.entrySet()) {
            String[] parts = entry.getValue().toString().split("\\|", -1);
            if (parts.length >= 5 && SeckillRedisOperator.FLOW_DEDUCTED.equals(parts[3])) {
                logger.warn("存在未终态流水，暂缓归档 couponId=" + couponId
                        + ", claimId=" + entry.getKey());
                return;
            }
        }

        // DB 记录存在性（归档日志的 db_state 字段）
        List<SeckillClaimRecord> records = seckillClaimService.listByCoupon(couponId);
        Set<Long> dbClaimIds = new HashSet<>();
        for (SeckillClaimRecord r : records) {
            dbClaimIds.add(r.getClaimId());
        }

        int archived = 0;
        for (Map.Entry<Object, Object> entry : flows.entrySet()) {
            Long claimId;
            try {
                claimId = Long.valueOf(entry.getKey().toString());
            } catch (NumberFormatException e) {
                continue;
            }
            String[] parts = entry.getValue().toString().split("\\|", -1);
            if (parts.length < 5) {
                continue;
            }
            int userId = 0;
            try {
                userId = Integer.parseInt(parts[0].trim());
            } catch (NumberFormatException ignored) {
            }
            String status = parts[3];
            boolean dbExists = dbClaimIds.contains(claimId);
            reconciliationLogService.add(couponId, claimId, userId, status,
                    dbExists ? LeomallReconciliationLog.DB_EXISTS : LeomallReconciliationLog.DB_MISSING,
                    LeomallReconciliationLog.DIFF_ARCHIVED, LeomallReconciliationLog.ACTION_ARCHIVE,
                    0, "活动结束流水归档:status=" + status + ",dbExists=" + dbExists);
            archived++;
        }

        // 归档完成后清理活动三键（先落日志后删键，删键失败下轮会重复归档日志，可审计可接受）
        seckillRedisOperator.evictActivity(couponId);
        logger.info("秒杀流水归档完成 couponId=" + couponId + ", archived=" + archived);
    }
}