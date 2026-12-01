package com.leomall.db.dao;

import com.leomall.db.domain.SeckillClaimRecord;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

import java.time.LocalDateTime;
import java.util.List;

/**
 * 秒杀领取记录 Mapper：读写 leomall_coupon_user 的 claim_id 相关字段。
 * 不改动 MBG 生成的 LeomallCouponUserMapper；claim_id 唯一索引是消费端最后一道幂等防线。
 */
public interface SeckillClaimMapper {

    /**
     * 插入秒杀领取记录（含 claim_id）。
     * 并发穿透前置查重时抛 DuplicateKeyException，由消费端按幂等成功处理。
     */
    @Insert("INSERT INTO leomall_coupon_user(user_id, coupon_id, claim_id, status, start_time, end_time, "
            + "add_time, update_time, deleted) "
            + "VALUES(#{userId}, #{couponId}, #{claimId}, #{status}, #{startTime}, #{endTime}, NOW(), NOW(), 0)")
    int insertClaim(@Param("userId") Integer userId, @Param("couponId") Integer couponId,
                    @Param("claimId") Long claimId, @Param("status") Short status,
                    @Param("startTime") LocalDateTime startTime, @Param("endTime") LocalDateTime endTime);

    @Select("SELECT id, user_id AS userId, coupon_id AS couponId, claim_id AS claimId, status, "
            + "start_time AS startTime, end_time AS endTime, add_time AS addTime "
            + "FROM leomall_coupon_user WHERE claim_id = #{claimId} AND deleted = 0")
    SeckillClaimRecord selectByClaimId(@Param("claimId") Long claimId);

    /** 对账用：某券的全部秒杀领取记录（普通领券 claim_id 为 NULL，不参与对账） */
    @Select("SELECT id, user_id AS userId, coupon_id AS couponId, claim_id AS claimId, status, "
            + "start_time AS startTime, end_time AS endTime, add_time AS addTime "
            + "FROM leomall_coupon_user WHERE coupon_id = #{couponId} AND claim_id IS NOT NULL AND deleted = 0")
    List<SeckillClaimRecord> selectClaimsByCoupon(@Param("couponId") Integer couponId);
}