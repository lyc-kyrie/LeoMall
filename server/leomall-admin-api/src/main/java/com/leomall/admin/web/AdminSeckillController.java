package com.leomall.admin.web;

import com.leomall.admin.annotation.RequiresPermissionsDesc;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.util.ResponseUtil;
import com.leomall.db.domain.LeomallCoupon;
import com.leomall.db.domain.LeomallSeckillCoupon;
import com.leomall.db.service.LeomallCouponService;
import com.leomall.db.service.LeomallSeckillCouponService;
import com.leomall.db.util.CouponConstant;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import jakarta.validation.constraints.NotNull;
import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 秒杀活动管理：创建/查询/编辑/删除限量优惠券抢购活动。
 * 准入校验：券必须为通用券、正常状态、限量(total>0)、限领>=1，活动库存<=券总量。
 * 编辑/删除仅允许在活动开始前（开始后 Redis 存在在途扣减，改动会破坏一致性）。
 * 秒杀开关开启时同步 warm/清理 Redis；关闭时仅维护 DB（开启后由启动预热补齐）。
 */
@RestController
@RequestMapping("/leomall/admin/seckill")
@Validated
public class AdminSeckillController {
    private final Log logger = LogFactory.getLog(AdminSeckillController.class);

    private final LeomallSeckillCouponService seckillCouponService;
    private final LeomallCouponService couponService;
    private final ObjectProvider<SeckillRedisOperator> operatorProvider;

    public AdminSeckillController(LeomallSeckillCouponService seckillCouponService,
                                  LeomallCouponService couponService,
                                  ObjectProvider<SeckillRedisOperator> operatorProvider) {
        this.seckillCouponService = seckillCouponService;
        this.couponService = couponService;
        this.operatorProvider = operatorProvider;
    }

    @PreAuthorize("hasAuthority('admin:seckill:list')")
    @RequiresPermissionsDesc(menu = {"推广管理", "秒杀管理"}, button = "查询")
    @GetMapping("/list")
    public Object list() {
        List<LeomallSeckillCoupon> activities = seckillCouponService.list();
        return ResponseUtil.okList(activities);
    }

    @PreAuthorize("hasAuthority('admin:seckill:read')")
    @RequiresPermissionsDesc(menu = {"推广管理", "秒杀管理"}, button = "详情")
    @GetMapping("/read")
    public Object read(@NotNull Integer couponId) {
        LeomallSeckillCoupon activity = seckillCouponService.findByCouponId(couponId);
        if (activity == null) {
            return ResponseUtil.badArgumentValue();
        }
        Map<String, Object> data = new HashMap<>(2);
        data.put("activity", activity);
        data.put("coupon", couponService.findById(couponId));
        return ResponseUtil.ok(data);
    }

    @PreAuthorize("hasAuthority('admin:seckill:create')")
    @RequiresPermissionsDesc(menu = {"推广管理", "秒杀管理"}, button = "添加")
    @PostMapping("/create")
    public Object create(@RequestBody LeomallSeckillCoupon activity) {
        Object error = validate(activity);
        if (error != null) {
            return error;
        }
        if (seckillCouponService.findByCouponId(activity.getCouponId()) != null) {
            return ResponseUtil.fail(402, "该优惠券已配置秒杀活动");
        }

        seckillCouponService.add(activity);
        warm(activity);
        return ResponseUtil.ok(activity);
    }

    @PreAuthorize("hasAuthority('admin:seckill:update')")
    @RequiresPermissionsDesc(menu = {"推广管理", "秒杀管理"}, button = "编辑")
    @PostMapping("/update")
    public Object update(@RequestBody LeomallSeckillCoupon activity) {
        Object error = validate(activity);
        if (error != null) {
            return error;
        }
        LeomallSeckillCoupon existing = seckillCouponService.findByCouponId(activity.getCouponId());
        if (existing == null) {
            return ResponseUtil.badArgumentValue();
        }
        if (!LocalDateTime.now().isBefore(existing.getBeginTime())) {
            return ResponseUtil.fail(402, "活动已开始，不允许编辑");
        }

        if (seckillCouponService.update(activity) == 0) {
            return ResponseUtil.updatedDataFailed();
        }
        // 未开始的活动无在途扣减，可安全重建 Redis
        SeckillRedisOperator operator = operatorProvider.getIfAvailable();
        if (operator != null) {
            operator.evictActivity(activity.getCouponId());
        }
        warm(activity);
        return ResponseUtil.ok(activity);
    }

