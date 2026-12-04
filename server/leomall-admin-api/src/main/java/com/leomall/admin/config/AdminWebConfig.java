package com.leomall.admin.config;

import com.leomall.admin.security.AdminPasswordChangeRequiredInterceptor;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * P0-3：注册「初始弱口令未修改」拦截器。
 *
 * 白名单原则：只放行「登录 → 取用户信息 → 改密 → 登出」这条最小闭环，
 * 以及 Security 未认证时重定向的 401/403 端点；其余 /leomall/admin/** 全部拒绝。
 * 这样新开窗口、换标签页、直接刷接口都无法绕过强制改密。
 */
@Configuration
public class AdminWebConfig implements WebMvcConfigurer {

    private final AdminPasswordChangeRequiredInterceptor passwordChangeRequiredInterceptor;

    public AdminWebConfig(AdminPasswordChangeRequiredInterceptor passwordChangeRequiredInterceptor) {
        this.passwordChangeRequiredInterceptor = passwordChangeRequiredInterceptor;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(passwordChangeRequiredInterceptor)
                .addPathPatterns("/leomall/admin/**")
                .excludePathPatterns(
                        "/leomall/admin/auth/kaptcha",
                        "/leomall/admin/auth/login",
                        "/leomall/admin/auth/info",
                        "/leomall/admin/auth/logout",
                        "/leomall/admin/auth/401",
                        "/leomall/admin/auth/403",
                        "/leomall/admin/profile/password",
                        "/leomall/admin/index/**");
    }
}
