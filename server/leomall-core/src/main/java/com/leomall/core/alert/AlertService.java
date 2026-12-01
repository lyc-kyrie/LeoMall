package com.leomall.core.alert;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * 告警服务：以 [ALERT] 前缀输出结构化告警日志，便于日志系统关键字采集与监控规则匹配。
 * 是否启用由 leomall.alert.enabled 控制（默认开启）。
 */
@Component
public class AlertService {
    private static final Log logger = LogFactory.getLog(AlertService.class);

    public static final String LEVEL_WARN = "WARN";
    public static final String LEVEL_ERROR = "ERROR";
    public static final String LEVEL_CRITICAL = "CRITICAL";

    @Value("${leomall.alert.enabled:true}")
    private boolean enabled;

    public void alert(String level, String message) {
        if (!enabled) {
            return;
        }
        logger.error("[ALERT][" + level + "] " + message);
        // 预留外部通知扩展点(钉钉/企业微信/短信/webhook)，接入时在此发起调用，不影响主流程
    }
}