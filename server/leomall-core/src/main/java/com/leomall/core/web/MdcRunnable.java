package com.leomall.core.web;

import org.slf4j.MDC;

import java.util.Map;

/**
 * 阶段2E-O3：把提交线程的 MDC（traceId 等）带到工作线程。
 *
 * 为什么需要：Servlet 线程的 MDC 在线程池里不会自动传递；
 * 而线程池会复用线程，若不还原，任务 A 的 traceId 会污染任务 B 的日志。
 */
public final class MdcRunnable {

    /** 与 TraceIdFilter 保持一致的 key；显式兜底，避免某些 MDC 适配器 getCopyOfContextMap 返回 null */
    public static final String TRACE_ID_KEY = "traceId";

    private MdcRunnable() {
    }

    public static Runnable wrap(Runnable task) {
        Map<String, String> callerContext = MDC.getCopyOfContextMap();
        String callerTraceId = MDC.get(TRACE_ID_KEY);
        return () -> {
            Map<String, String> previous = MDC.getCopyOfContextMap();
            if (callerContext != null) {
                MDC.setContextMap(callerContext);
            } else {
                MDC.clear();
            }
            // 兜底：即使 getCopyOfContextMap 不可用，traceId 也一定带过去
            if (callerTraceId != null) {
                MDC.put(TRACE_ID_KEY, callerTraceId);
            }
            try {
                task.run();
            } finally {
                if (previous != null) {
                    MDC.setContextMap(previous);
                } else {
                    MDC.clear();
                }
            }
        };
    }
}
