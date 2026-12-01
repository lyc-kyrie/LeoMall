package com.leomall.wx.service;

import com.leomall.core.seckill.RedisIdWorker;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.util.ResponseUtil;
import com.leomall.db.domain.LeomallCoupon;
import com.leomall.db.domain.LeomallSeckillCoupon;
import com.leomall.db.domain.SeckillClaimRecord;
import com.leomall.db.service.LeomallCouponService;
import com.leomall.db.service.LeomallSeckillClaimService;
import com.leomall.db.service.LeomallSeckillCouponService;
import com.leomall.db.util.CouponConstant;
import com.leomall.wx.mq.SeckillClaimMessage;
import com.leomall.wx.mq.SeckillClaimProducer;
import com.leomall.wx.util.WxResponseCode;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 秒杀领券入口服务。
 * 链路：访问令牌前置校验 + IP/用户限流(拦截器) -> Redis Lua 预扣(原子) ->
 * Kafka 异步落库 -> 消费端幂等创建领券记录。
 * 热路径零数据库查询：活动库存/时间窗/限领数全部由 Lua 在 Redis 内校验。
 */
@Service
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillService {

    private final RedisIdWorker redisIdWorker;
    private final SeckillRedisOperator seckillRedisOperator;
    private final SeckillClaimProducer seckillClaimProducer;
    private final LeomallSeckillClaimService seckillClaimService;
    private final LeomallSeckillCouponService seckillCouponService;
    private final LeomallCouponService couponService;

    public SeckillService(RedisIdWorker redisIdWorker,
                          SeckillRedisOperator seckillRedisOperator,
                          SeckillClaimProducer seckillClaimProducer,
                          LeomallSeckillClaimService seckillClaimService,
                          LeomallSeckillCouponService seckillCouponService,
                          LeomallCouponService couponService) {
        this.redisIdWorker = redisIdWorker;
        this.seckillRedisOperator = seckillRedisOperator;
        this.seckillClaimProducer = seckillClaimProducer;
        this.seckillClaimService = seckillClaimService;
        this.seckillCouponService = seckillCouponService;
        this.couponService = couponService;
    }

    /**
     * 秒杀活动列表（展示用，低频查询走 DB；库存为活动配置值，实时余量以抢购结果为准）。
     */
    public Object list() {
        List<LeomallSeckillCoupon> activities = seckillCouponService.list();
        List<Map<String, Object>> result = new ArrayList<>(activities.size());
        for (LeomallSeckillCoupon activity : activities) {
            Map<String, Object> item = buildItem(activity);
            if (item != null) {
                result.add(item);
            }
        }
        return ResponseUtil.okList(result);
    }

    /** 单个秒杀活动详情 */
    public Object info(Integer couponId) {
        LeomallSeckillCoupon activity = seckillCouponService.findByCouponId(couponId);
        if (activity == null) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动不存在或已下架");
        }
        Map<String, Object> item = buildItem(activity);
        if (item == null) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动不存在或已下架");
        }
        return ResponseUtil.ok(item);
    }

    private Map<String, Object> buildItem(LeomallSeckillCoupon activity) {
        LeomallCoupon coupon = couponService.findById(activity.getCouponId());
        // status 之外再排除逻辑删除的券，否则下架活动仍会出现在秒杀列表
        if (coupon == null || !CouponConstant.STATUS_NORMAL.equals(coupon.getStatus())
                || Boolean.TRUE.equals(coupon.getDeleted())) {
            return null;
        }
        LocalDateTime now = LocalDateTime.now();
        String status;
        if (now.isBefore(activity.getBeginTime())) {
            status = "NOT_START";
        } else if (now.isAfter(activity.getEndTime())) {
            status = "ENDED";
        } else {
            status = "ONGOING";
        }
        Map<String, Object> item = new HashMap<>(12);
        item.put("couponId", activity.getCouponId());
        item.put("name", coupon.getName());
        item.put("desc", coupon.getDesc());
        item.put("tag", coupon.getTag());
        item.put("discount", coupon.getDiscount());
        item.put("min", coupon.getMin());
        item.put("limit", coupon.getLimit());
        item.put("stock", activity.getStock());
        item.put("beginTime", activity.getBeginTime());
        item.put("endTime", activity.getEndTime());
        item.put("status", status);
        return item;
    }

    /**
     * 秒杀领券：预扣成功立即返回 claimId，前端凭 claimId 轮询领取结果。
     */
    public Object claim(Integer userId, Integer couponId) {
        // 1.生成全局唯一领取凭据号（仅作业务号，不触碰表自增主键）
        long claimId = redisIdWorker.nextId("seckill");
        // 2.Lua 原子：活动状态校验 + 库存预扣 + 限领计数 + 扣减流水(不触数据库)
        long code = seckillRedisOperator.deduct(couponId, userId, claimId);
        if (code != 0) {
            return failByCode(code);
        }
        // 3.发送 Kafka 消息异步落库(幂等发送 + 失败重试 + 投递失败回滚)
        seckillClaimProducer.send(new SeckillClaimMessage(claimId, userId, couponId,
                System.currentTimeMillis()));
        // 4.返回凭据号
        Map<String, Object> data = new HashMap<>(1);
        data.put("claimId", claimId);
        return ResponseUtil.ok(data);
    }

    /**
     * 领取结果查询（前端轮询）：
     * DB 有记录 -> SUCCESS；流水 DEDUCTED/CONFIRMED -> PROCESSING；
     * 流水 ROLLED_BACK 或无流水无记录 -> FAILED。
     */
    public Object result(Integer userId, Long claimId, Integer couponId) {
        Map<String, Object> data = new HashMap<>(2);
        SeckillClaimRecord record = seckillClaimService.findByClaimId(claimId);
        if (record != null) {
            // 校验归属，防止横向越权查询他人领取记录
            if (!record.getUserId().equals(userId)) {
                return ResponseUtil.badArgumentValue();
            }
            data.put("status", "SUCCESS");
            data.put("couponUserId", record.getId());
            return ResponseUtil.ok(data);
        }
        String flowStatus = seckillRedisOperator.getFlowStatus(couponId, claimId);
        if (SeckillRedisOperator.FLOW_DEDUCTED.equals(flowStatus)
                || SeckillRedisOperator.FLOW_CONFIRMED.equals(flowStatus)) {
            data.put("status", "PROCESSING");
        } else {
            data.put("status", "FAILED");
        }
        return ResponseUtil.ok(data);
    }

    private Object failByCode(long code) {
        if (code == 1) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_NOT_START, "秒杀尚未开始");
        }
        if (code == 2) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_ENDED, "秒杀已经结束");
        }
        if (code == 3) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_NO_STOCK, "优惠券已抢完");
        }
        if (code == 4) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_EXCEED_LIMIT, "已达限领数量");
        }
        return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动不存在或已下架");
    }
}