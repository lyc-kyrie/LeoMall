package com.leomall.wx.config;

import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

import jakarta.annotation.PostConstruct;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.stereotype.Component;

import com.leomall.core.config.WxProperties;

/**
 * A1：真实支付配置守门（fail-fast，仿 JwtSecretInitializer 的拒启模式）。
 *
 * <p>pay-mock=false（真实收款模式）时，启动即校验商户凭据与回调地址：
 * 商户号/API 密钥不得为演示默认值、退款证书必须存在、回调必须 HTTPS 且非回环。
 * 任一不满足直接拒绝启动——杜绝「带着演示凭据上线真实收款」的配置事故。
 *
 * <p>本地开发/演示/压测请显式设置 LEOMALL_PAY_MOCK=true（compose 默认已为 true）。
 */
@Component
public class PayConfigValidator {

    private static final Log logger = LogFactory.getLog(PayConfigValidator.class);

    private final WxProperties wxProperties;

    public PayConfigValidator(WxProperties wxProperties) {
        this.wxProperties = wxProperties;
    }

    @PostConstruct
    public void validate() {
        if (wxProperties.isPayMock()) {
            logger.warn("支付处于演示模式(pay-mock=true)：下单即支付成功，payId 记 MOCK- 前缀，无真实资金流");
            return;
        }

        List<String> problems = new ArrayList<>();

        if (isBlankOrDemo(wxProperties.getMchId(), "111111")) {
            problems.add("leomall.wx.mch-id 未配置或仍为演示值 111111（env: LEOMALL_WX_MCH_ID）");
        }
        if (isBlankOrDemo(wxProperties.getMchKey(), "xxxxxx")) {
            problems.add("leomall.wx.mch-key 未配置或仍为演示值 xxxxxx（env: LEOMALL_WX_MCH_KEY）");
        }
        if (isBlank(wxProperties.getAppId())) {
            problems.add("leomall.wx.app-id 未配置（env: LEOMALL_WX_APP_ID）");
        }
        if (isBlank(wxProperties.getKeyPath()) || !Files.isRegularFile(Path.of(wxProperties.getKeyPath()))) {
            problems.add("leomall.wx.key-path 退款证书不存在: " + wxProperties.getKeyPath()
                    + "（env: LEOMALL_WX_KEY_PATH，真实退款闭环必需）");
        }

        String notifyUrl = wxProperties.getNotifyUrl();
        if (isBlank(notifyUrl) || !notifyUrl.startsWith("https://")) {
            problems.add("leomall.wx.notify-url 必须为 https:// 公网回调地址，当前: " + notifyUrl);
        } else {
            try {
                String host = URI.create(notifyUrl).getHost();
                if (host == null || "localhost".equalsIgnoreCase(host)
                        || "127.0.0.1".equals(host) || "::1".equals(host) || "0:0:0:0:0:0:0:1".equals(host)) {
                    problems.add("leomall.wx.notify-url 不能指向回环地址（微信服务器无法回调）: " + notifyUrl);
                }
            } catch (IllegalArgumentException e) {
                problems.add("leomall.wx.notify-url 不是合法 URL: " + notifyUrl);
            }
        }

        if (!problems.isEmpty()) {
            throw new IllegalStateException("真实支付模式(pay-mock=false)配置校验失败，拒绝启动：\n  - "
                    + String.join("\n  - ", problems)
                    + "\n本地开发/演示请设置 LEOMALL_PAY_MOCK=true");
        }
        logger.info("真实支付配置校验通过（商户号/密钥/退款证书/HTTPS 回调）");
    }

    private static boolean isBlank(String value) {
        return value == null || value.trim().isEmpty();
    }

    private static boolean isBlankOrDemo(String value, String demoDefault) {
        return isBlank(value) || demoDefault.equals(value.trim());
    }
}