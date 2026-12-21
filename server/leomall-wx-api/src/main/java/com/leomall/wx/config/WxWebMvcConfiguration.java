package com.leomall.wx.config;

import com.leomall.wx.annotation.support.LoginUserHandlerMethodArgumentResolver;
import com.leomall.wx.service.TokenRevocationService;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.method.support.HandlerMethodArgumentResolver;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

import java.util.List;

@Configuration
public class WxWebMvcConfiguration implements WebMvcConfigurer {

    /** B4-3：@LoginUser 解析与秒杀拦截器共用同一吊销校验入口（TokenRevocationService） */
    private final TokenRevocationService tokenRevocationService;

    public WxWebMvcConfiguration(TokenRevocationService tokenRevocationService) {
        this.tokenRevocationService = tokenRevocationService;
    }

    @Override
    public void addArgumentResolvers(List<HandlerMethodArgumentResolver> argumentResolvers) {
        argumentResolvers.add(new LoginUserHandlerMethodArgumentResolver(tokenRevocationService));
    }
}