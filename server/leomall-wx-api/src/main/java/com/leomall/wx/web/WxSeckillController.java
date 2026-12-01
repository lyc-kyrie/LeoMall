package com.leomall.wx.web;

import com.leomall.core.util.ResponseUtil;
import com.leomall.wx.annotation.LoginUser;
import com.leomall.wx.service.SeckillService;
import com.leomall.wx.util.WxResponseCode;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * 优惠券秒杀服务。
 * 秒杀开关关闭时接口保留但返回「秒杀活动未开放」（SeckillService 条件装配，
 * 通过 ObjectProvider 探测，避免关闭态 404 破坏前端契约）。
 */
@RestController
@RequestMapping("/leomall/wx/seckill")
@Validated
public class WxSeckillController {

    private final ObjectProvider<SeckillService> seckillServiceProvider;

    public WxSeckillController(ObjectProvider<SeckillService> seckillServiceProvider) {
        this.seckillServiceProvider = seckillServiceProvider;
    }

    /**
     * 秒杀活动列表（展示用）。无需登录即可浏览；抢购仍需登录。
     */
    @GetMapping("list")
    public Object list() {
        SeckillService seckillService = seckillServiceProvider.getIfAvailable();
        if (seckillService == null) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动未开放");
        }
        return seckillService.list();
    }

    /**
     * 秒杀活动详情。
     */
    @GetMapping("info/{couponId}")
    public Object info(@PathVariable Integer couponId) {
        if (couponId == null || couponId <= 0) {
            return ResponseUtil.badArgument();
        }
        SeckillService seckillService = seckillServiceProvider.getIfAvailable();
        if (seckillService == null) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动未开放");
        }
        return seckillService.info(couponId);
    }

    /**
     * 秒杀领券：预扣成功立即返回 {claimId}，落库异步完成，前端凭 claimId 轮询 result。
     */
    @PostMapping("claim/{couponId}")
    public Object claim(@LoginUser Integer userId, @PathVariable Integer couponId) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        if (couponId == null || couponId <= 0) {
            return ResponseUtil.badArgument();
        }
        SeckillService seckillService = seckillServiceProvider.getIfAvailable();
        if (seckillService == null) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动未开放");
        }
        return seckillService.claim(userId, couponId);
    }

    /**
     * 领取结果查询（前端轮询）：status = PROCESSING / SUCCESS / FAILED。
     */
    @GetMapping("result")
    public Object result(@LoginUser Integer userId,
                         @RequestParam Long claimId,
                         @RequestParam Integer couponId) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        if (claimId == null || claimId <= 0 || couponId == null || couponId <= 0) {
            return ResponseUtil.badArgument();
        }
        SeckillService seckillService = seckillServiceProvider.getIfAvailable();
        if (seckillService == null) {
            return ResponseUtil.fail(WxResponseCode.SECKILL_UNAVAILABLE, "秒杀活动未开放");
        }
        return seckillService.result(userId, claimId, couponId);
    }
}