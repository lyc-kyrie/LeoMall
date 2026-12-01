package com.leomall.wx.config;

import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.db.domain.LeomallCoupon;
import com.leomall.db.domain.LeomallSeckillCoupon;
import com.leomall.db.service.LeomallCouponService;
import com.leomall.db.service.LeomallSeckillCouponService;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.util.List;

/**
 * 秒杀启动预热：将 leomall_seckill_coupon 现存活动 warm 进 Redis Hash。
 * 仅在 Redis 未加载时写入，避免重启覆盖在途扣减的库存。
 * 初始化失败不阻断应用启动。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillStartupInitializer implements ApplicationRunner {
    private static final Log logger = LogFactory.getLog(SeckillStartupInitializer.class);

    private final LeomallSeckillCouponService seckillCouponService;
    private final LeomallCouponService couponService;
    private final SeckillRedisOperator seckillRedisOperator;

    @Value("${leomall.redis.enabled:false}")
    private boolean redisEnabled;

    public SeckillStartupInitializer(LeomallSeckillCouponService seckillCouponService,
                                     LeomallCouponService couponService,
                                     SeckillRedisOperator seckillRedisOperator) {
        this.seckillCouponService = seckillCouponService;
        this.couponService = couponService;
        this.seckillRedisOperator = seckillRedisOperator;
    }

    @Override
    public void run(ApplicationArguments args) {
        if (!redisEnabled) {
            logger.error("[ALERT][CRITICAL] leomall.seckill.enabled=true 但 leomall.redis.enabled=false，"
                    + "秒杀链路依赖 Redis，请开启 Redis 后重启，否则秒杀接口将不可用");
            return;
        }
        try {
            List<LeomallSeckillCoupon> activities = seckillCouponService.list();
            int count = 0;
            for (LeomallSeckillCoupon activity : activities) {
                if (!seckillRedisOperator.isLoaded(activity.getCouponId())) {
                    LeomallCoupon coupon = couponService.findById(activity.getCouponId());
                    int limit = coupon == null || coupon.getLimit() == null
                            ? 1 : coupon.getLimit().intValue();
                    seckillRedisOperator.loadCoupon(activity.getCouponId(), activity.getStock(),
                            activity.getBeginTime(), activity.getEndTime(), limit);
                    count++;
                }
            }
            logger.info("秒杀活动warm完成，新增加载" + count + "个(库中共" + activities.size() + "个活动)");
        } catch (Exception e) {
            logger.error("秒杀活动warm失败(不影响启动)", e);
        }
    }
}