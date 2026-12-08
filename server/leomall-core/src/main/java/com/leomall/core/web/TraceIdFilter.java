package com.leomall.core.web;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.MDC;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 阶段2E-O3：给每个请求一个可贯穿日志的 traceId。
 *
 * 取值优先级：
 * 1. 上游传了合法的 W3C traceparent（网关/Agent/其他服务），复用其中的 trace-id，
 *    这样一次跨服务调用在日志里是同一个 id；
 * 2. 否则本地生成 32 位十六进制（与 W3C trace-id 同长度，便于统一展示）。
 *
 * 写入 MDC 的 key 固定为 traceId，logback 的 dev/prod 模板都用 %X{traceId} 输出。
 * 响应头 X-Trace-Id 回给前端/排障人员，报错截图即可定位日志。
 *
 * 注意：OncePerRequestFilter 默认不处理 ASYNC 派发，所以 DeferredResult/SSE 的
 * 异步线程需要 AgentAsyncConfig 的 TaskDecorator 复制 MDC（见该类注释）。
 */
@Component
@Order(Ordered.HIGHEST_PRECEDENCE)
public class TraceIdFilter extends OncePerRequestFilter {

    public static final String MDC_KEY = "traceId";
    public static final String RESPONSE_HEADER = "X-Trace-Id";

    /** W3C traceparent: 00-<32 hex trace-id>-<16 hex span-id>-<flags> */
    private static final Pattern TRACEPARENT =
            Pattern.compile("^00-([0-9a-fA-F]{32})-([0-9a-fA-F]{16})-([0-9a-fA-F]{2})$");

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response,
                                    FilterChain filterChain) throws ServletException, IOException {
        String traceId = resolveTraceId(request.getHeader("traceparent"));
        MDC.put(MDC_KEY, traceId);
        response.setHeader(RESPONSE_HEADER, traceId);
        try {
            filterChain.doFilter(request, response);
        } finally {
            // 线程复用：必须清理，否则下一个请求会串到上一个 traceId
            MDC.remove(MDC_KEY);
        }
    }

    private String resolveTraceId(String traceparent) {
        if (traceparent != null) {
            Matcher matcher = TRACEPARENT.matcher(traceparent.trim());
            if (matcher.matches()) {
                // 全 0 的 trace-id 按 W3C 规范视为非法，退回本地生成
                String traceId = matcher.group(1).toLowerCase();
                if (!"00000000000000000000000000000000".equals(traceId)) {
                    return traceId;
                }
            }
        }
        return UUID.randomUUID().toString().replace("-", "");
    }
}
