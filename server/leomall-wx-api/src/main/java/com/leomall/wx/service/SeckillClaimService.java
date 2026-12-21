package com.leomall.wx.service;

import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.state.StateStore;
import com.leomall.db.domain.LeomallCoupon;
import com.leomall.db.service.LeomallCouponService;
import com.leomall.db.service.LeomallCouponUserService;
import com.leomall.db.service.LeomallSeckillClaimService;
import com.leomall.db.service.LeomallSeckillCouponService;
import com.leomall.db.util.CouponConstant;
import com.leomall.wx.mq.SeckillClaimMessage;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.LocalDateTime;

/**
 * 消费端异步创建领券记录：
 * 幂等1 claim_id 查重 -> 用户维度分布式锁兜底 -> 幂等2 限领复查 ->
 * DB 活动库存乐观扣减 -> INSERT(claim_id 唯一索引最后防线) -> 流水 CONFIRMED。
 * 抛出异常触发 Kafka 指数退避重试直至 DLT；
 * DuplicateKeyException 由消费者按幂等成功处理（本事务回滚，库存不被重复扣减）。
 */
@Service
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillClaimService {
    private static final Log logger = LogFactory.getLog(SeckillClaimService.class);

    private final LeomallSeckillClaimService seckillClaimService;
    private final LeomallSeckillCouponService seckillCouponService;
    private final LeomallCouponService couponService;
    private final LeomallCouponUserService couponUserService;
    private final SeckillRedisOperator seckillRedisOperator;
    private final StateStore stateStore;

    public SeckillClaimService(LeomallSeckillClaimService seckillClaimService,
                               LeomallSeckillCouponService seckillCouponService,
                               LeomallCouponService couponService,
                               LeomallCouponUserService couponUserService,
                               SeckillRedisOperator seckillRedisOperator,
                               StateStore stateStore) {
        this.seckillClaimService = seckillClaimService;
        this.seckillCouponService = seckillCouponService;
        this.couponService = couponService;
        this.couponUserService = couponUserService;
        this.seckillRedisOperator = seckillRedisOperator;
        this.stateStore = stateStore;
    }

    @Transactional(rollbackFor = Exception.class)
    public void createClaim(SeckillClaimMessage message) {
        Integer userId = message.getUserId();
        Integer couponId = message.getCouponId();
        Long claimId = message.getClaimId();

        // 幂等1：claim_id 已存在说明重复消费，确认流水后直接返回
        if (seckillClaimService.findByClaimId(claimId) != null) {
            logger.warn("领取记录已存在，跳过重复消费 claimId=" + claimId);
            markConfirmedQuietly(couponId, claimId);
            return;
        }

        // N8（C3 soak 发现的资损竞态）：消费积压超过 claim-timeout 时，对账会回滚在途
        // claim（Redis 库存回补、限领计数 -1、流水 ROLLED_BACK）。迟到消息若继续落库，
        // 会发出「幽灵券」：用户持有券但 result=FAILED、Redis 库存已回补 -> 超卖。
        // 流水已回滚则丢弃迟到消息，与 result/对账终态保持一致。
        // 流水不存在（活动结束归档后）时放行，沿用既有幂等链路兜底。
        String flowStatus = seckillRedisOperator.getFlowStatus(couponId, claimId);
        if (SeckillRedisOperator.FLOW_ROLLED_BACK.equals(flowStatus)) {
            logger.warn("流水已回滚，丢弃迟到消息 claimId=" + claimId + ", couponId=" + couponId);
            return;
        }

        // 分布式锁：防止同一用户并发重复领取(限领已在 Lua 保证，此处为兜底)
        String lockKey = "leomall:lock:seckill:claim:" + userId;
        String token = stateStore.tryLock(lockKey, Duration.ofSeconds(10));
        if (token == null) {
            // 获取锁失败交由消息重试处理
            throw new IllegalStateException("获取领券锁失败，稍后重试 userId=" + userId);
        }
        try {
            LeomallCoupon coupon = couponService.findById(couponId);
            if (coupon == null) {
                // 券不存在(被删除)：不可恢复，重试耗尽后 DLT 回滚
                throw new IllegalStateException("优惠券不存在 couponId=" + couponId);
            }

            // 幂等2：限领兜底(数据库层)
            int limit = coupon.getLimit() == null ? 1 : coupon.getLimit().intValue();
            int count = couponUserService.countUserAndCoupon(userId, couponId);
            if (limit != 0 && count >= limit) {
                logger.warn("用户已达限领数量，跳过重复领取 userId=" + userId + ", couponId=" + couponId);
                markConfirmedQuietly(couponId, claimId);
                return;
            }

            // 扣减数据库活动库存(乐观锁 stock > 0)
            if (seckillCouponService.reduceStock(couponId) == 0) {
                // Redis 已预扣，正常不应发生；抛异常触发重试/DLT 回滚
                throw new IllegalStateException("数据库活动库存不足 couponId=" + couponId);
            }

            // 创建领券记录(有效期规则与普通领券一致)；
            // claim_id 唯一索引冲突时抛 DuplicateKeyException，本事务回滚(库存扣减一并撤销)
            LocalDateTime startTime;
            LocalDateTime endTime;
            if (CouponConstant.TIME_TYPE_TIME.equals(coupon.getTimeType())) {
                startTime = coupon.getStartTime();
                endTime = coupon.getEndTime();
            } else {
                LocalDateTime now = LocalDateTime.now();
                startTime = now;
                endTime = now.plusDays(coupon.getDays() == null ? 0 : coupon.getDays());
            }
            seckillClaimService.addClaim(userId, couponId, claimId, startTime, endTime);

            // 流水确认：Redis 异常不影响落库，交由对账补偿
            markConfirmedQuietly(couponId, claimId);
            logger.debug("秒杀领券落库成功 claimId=" + claimId + ", userId=" + userId
                    + ", couponId=" + couponId);
        } finally {
            stateStore.unlock(lockKey, token);
        }
    }

    private void markConfirmedQuietly(Integer couponId, Long claimId) {
        try {
            seckillRedisOperator.markConfirmed(couponId, claimId);
        } catch (Exception e) {
            logger.error("流水确认失败(不影响落库，交由对账补偿) claimId=" + claimId, e);
        }
    }
}