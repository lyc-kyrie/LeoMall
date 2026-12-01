package com.leomall.wx.config;

import com.leomall.core.ratelimit.FixedWindowRateLimiter;
import com.leomall.core.seckill.SeckillProperties;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * 秒杀 MVC 装配：仅在 leomall.seckill.enabled=true 时注册秒杀访问拦截器。
 * 与现有 WxWebMvcConfiguration(参数解析器)互不影响。
 */
@Configuration
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillWebMvcConfiguration implements WebMvcConfigurer {

    private final FixedWindowRateLimiter rateLimiter;
    private final SeckillProperties properties;

    public SeckillWebMvcConfiguration(FixedWindowRateLimiter rateLimiter, SeckillProperties properties) {
        this.rateLimiter = rateLimiter;
        this.properties = properties;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        // 仅拦截交易类接口；list/info 为展示接口，允许未登录浏览
        registry.addInterceptor(new SeckillAccessInterceptor(rateLimiter, properties))
                .addPathPatterns("/leomall/wx/seckill/claim/**", "/leomall/wx/seckill/result");
    }
}