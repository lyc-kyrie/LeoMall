package com.leomall.db.dao;

import com.leomall.db.domain.LeomallSeckillCoupon;
import org.apache.ibatis.annotations.Delete;
import org.apache.ibatis.annotations.Insert;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;
import org.apache.ibatis.annotations.Update;

import java.util.List;

/**
 * 秒杀活动表 Mapper（手写注解式，先例见 AgentStatMapper）。
 * 由启动类上的 @MapperScan("com.leomall.db.dao") 自动注册。
 */
public interface SeckillCouponMapper {

    @Insert("INSERT INTO leomall_seckill_coupon(coupon_id, stock, begin_time, end_time, add_time, update_time) "
            + "VALUES(#{couponId}, #{stock}, #{beginTime}, #{endTime}, NOW(), NOW())")
    int insert(LeomallSeckillCoupon record);

    @Select("SELECT coupon_id AS couponId, stock, begin_time AS beginTime, end_time AS endTime, "
            + "add_time AS addTime, update_time AS updateTime "
            + "FROM leomall_seckill_coupon WHERE coupon_id = #{couponId}")
    LeomallSeckillCoupon selectByCouponId(@Param("couponId") Integer couponId);

    @Select("SELECT coupon_id AS couponId, stock, begin_time AS beginTime, end_time AS endTime, "
            + "add_time AS addTime, update_time AS updateTime "
            + "FROM leomall_seckill_coupon ORDER BY begin_time DESC")
    List<LeomallSeckillCoupon> selectAll();

    /** 全部秒杀券ID：普通领券入口据此排除秒杀券，避免绕过秒杀通道直接领取 */
    @Select("SELECT coupon_id FROM leomall_seckill_coupon")
    List<Integer> selectAllCouponIds();

    @Update("UPDATE leomall_seckill_coupon SET stock = #{stock}, begin_time = #{beginTime}, "
            + "end_time = #{endTime}, update_time = NOW() WHERE coupon_id = #{couponId}")
    int updateByCouponId(LeomallSeckillCoupon record);

    /** 消费端落库时的 DB 乐观扣减（stock > 0 条件更新），影响行数 0 表示库存不足 */
    @Update("UPDATE leomall_seckill_coupon SET stock = stock - 1, update_time = NOW() "
            + "WHERE coupon_id = #{couponId} AND stock > 0")
    int reduceStock(@Param("couponId") Integer couponId);

    @Delete("DELETE FROM leomall_seckill_coupon WHERE coupon_id = #{couponId}")
    int deleteByCouponId(@Param("couponId") Integer couponId);
}