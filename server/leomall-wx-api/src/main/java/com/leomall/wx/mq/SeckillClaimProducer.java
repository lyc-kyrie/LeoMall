package com.leomall.wx.mq;

import com.leomall.core.mq.KafkaTopicConfig;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.util.JacksonUtil;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Component;

/**
 * 秒杀领券消息生产者。
 * 生产端幂等发送/失败重试由 spring.kafka.producer 配置承担
 * （enable.idempotence=true + acks=all + retries）；
 * 最终投递失败时在此触发 Redis 库存与限领计数回滚。
 * spring-kafka 3.x：send 返回 CompletableFuture（替代 2.x 的 ListenableFuture 回调）。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillClaimProducer {
    private static final Log logger = LogFactory.getLog(SeckillClaimProducer.class);

    private final KafkaTemplate<String, String> kafkaTemplate;
    private final SeckillRedisOperator seckillRedisOperator;

    public SeckillClaimProducer(KafkaTemplate<String, String> kafkaTemplate,
                                SeckillRedisOperator seckillRedisOperator) {
        this.kafkaTemplate = kafkaTemplate;
        this.seckillRedisOperator = seckillRedisOperator;
    }

    /** key=claimId 保证同一凭据落入同一分区(有序) */
    public void send(SeckillClaimMessage message) {
        String json = JacksonUtil.toJson(message);
        kafkaTemplate.send(KafkaTopicConfig.SECKILL_CLAIM_TOPIC,
                        String.valueOf(message.getClaimId()), json)
                .whenComplete((result, ex) -> {
                    if (ex != null) {
                        // 投递失败：幂等回滚，恢复库存与限领计数，避免超卖/资格占用
                        logger.error("秒杀消息投递失败，触发回滚 claimId=" + message.getClaimId()
                                + ", couponId=" + message.getCouponId()
                                + ", userId=" + message.getUserId(), ex);
                        seckillRedisOperator.rollback(message.getCouponId(),
                                message.getUserId(), message.getClaimId());
                    }
                });
    }
}