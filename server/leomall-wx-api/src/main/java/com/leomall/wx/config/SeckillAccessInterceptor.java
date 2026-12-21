package com.leomall.wx.config;

import com.leomall.core.ratelimit.FixedWindowRateLimiter;
import com.leomall.core.seckill.SeckillProperties;
import com.leomall.core.util.IpUtil;
import com.leomall.core.util.JacksonUtil;
import com.leomall.core.util.ResponseUtil;
import com.leomall.wx.annotation.support.LoginUserHandlerMethodArgumentResolver;
import com.leomall.wx.service.TokenRevocationService;
import com.leomall.wx.util.WxResponseCode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * 秒杀访问拦截器：访问令牌前置校验 + IP/用户维度固定窗口限流。
 * 注册在 /leomall/wx/seckill/** 上，在进入秒杀业务前先做流量治理。
 * 登录态与 @LoginUser 解析器同源（X-Leomall-Token -> UserTokenManager），不引入 ThreadLocal。
 */
public class SeckillAccessInterceptor implements HandlerInterceptor {
    private static final Log logger = LogFactory.getLog(SeckillAccessInterceptor.class);

    private static final String RATE_LIMIT_IP_KEY = "leomall:ratelimit:seckill:ip:";
    private static final String RATE_LIMIT_USER_KEY = "leomall:ratelimit:seckill:user:";

    private final FixedWindowRateLimiter rateLimiter;
    private final SeckillProperties properties;
    private final TokenRevocationService tokenRevocationService;

    public SeckillAccessInterceptor(FixedWindowRateLimiter rateLimiter, SeckillProperties properties,
                                    TokenRevocationService tokenRevocationService) {
        this.rateLimiter = rateLimiter;
        this.properties = properties;
        this.tokenRevocationService = tokenRevocationService;
    }

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler)
            throws Exception {
        // 1.访问令牌前置校验（B4-3：验签 + 吊销校验，与 @LoginUser 解析器同源）：无有效登录用户直接拒绝
        String token = request.getHeader(LoginUserHandlerMethodArgumentResolver.LOGIN_TOKEN_KEY);
        Integer userId = token == null || token.isEmpty() ? null : tokenRevocationService.resolveUserId(token);
        if (userId == null) {
            writeJson(response, 401, ResponseUtil.unlogin());
            return false;
        }

        SeckillProperties.RateLimit rl = properties.getRateLimit();
        int window = rl.getWindowSeconds();

        // 2.IP 维度限流
        String ip = getClientIp(request);
        if (!rateLimiter.tryAcquire(RATE_LIMIT_IP_KEY + ip, rl.getIpLimit(), window)) {
            logger.warn("秒杀限流触发(IP) ip=" + ip + ", userId=" + userId);
            writeJson(response, 429,
                    ResponseUtil.fail(WxResponseCode.SECKILL_RATE_LIMITED, "操作过于频繁，请稍后再试"));
            return false;
        }

        // 3.用户维度限流
        if (!rateLimiter.tryAcquire(RATE_LIMIT_USER_KEY + userId, rl.getUserLimit(), window)) {
            logger.warn("秒杀限流触发(用户) userId=" + userId);
            writeJson(response, 429,
                    ResponseUtil.fail(WxResponseCode.SECKILL_RATE_LIMITED, "操作过于频繁，请稍后再试"));
            return false;
        }

        return true;
    }

    /** 输出与 ResponseUtil 同构的 JSON，保证前端契约(errno/errmsg)不变 */
    private void writeJson(HttpServletResponse response, int httpStatus, Object body) throws Exception {
        response.setStatus(httpStatus);
        response.setContentType("application/json;charset=UTF-8");
        response.getWriter().write(JacksonUtil.toJson(body));
    }

    /**
     * 解析客户端真实 IP（N5）：委托 IpUtil 的可信代理边界——
     * 仅当直连对端是回环/内网代理时才读取 X-Real-IP / X-Forwarded-For，
     * 后端端口被直接访问时一律使用 TCP 对端地址。
     * 原实现无条件信任 XFF 首段，攻击者伪造 XFF 即可绕过 IP 维度限流。
     */
    private String getClientIp(HttpServletRequest request) {
        return IpUtil.getIpAddr(request);
    }
}