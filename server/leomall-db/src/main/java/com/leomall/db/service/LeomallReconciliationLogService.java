package com.leomall.db.service;

import com.leomall.db.dao.ReconciliationLogMapper;
import com.leomall.db.domain.LeomallReconciliationLog;
import org.springframework.stereotype.Service;

import jakarta.annotation.Resource;
import java.time.LocalDateTime;

/**
 * 秒杀对账日志服务。
 */
@Service
public class LeomallReconciliationLogService {
    @Resource
    private ReconciliationLogMapper reconciliationLogMapper;

    public void add(Integer couponId, Long claimId, Integer userId, String redisState, String dbState,
                    String diffType, String action, int retryCount, String detail) {
        LeomallReconciliationLog record = new LeomallReconciliationLog();
        record.setCouponId(couponId);
        record.setClaimId(claimId);
        record.setUserId(userId);
        record.setRedisState(redisState);
        record.setDbState(dbState);
        record.setDiffType(diffType);
        record.setAction(action);
        record.setRetryCount(retryCount);
        record.setDetail(detail);
        reconciliationLogMapper.insert(record);
    }

    /** 清理 days 天前的一致性日志（异常日志永久保留） */
    public int cleanupMatched(int days) {
        return reconciliationLogMapper.deleteMatchedBefore(LocalDateTime.now().minusDays(days));
    }
}