package com.leomall.db.service;

import com.leomall.db.dao.SeckillClaimMapper;
import com.leomall.db.domain.SeckillClaimRecord;
import com.leomall.db.util.CouponUserConstant;
import org.springframework.stereotype.Service;

import jakarta.annotation.Resource;
import java.time.LocalDateTime;
import java.util.List;

/**
 * 秒杀领取记录服务（leomall_coupon_user 的 claim_id 视图）。
 */
@Service
public class LeomallSeckillClaimService {
    @Resource
    private SeckillClaimMapper seckillClaimMapper;

    /**
     * 插入秒杀领取记录。claim_id 唯一索引冲突时抛 DuplicateKeyException，
     * 由调用方（消费端）按幂等成功处理并回滚本事务内的库存扣减。
     */
    public int addClaim(Integer userId, Integer couponId, Long claimId,
                        LocalDateTime startTime, LocalDateTime endTime) {
        return seckillClaimMapper.insertClaim(userId, couponId, claimId,
                CouponUserConstant.STATUS_USABLE, startTime, endTime);
    }

    public SeckillClaimRecord findByClaimId(Long claimId) {
        return seckillClaimMapper.selectByClaimId(claimId);
    }

    public List<SeckillClaimRecord> listByCoupon(Integer couponId) {
        return seckillClaimMapper.selectClaimsByCoupon(couponId);
    }
}