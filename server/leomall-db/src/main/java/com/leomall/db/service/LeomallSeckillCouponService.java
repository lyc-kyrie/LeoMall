package com.leomall.db.service;

import com.leomall.db.dao.SeckillCouponMapper;
import com.leomall.db.domain.LeomallSeckillCoupon;
import org.springframework.stereotype.Service;

import jakarta.annotation.Resource;
import java.util.List;

/**
 * 秒杀活动表服务。
 */
@Service
public class LeomallSeckillCouponService {
    @Resource
    private SeckillCouponMapper seckillCouponMapper;

    public void add(LeomallSeckillCoupon record) {
        seckillCouponMapper.insert(record);
    }

    public LeomallSeckillCoupon findByCouponId(Integer couponId) {
        return seckillCouponMapper.selectByCouponId(couponId);
    }

    public List<LeomallSeckillCoupon> list() {
        return seckillCouponMapper.selectAll();
    }

    /** 全部秒杀券ID，供普通领券列表排除秒杀券 */
    public List<Integer> allCouponIds() {
        return seckillCouponMapper.selectAllCouponIds();
    }

    public int update(LeomallSeckillCoupon record) {
        return seckillCouponMapper.updateByCouponId(record);
    }

    /** 消费端落库时的 DB 乐观扣减，返回影响行数（0=库存不足） */
    public int reduceStock(Integer couponId) {
        return seckillCouponMapper.reduceStock(couponId);
    }

    public int deleteByCouponId(Integer couponId) {
        return seckillCouponMapper.deleteByCouponId(couponId);
    }
}