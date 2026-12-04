package com.leomall.admin.security;

import com.leomall.admin.util.AdminResponseCode;
import com.leomall.core.util.JacksonUtil;
import com.leomall.core.util.ResponseUtil;
import com.leomall.db.domain.LeomallAdmin;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.servlet.http.HttpSession;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;

/**
 * P0-3 服务端强制：初始弱口令未改时，除白名单外一律拒绝。
 *
 * 之前只在前端路由守卫里跳转，开一个新窗口（共享 Cookie、独立 sessionStorage）
 * 就能绕过，等于「提示」而非「强制」。这里把拦截下沉到服务端：
 * 只要会话标记为 true，业务接口统一返回 errno=608，前端据此提示去改密。
 *
 * 运行位置：在 Security 过滤器链之后、Controller 之前，
 * 因此能拿到已认证的 SecurityContext；白名单路径由 AdminWebConfig 配置。
 */
@Component
public class AdminPasswordChangeRequiredInterceptor implements HandlerInterceptor {

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) throws Exception {
        // 只拦 Controller 方法，放行静态资源/错误页等
        if (!(handler instanceof HandlerMethod)) {
            return true;
        }

        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null
                || !authentication.isAuthenticated()
                || authentication instanceof AnonymousAuthenticationToken) {
            // 未登录交给 SecurityConfig 走 501，不在这里处理
            return true;
        }

        Object principal = authentication.getPrincipal();
        if (!(principal instanceof LeomallAdmin)) {
            return true;
        }
        LeomallAdmin admin = (LeomallAdmin) principal;

        boolean mustChangePassword = resolveMustChangePassword(request, admin);
        if (!mustChangePassword) {
            return true;
        }

        response.setContentType("application/json;charset=UTF-8");
        response.getWriter().write(JacksonUtil.toJson(
                ResponseUtil.fail(AdminResponseCode.ADMIN_PASSWORD_CHANGE_REQUIRED,
                        "当前账号仍在使用初始密码，请先修改密码后再使用管理端")));
        return false;
    }

    /**
     * 优先读会话标记（登录时写入、改密成功时清除）；
     * 兼容升级前已存在的会话：标记缺失时按密码哈希补算一次并写回。
     */
    private boolean resolveMustChangePassword(HttpServletRequest request, LeomallAdmin admin) {
        HttpSession session = request.getSession(false);
        Object cached = session == null ? null : session.getAttribute(AdminPasswordPolicy.SESSION_KEY);
        if (cached instanceof Boolean) {
            return (Boolean) cached;
        }
        boolean mustChangePassword = AdminPasswordPolicy.isInitialPassword(admin.getPassword());
        if (session != null) {
            session.setAttribute(AdminPasswordPolicy.SESSION_KEY, mustChangePassword);
        }
        return mustChangePassword;
    }
}
