package com.leomall.db.domain;

import java.time.LocalDateTime;

/**
 * 秒杀对账日志（leomall_reconciliation_log）。
 * 记录 Redis 扣减流水 / DB 领券记录 / 日志 三方校验的结果与补偿动作。
 */
public class LeomallReconciliationLog {
    /** 差异类型 */
    public static final String DIFF_MATCHED = "MATCHED";
    public static final String DIFF_REDIS_ONLY = "REDIS_ONLY";
    public static final String DIFF_DB_ONLY = "DB_ONLY";
    /** 活动结束后流水归档（终态流水转存日志后清理 Redis 键） */
    public static final String DIFF_ARCHIVED = "ARCHIVED";
    /** 补偿动作 */
    public static final String ACTION_NONE = "NONE";
    public static final String ACTION_REDRIVE = "REDRIVE";
    public static final String ACTION_ROLLBACK = "ROLLBACK";
    public static final String ACTION_ARCHIVE = "ARCHIVE";
    /** DB 侧状态 */
    public static final String DB_EXISTS = "EXISTS";
    public static final String DB_MISSING = "MISSING";
    /** Redis 侧状态（流水缺失） */
    public static final String REDIS_MISSING = "MISSING";

    private Long id;
    private Integer couponId;
    private Long claimId;
    private Integer userId;
    private String redisState;
    private String dbState;
    private String diffType;
    private String action;
    private Integer retryCount;
    private String detail;
    private LocalDateTime addTime;

    public Long getId() {
        return id;
    }

    public void setId(Long id) {
        this.id = id;
    }

    public Integer getCouponId() {
        return couponId;
    }

    public void setCouponId(Integer couponId) {
        this.couponId = couponId;
    }

    public Long getClaimId() {
        return claimId;
    }

    public void setClaimId(Long claimId) {
        this.claimId = claimId;
    }

    public Integer getUserId() {
        return userId;
    }

    public void setUserId(Integer userId) {
        this.userId = userId;
    }

    public String getRedisState() {
        return redisState;
    }

    public void setRedisState(String redisState) {
        this.redisState = redisState;
    }

    public String getDbState() {
        return dbState;
    }

    public void setDbState(String dbState) {
        this.dbState = dbState;
    }

    public String getDiffType() {
        return diffType;
    }

    public void setDiffType(String diffType) {
        this.diffType = diffType;
    }

    public String getAction() {
        return action;
    }

    public void setAction(String action) {
        this.action = action;
    }

    public Integer getRetryCount() {
        return retryCount;
    }

    public void setRetryCount(Integer retryCount) {
        this.retryCount = retryCount;
    }

    public String getDetail() {
        return detail;
    }

    public void setDetail(String detail) {
        this.detail = detail;
    }

    public LocalDateTime getAddTime() {
        return addTime;
    }

    public void setAddTime(LocalDateTime addTime) {
        this.addTime = addTime;
    }
}