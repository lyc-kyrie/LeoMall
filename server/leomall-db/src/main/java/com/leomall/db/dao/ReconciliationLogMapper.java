package com.leomall.db.dao;

import com.leomall.db.domain.LeomallReconciliationLog;
import org.apache.ibatis.annotations.Delete;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Options;
import org.apache.ibatis.annotations.Param;

import java.time.LocalDateTime;

/**
 * 秒杀对账日志 Mapper（手写注解式）。
 */
public interface ReconciliationLogMapper {

    @Insert("INSERT INTO leomall_reconciliation_log(coupon_id, claim_id, user_id, redis_state, db_state, "
            + "diff_type, action, retry_count, detail, add_time) "
            + "VALUES(#{couponId}, #{claimId}, #{userId}, #{redisState}, #{dbState}, "
            + "#{diffType}, #{action}, #{retryCount}, #{detail}, NOW())")
    @Options(useGeneratedKeys = true, keyProperty = "id")
    int insert(LeomallReconciliationLog record);

    /** 清理过期的一致性(MATCHED)日志；REDIS_ONLY/DB_ONLY 永久保留待审计 */
    @Delete("DELETE FROM leomall_reconciliation_log WHERE diff_type = 'MATCHED' AND add_time < #{before}")
    int deleteMatchedBefore(@Param("before") LocalDateTime before);
}