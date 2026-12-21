package com.leomall.wx.regression;

import java.math.BigDecimal;
import java.sql.PreparedStatement;
import java.sql.Statement;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

import com.leomall.test.AbstractIntegrationTest;
import com.leomall.wx.service.WxOrderService;
import com.leomall.wx.web.WxCouponController;

/**
 * T4 资损回归基类：在 {@link AbstractIntegrationTest}（Testcontainers MySQL + 真实建表脚本）
 * 之上补齐 wx 模块启动所需的最小配置，并提供 JdbcTemplate 造数工具。
 *
 * <p>约定：
 * <ul>
 *   <li>pay-mock=true：下单即支付，便于构造订单；需要未支付订单的用例自行 SQL 回置状态；</li>
 *   <li>seckill/redis 关闭：回归聚焦下单/领券/回调主链路，秒杀链路由 jmeter 场景覆盖；</li>
 *   <li>商户凭据为测试值：仅供 payNotify 验签构造，PayConfigValidator 在 mock 模式跳过校验；</li>
 *   <li>造数一律走 JdbcTemplate 显式列插入，不依赖演示数据，用例间以自增 ID 隔离。</li>
 * </ul>
 */
public abstract class AbstractWxRegressionTest extends AbstractIntegrationTest {

    /** 与下方 wx 测试商户配置一致，供 payNotify 报文构造使用 */
    protected static final String TEST_APP_ID = "wx_regression_appid";
    protected static final String TEST_MCH_ID = "1900000109";
    protected static final String TEST_MCH_KEY = "regressiontestmchkey0123456789abcdef"; //gitleaks:allow 测试夹具

    @DynamicPropertySource
    static void wxRegressionProperties(DynamicPropertyRegistry registry) {
        registry.add("leomall.jwt-secret", () -> "regression-test-jwt-secret-0123456789abcdef"); //gitleaks:allow 测试夹具
        registry.add("leomall.wx.pay-mock", () -> "true");
        registry.add("leomall.wx.app-id", () -> TEST_APP_ID);
        registry.add("leomall.wx.mch-id", () -> TEST_MCH_ID);
        registry.add("leomall.wx.mch-key", () -> TEST_MCH_KEY);
        registry.add("leomall.wx.notify-url", () -> "https://regression.example.com/leomall/wx/order/pay-notify");
        registry.add("leomall.seckill.enabled", () -> "false");
        registry.add("leomall.redis.enabled", () -> "false");
        registry.add("leomall.agent.internal-token", () -> "regression-internal-token"); //gitleaks:allow 测试夹具
        // 避免在模块工作目录落下 storage/ 运行目录
        registry.add("leomall.storage.local.storagePath",
                () -> System.getProperty("java.io.tmpdir") + "/leomall-regression-storage");
    }

    @Autowired
    protected JdbcTemplate jdbc;
    @Autowired
    protected WxOrderService orderService;
    @Autowired
    protected WxCouponController couponController;

    /** 显式列插入并返回自增主键（KeyHolder 取键，不依赖连接级 LAST_INSERT_ID） */
    protected int insert(String sql, Object... args) {
        KeyHolder keyHolder = new GeneratedKeyHolder();
        jdbc.update(connection -> {
            PreparedStatement ps = connection.prepareStatement(sql, Statement.RETURN_GENERATED_KEYS);
            for (int i = 0; i < args.length; i++) {
                ps.setObject(i + 1, args[i]);
            }
            return ps;
        }, keyHolder);
        return keyHolder.getKey().intValue();
    }

    /** 造一个上架商品 + 单规格货品，返回货品 ID（goodsId 使用户数据隔离） */
    protected int[] goodsWithProduct(String sn, BigDecimal price, int stock) {
        int goodsId = insert("INSERT INTO leomall_goods "
                + "(goods_sn,name,category_id,is_on_sale,retail_price,counter_price,add_time,update_time,deleted) "
                + "VALUES (?,?,0,1,?,?,NOW(),NOW(),0)", sn, "回归商品-" + sn, price, price);
        int productId = insert("INSERT INTO leomall_goods_product "
                + "(goods_id,specifications,price,number,add_time,update_time,deleted) "
                + "VALUES (?, '[\"标准\"]', ?, ?, NOW(), NOW(), 0)", goodsId, price, stock);
        return new int[]{goodsId, productId};
    }

