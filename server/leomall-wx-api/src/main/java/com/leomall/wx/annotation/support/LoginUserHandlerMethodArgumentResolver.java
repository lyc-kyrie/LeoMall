package com.leomall.wx.annotation.support;

import com.leomall.wx.annotation.LoginUser;
import com.leomall.wx.service.TokenRevocationService;
import org.springframework.core.MethodParameter;
import org.springframework.web.bind.support.WebDataBinderFactory;
import org.springframework.web.context.request.NativeWebRequest;
import org.springframework.web.method.support.HandlerMethodArgumentResolver;
import org.springframework.web.method.support.ModelAndViewContainer;


/**
 * 把控制器方法上的 `@LoginUser Integer userId` 解析成真实用户 ID。
 *
 * 在全链路里的位置：WxAgentController 的每个接口都靠它拿 userId，
 * 因此「H5 带 X-Leomall-Token → JWT 验签 → userId」这一步就发生在这里。
 * 解析不到（没带 token / token 无效）时返回 null，控制器再转成 501。
 *
 * 关键点：前端只能通过请求头表达身份，userId 永远由服务端算出来，
 * 这样 AgentGateway 注入的 buyer_id 才不可伪造。
 */
public class LoginUserHandlerMethodArgumentResolver implements HandlerMethodArgumentResolver {
    /** 与 H5（utils/request.js、api/agent.js）约定的认证头名，三处必须保持一致 */
    public static final String LOGIN_TOKEN_KEY = "X-Leomall-Token";

    private final TokenRevocationService tokenRevocationService;

    public LoginUserHandlerMethodArgumentResolver(TokenRevocationService tokenRevocationService) {
        this.tokenRevocationService = tokenRevocationService;
    }

    /**
     * 只有「参数类型是 Integer」且「标了 @LoginUser」才由本解析器处理，
     * 其它参数继续交给 Spring 默认的解析器（如 @RequestBody）。
     */
    @Override
    public boolean supportsParameter(MethodParameter parameter) {
        return parameter.getParameterType().isAssignableFrom(Integer.class) && parameter.hasParameterAnnotation(LoginUser.class);
    }

    /**
     * 解析过程：取请求头 → 空则返回 null → 交给 TokenRevocationService 验签、校验吊销并取 userId。
     * 签名不合法/过期/已吊销都会返回 null（不抛异常），所以控制器只需判断 null。
     */
    @Override
    public Object resolveArgument(MethodParameter parameter, ModelAndViewContainer container,
                                  NativeWebRequest request, WebDataBinderFactory factory) throws Exception {

//        return new Integer(1); // 本地调试时曾用来跳过登录，生产必须注释掉
        String token = request.getHeader(LOGIN_TOKEN_KEY);
        if (token == null || token.isEmpty()) {
            return null; // 未登录：控制器统一回 501
        }

        return tokenRevocationService.resolveUserId(token);
    }
}