    @PreAuthorize("hasAuthority('admin:seckill:delete')")
    @RequiresPermissionsDesc(menu = {"推广管理", "秒杀管理"}, button = "删除")
    @PostMapping("/delete")
    public Object delete(@RequestBody LeomallSeckillCoupon activity) {
        if (activity.getCouponId() == null) {
            return ResponseUtil.badArgument();
        }
        LeomallSeckillCoupon existing = seckillCouponService.findByCouponId(activity.getCouponId());
        if (existing == null) {
            return ResponseUtil.badArgumentValue();
        }
        if (!LocalDateTime.now().isBefore(existing.getBeginTime())) {
            return ResponseUtil.fail(402, "活动已开始，不允许删除；结束活动的流水需保留至对账归档");
        }

        seckillCouponService.deleteByCouponId(activity.getCouponId());
        SeckillRedisOperator operator = operatorProvider.getIfAvailable();
        if (operator != null) {
            operator.evictActivity(activity.getCouponId());
        }
        return ResponseUtil.ok();
    }

    /** 准入校验：字段完整性 + 券规则适配秒杀语义 */
    private Object validate(LeomallSeckillCoupon activity) {
        Integer couponId = activity.getCouponId();
        Integer stock = activity.getStock();
        LocalDateTime beginTime = activity.getBeginTime();
        LocalDateTime endTime = activity.getEndTime();
        if (couponId == null || stock == null || beginTime == null || endTime == null) {
            return ResponseUtil.badArgument();
        }
        if (stock <= 0) {
            return ResponseUtil.fail(402, "活动库存必须大于0");
        }
        if (!beginTime.isBefore(endTime)) {
            return ResponseUtil.fail(402, "抢购开始时间必须早于结束时间");
        }
        LeomallCoupon coupon = couponService.findById(couponId);
        if (coupon == null) {
            return ResponseUtil.fail(402, "优惠券不存在");
        }
        if (!CouponConstant.TYPE_COMMON.equals(coupon.getType())) {
            return ResponseUtil.fail(402, "仅通用领取型优惠券可配置秒杀");
        }
        if (!CouponConstant.STATUS_NORMAL.equals(coupon.getStatus())) {
            return ResponseUtil.fail(402, "优惠券状态不可用");
        }
        if (coupon.getTotal() == null || coupon.getTotal() <= 0) {
            return ResponseUtil.fail(402, "不限量优惠券不可配置秒杀");
        }
        if (stock > coupon.getTotal()) {
            return ResponseUtil.fail(402, "活动库存不能超过优惠券总量");
        }
        if (coupon.getLimit() == null || coupon.getLimit() < 1) {
            return ResponseUtil.fail(402, "秒杀优惠券必须设置限领数量(>=1)");
        }
        return null;
    }

    /** 秒杀开关开启时同步 warm 进 Redis；关闭时仅维护 DB */
    private void warm(LeomallSeckillCoupon activity) {
        SeckillRedisOperator operator = operatorProvider.getIfAvailable();
        if (operator == null) {
            return;
        }
        try {
            LeomallCoupon coupon = couponService.findById(activity.getCouponId());
            int limit = coupon == null || coupon.getLimit() == null ? 1 : coupon.getLimit().intValue();
            operator.loadCoupon(activity.getCouponId(), activity.getStock(),
                    activity.getBeginTime(), activity.getEndTime(), limit);
        } catch (Exception e) {
            // warm 失败不回滚 DB：启动预热会补齐未加载活动
            logger.error("秒杀活动warm失败 couponId=" + activity.getCouponId(), e);
        }
    }
}