    /** 给用户造一条勾选购物车（数量 1），返回购物车 ID */
    protected int cartFor(int userId, int goodsId, int productId, BigDecimal price) {
        return insert("INSERT INTO leomall_cart "
                + "(user_id,goods_id,goods_sn,goods_name,product_id,price,number,specifications,checked,add_time,update_time,deleted) "
                + "VALUES (?,?,?,?,?,?,1,'[\"标准\"]',1,NOW(),NOW(),0)",
                userId, goodsId, "SN-" + goodsId, "回归商品", productId, price);
    }

    /** 给用户造一个默认收货地址，返回地址 ID */
    protected int addressFor(int userId) {
        return insert("INSERT INTO leomall_address "
                + "(name,user_id,province,city,county,address_detail,tel,is_default,add_time,update_time,deleted) "
                + "VALUES (?,?,?,?,?,?,?,1,NOW(),NOW(),0)",
                "回归用户", userId, "江苏省", "徐州市", "鼓楼区", "回归路 1 号", "13800000000");
    }

    /**
     * 造一张通用满减券（领取型、按领取时间有效 days 天、全商品可用）。
     *
     * @param total    发行量（0=不限）
     * @param limit    每人限领（0=不限）
     * @param discount 优惠金额
     * @param min      最低消费
     */
    protected int coupon(int total, int limit, BigDecimal discount, BigDecimal min) {
        return insert("INSERT INTO leomall_coupon "
                + "(name,total,discount,min,`limit`,type,status,goods_type,goods_value,time_type,days,add_time,update_time,deleted) "
                + "VALUES (?,?,?,?,?,0,0,0,'[]',0,30,NOW(),NOW(),0)",
                "回归券-" + System.nanoTime(), total, discount, min, limit);
    }

    /** 直接给用户发一张券记录（可用状态），返回 userCouponId */
    protected int couponUser(int userId, int couponId) {
        return insert("INSERT INTO leomall_coupon_user "
                + "(user_id,coupon_id,status,start_time,end_time,add_time,update_time,deleted) "
                + "VALUES (?,?,0,NOW(),DATE_ADD(NOW(),INTERVAL 30 DAY),NOW(),NOW(),0)", userId, couponId);
    }

    /** 下单请求体（cartId=0 表示全部勾选购物车商品） */
    protected String submitBody(int addressId, int couponId, int userCouponId) {
        return submitBody(addressId, couponId, userCouponId, "");
    }

    /**
     * 带留言的下单请求体。同一用户 10 秒内相同 body 会命中防重提交 SETNX（errno 721），
     * 需要在短时间内对同一用户多次下单的用例（券复用、回调幂等）用不同 message 区分请求体，
     * 以隔离防重层、触达真正要回归的券校验/支付链路。
     */
    protected String submitBody(int addressId, int couponId, int userCouponId, String message) {
        return "{\"cartId\":0,\"addressId\":" + addressId
                + ",\"couponId\":" + couponId + ",\"userCouponId\":" + userCouponId
                + ",\"grouponRulesId\":0,\"grouponLinkId\":0,\"message\":\"" + message + "\"}";
    }

    /** 从 ResponseUtil 同构 Map 中取 errno */
    @SuppressWarnings("unchecked")
    protected int errnoOf(Object response) {
        return ((java.util.Map<String, Object>) response).get("errno") instanceof Integer i ? i : -1;
    }

    /** 取响应 data 中的 orderId */
    @SuppressWarnings("unchecked")
    protected int orderIdOf(Object response) {
        Object data = ((java.util.Map<String, Object>) response).get("data");
        return ((java.util.Map<String, Object>) data).get("orderId") instanceof Integer i ? i : -1;
    }
}