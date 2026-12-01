package com.leomall.wx.mq;

import com.leomall.core.alert.AlertService;
import com.leomall.core.mq.KafkaTopicConfig;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.util.JacksonUtil;
import com.leomall.db.domain.LeomallReconciliationLog;
import com.leomall.db.service.LeomallReconciliationLogService;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

/**
 * 秒杀领券死信(DLT)消费者：消息重试耗尽后的兜底收敛。
 * 职责：幂等回滚(恢复库存 + 限领计数 -1 + 流水置 ROLLED_BACK) -> 写对账日志 -> 告警。
 * DLT 必须收敛：内部吞掉所有异常并始终 ACK，避免死信再进死信造成无限循环。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillClaimDltConsumer {
    private static final Log logger = LogFactory.getLog(SeckillClaimDltConsumer.class);

    private final SeckillRedisOperator seckillRedisOperator;
    private final LeomallReconciliationLogService reconciliationLogService;
    private final AlertService alertService;

    public SeckillClaimDltConsumer(SeckillRedisOperator seckillRedisOperator,
                                   LeomallReconciliationLogService reconciliationLogService,
                                   AlertService alertService) {
        this.seckillRedisOperator = seckillRedisOperator;
        this.reconciliationLogService = reconciliationLogService;
        this.alertService = alertService;
    }

    @KafkaListener(
            topics = KafkaTopicConfig.SECKILL_CLAIM_DLT,
            groupId = "leomall-seckill-claim-dlt-group")
    public void onDlt(ConsumerRecord<String, String> record, Acknowledgment ack) {
        String value = record.value();
        logger.warn("收到秒杀死信消息 partition=" + record.partition()
                + ", offset=" + record.offset() + ", value=" + value);
        try {
            SeckillClaimMessage message = JacksonUtil.toBean(value, SeckillClaimMessage.class);
            if (message != null && message.getClaimId() != 0) {
                Integer couponId = message.getCouponId();
                Integer userId = message.getUserId();
                Long claimId = message.getClaimId();

                // 1.幂等回滚
                long rolled = seckillRedisOperator.rollback(couponId, userId, claimId);

                // 2.写对账/失败日志(可追溯)
                reconciliationLogService.add(couponId, claimId, userId,
                        SeckillRedisOperator.FLOW_ROLLED_BACK, LeomallReconciliationLog.DB_MISSING,
                        LeomallReconciliationLog.DIFF_REDIS_ONLY, LeomallReconciliationLog.ACTION_ROLLBACK,
                        0, "DLT消费重试耗尽触发幂等回滚, rollbackResult=" + rolled);

                // 3.告警
                alertService.alert(AlertService.LEVEL_CRITICAL,
                        "秒杀领券进入DLT并已回滚 claimId=" + claimId + ", couponId=" + couponId
                                + ", userId=" + userId + ", rollback=" + rolled);
            }
        } catch (Exception e) {
            // DLT 处理失败不再抛出，仅记录，避免死信无限循环
            logger.error("DLT消息处理失败 value=" + value, e);
        } finally {
            // 无论成败都确认，防止死信堆积阻塞
            ack.acknowledge();
        }
    }
}