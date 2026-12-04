package com.leomall.wx.web;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import com.leomall.core.system.SystemConfig;
import com.leomall.core.util.ResponseUtil;
import com.leomall.db.domain.LeomallCategory;
import com.leomall.db.domain.LeomallCoupon;
import com.leomall.db.domain.LeomallCouponUser;
import com.leomall.db.domain.LeomallGoods;
import com.leomall.db.service.*;
import com.leomall.wx.annotation.LoginUser;
import com.leomall.wx.service.HomeCacheManager;
import com.leomall.wx.service.WxGrouponRuleService;
import com.leomall.wx.vo.HomeCouponVo;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import jakarta.validation.constraints.NotNull;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.*;
import java.util.stream.Collectors;

/**
 * 首页服务
 */
@RestController
@RequestMapping("/leomall/wx/home")
@Validated
public class WxHomeController {
    private final Log logger = LogFactory.getLog(WxHomeController.class);

    @Autowired
    private LeomallAdService adService;

    @Autowired
    private LeomallGoodsService goodsService;

    @Autowired
    private LeomallBrandService brandService;

    @Autowired
    private LeomallTopicService topicService;

    @Autowired
    private LeomallCategoryService categoryService;

    @Autowired
    private WxGrouponRuleService grouponService;

    @Autowired
    private LeomallCouponService couponService;

    @Autowired
    private LeomallCouponUserService couponUserService;

    private final static ArrayBlockingQueue<Runnable> WORK_QUEUE = new ArrayBlockingQueue<>(9);

    private final static RejectedExecutionHandler HANDLER = new ThreadPoolExecutor.CallerRunsPolicy();

    private static ThreadPoolExecutor executorService = new ThreadPoolExecutor(9, 9, 1000, TimeUnit.MILLISECONDS, WORK_QUEUE, HANDLER);

    @GetMapping("/cache")
    public Object cache(@NotNull String key) {
        if (!key.equals("leomall_cache")) {
            return ResponseUtil.fail();
        }

        // 清除缓存
        HomeCacheManager.clearAll();
        return ResponseUtil.ok("缓存已清除");
    }

    /**
     * 首页数据
     * @param userId 当用户已经登录时，非空。为登录状态为null
     * @return 首页数据
     */
    @GetMapping("/index")
    public Object index(@LoginUser Integer userId) {
        //优先从缓存中读取
        if (HomeCacheManager.hasData(HomeCacheManager.INDEX)) {
            return ResponseUtil.ok(HomeCacheManager.getCacheData(HomeCacheManager.INDEX));
        }
        //相当于每次都是new的线程池 没意义
        //ExecutorService executorService = Executors.newFixedThreadPool(10);

        Callable<List> bannerListCallable = () -> adService.queryIndex();

        Callable<List> channelListCallable = () -> categoryService.queryChannel();

        // 首页券区：始终返回全部可领券，登录用户额外带 claimed 标记（已领取的置灰而不是剔除）
        Callable<List> couponListCallable = () -> homeCouponList(userId);


        Callable<List> newGoodsListCallable = () -> goodsService.queryByNew(0, SystemConfig.getNewLimit());

        Callable<List> hotGoodsListCallable = () -> goodsService.queryByHot(0, SystemConfig.getHotLimit());

        Callable<List> brandListCallable = () -> brandService.query(0, SystemConfig.getBrandLimit());

        Callable<List> topicListCallable = () -> topicService.queryList(0, SystemConfig.getTopicLimit());

        //团购专区
        Callable<List> grouponListCallable = () -> grouponService.queryList(0, 5);

        Callable<List> floorGoodsListCallable = this::getCategoryList;

        FutureTask<List> bannerTask = new FutureTask<>(bannerListCallable);
        FutureTask<List> channelTask = new FutureTask<>(channelListCallable);
        FutureTask<List> couponListTask = new FutureTask<>(couponListCallable);
        FutureTask<List> newGoodsListTask = new FutureTask<>(newGoodsListCallable);
        FutureTask<List> hotGoodsListTask = new FutureTask<>(hotGoodsListCallable);
        FutureTask<List> brandListTask = new FutureTask<>(brandListCallable);
        FutureTask<List> topicListTask = new FutureTask<>(topicListCallable);
        FutureTask<List> grouponListTask = new FutureTask<>(grouponListCallable);
        FutureTask<List> floorGoodsListTask = new FutureTask<>(floorGoodsListCallable);

        executorService.submit(bannerTask);
        executorService.submit(channelTask);
        executorService.submit(couponListTask);
        executorService.submit(newGoodsListTask);
        executorService.submit(hotGoodsListTask);
        executorService.submit(brandListTask);
        executorService.submit(topicListTask);
        executorService.submit(grouponListTask);
        executorService.submit(floorGoodsListTask);

        Map<String, Object> entity = new HashMap<>();
        try {
            entity.put("banner", bannerTask.get());
            entity.put("channel", channelTask.get());
            entity.put("couponList", couponListTask.get());
            entity.put("newGoodsList", newGoodsListTask.get());
            entity.put("hotGoodsList", hotGoodsListTask.get());
            entity.put("brandList", brandListTask.get());
            entity.put("topicList", topicListTask.get());
            entity.put("grouponList", grouponListTask.get());
            entity.put("floorGoodsList", floorGoodsListTask.get());
            //缓存数据
            HomeCacheManager.loadData(HomeCacheManager.INDEX, entity);
        }
        catch (Exception e) {
            logger.error("首页数据加载失败", e);
        }
//        finally {
//            executorService.shutdown();
//        }
        return ResponseUtil.ok(entity);
    }

