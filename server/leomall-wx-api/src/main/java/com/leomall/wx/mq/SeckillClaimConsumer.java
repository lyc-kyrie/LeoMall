package com.leomall.wx.mq;

import com.leomall.core.mq.KafkaTopicConfig;
import com.leomall.core.seckill.SeckillRedisOperator;
import com.leomall.core.util.JacksonUtil;
import com.leomall.wx.service.SeckillClaimService;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

/**
 * 秒杀领券消费者：手动 ACK + 业务幂等创建领券记录。
 * 消费失败抛异常，由 DefaultErrorHandler 指数退避重试，耗尽后投递 DLT。
 * claim_id 唯一索引冲突(DuplicateKeyException)视为幂等成功：
 * 落库事务已回滚(库存未重复扣减)，确认流水后 ACK。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillClaimConsumer {
    private static final Log logger = LogFactory.getLog(SeckillClaimConsumer.class);

    private final SeckillClaimService seckillClaimService;
    private final SeckillRedisOperator seckillRedisOperator;

    public SeckillClaimConsumer(SeckillClaimService seckillClaimService,
                                SeckillRedisOperator seckillRedisOperator) {
        this.seckillClaimService = seckillClaimService;
        this.seckillRedisOperator = seckillRedisOperator;
    }

    @KafkaListener(
            topics = KafkaTopicConfig.SECKILL_CLAIM_TOPIC,
            groupId = "leomall-seckill-claim-group",
            concurrency = "3")
    public void onMessage(ConsumerRecord<String, String> record, Acknowledgment ack) {
        String value = record.value();
        SeckillClaimMessage message = JacksonUtil.toBean(value, SeckillClaimMessage.class);
        if (message == null || message.getClaimId() == 0) {
            // 不可恢复的解析错误(毒丸)：直接 ACK 丢弃，避免阻塞分区
            logger.error("秒杀消息解析失败，丢弃 partition=" + record.partition()
                    + ", offset=" + record.offset() + ", value=" + value);
            ack.acknowledge();
            return;
        }

        try {
            // 业务处理(幂等)：失败抛异常 -> 重试 -> DLT
            seckillClaimService.createClaim(message);
        } catch (DuplicateKeyException e) {
            // 并发穿透查重(原消息与对账重投竞态)：唯一索引兜底生效，按幂等成功处理
            logger.warn("claim_id 唯一索引冲突，按幂等成功处理 claimId=" + message.getClaimId());
            try {
                seckillRedisOperator.markConfirmed(message.getCouponId(), message.getClaimId());
            } catch (Exception ex) {
                logger.error("流水确认失败(交由对账补偿) claimId=" + message.getClaimId(), ex);
            }
        }
        // 处理成功后再手动确认，保证不丢消息
        ack.acknowledge();
    }
}