package com.leomall.wx.config;

import com.leomall.core.config.WxProperties;
import jakarta.annotation.PostConstruct;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

/**
 * 2026-12-17 决策：内测演示不收款。启动时把当前支付模式打到日志，
 * 避免把「下单即已支付」的演示模式误当成真实收款对外承诺。
 */
@Component
public class PayMockModeNotice {

    private static final Log logger = LogFactory.getLog(PayMockModeNotice.class);

    @Autowired
    private WxProperties wxProperties;

    @PostConstruct
    public void notice() {
        if (wxProperties.isPayMock()) {
            logger.warn("【内测演示不收款】leomall.wx.pay-mock=true：下单即标记已支付、退款仅本地状态流转，"
                    + "不调用微信支付、不产生真实资金流；不得对外承诺真实交易。"
                    + "接真实支付请设 LEOMALL_PAY_MOCK=false 并配齐商户凭据与 HTTPS 回调域名。");
        } else {
            logger.info("支付模式：真实微信支付（leomall.wx.pay-mock=false）");
        }
    }
}