    /**
     * 首页优惠券区数据。
     *
     * 历史上登录态走 queryAvailableList，会把已领取的券从结果里剔除，
     * 一旦用户把可领券领完，couponList 就变成空数组，页面只剩一个「优惠券」标题。
     * 现在改为返回全部可领券，并用 claimed 标记已领取的券，由前端置灰展示。
     */
    private List<HomeCouponVo> homeCouponList(Integer userId) {
        List<LeomallCoupon> coupons = couponService.queryList(0, 3);

        Set<Integer> claimedIds = Collections.emptySet();
        if (userId != null) {
            // 不看 couponUser 的状态：已使用/已过期的券同样不应再显示为「可领取」
            claimedIds = couponUserService.queryAllIgnoreStatus(userId).stream()
                    .map(LeomallCouponUser::getCouponId)
                    .collect(Collectors.toSet());
        }

        List<HomeCouponVo> couponVoList = new ArrayList<>(coupons.size());
        for (LeomallCoupon coupon : coupons) {
            HomeCouponVo vo = new HomeCouponVo();
            vo.setId(coupon.getId());
            vo.setName(coupon.getName());
            vo.setDesc(coupon.getDesc());
            vo.setTag(coupon.getTag());
            vo.setDays(coupon.getDays());
            vo.setDiscount(coupon.getDiscount());
            vo.setMin(coupon.getMin());
            vo.setClaimed(claimedIds.contains(coupon.getId()));
            couponVoList.add(vo);
        }
        return couponVoList;
    }

    private List<Map> getCategoryList() {
        List<Map> categoryList = new ArrayList<>();
        List<LeomallCategory> catL1List = categoryService.queryL1WithoutRecommend(0, SystemConfig.getCatlogListLimit());
        for (LeomallCategory catL1 : catL1List) {
            List<LeomallCategory> catL2List = categoryService.queryByPid(catL1.getId());
            List<Integer> l2List = new ArrayList<>();
            for (LeomallCategory catL2 : catL2List) {
                l2List.add(catL2.getId());
            }

            List<LeomallGoods> categoryGoods;
            if (l2List.size() == 0) {
                categoryGoods = new ArrayList<>();
            } else {
                categoryGoods = goodsService.queryByCategory(l2List, 0, SystemConfig.getCatlogMoreLimit());
            }

            Map<String, Object> catGoods = new HashMap<>();
            catGoods.put("id", catL1.getId());
            catGoods.put("name", catL1.getName());
            catGoods.put("goodsList", categoryGoods);
            categoryList.add(catGoods);
        }
        return categoryList;
    }

    /**
     * 商城介绍信息
     * @return 商城介绍信息
     */
    @GetMapping("/about")
    public Object about() {
        Map<String, Object> about = new HashMap<>();
        about.put("name", SystemConfig.getMallName());
        about.put("address", SystemConfig.getMallAddress());
        about.put("phone", SystemConfig.getMallPhone());
        about.put("qq", SystemConfig.getMallQQ());
        about.put("longitude", SystemConfig.getMallLongitude());
        about.put("latitude", SystemConfig.getMallLatitude());
        return ResponseUtil.ok(about);
    }
}