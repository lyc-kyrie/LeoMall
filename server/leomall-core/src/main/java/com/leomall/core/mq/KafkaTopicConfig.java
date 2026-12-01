package com.leomall.core.mq;

import org.apache.kafka.clients.admin.NewTopic;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.config.TopicBuilder;

/**
 * 秒杀 Kafka Topic 声明（leomall.seckill.enabled=true 时装配，KafkaAdmin 启动自动创建）。
 * 单节点 Broker 副本因子 1；生产多 Broker 时应调整为 3 副本 + min.insync.replicas=2。
 * 死信 topic 命名为 <原topic>.DLT，由 DeadLetterPublishingRecoverer 使用。
 */
@Configuration
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class KafkaTopicConfig {

    /** 秒杀领券异步落库 topic */
    public static final String SECKILL_CLAIM_TOPIC = "leomall-seckill-claim";
    /** 秒杀领券死信 topic */
    public static final String SECKILL_CLAIM_DLT = SECKILL_CLAIM_TOPIC + ".DLT";

    @Bean
    public NewTopic seckillClaimTopic() {
        return TopicBuilder.name(SECKILL_CLAIM_TOPIC).partitions(3).replicas(1).build();
    }

    @Bean
    public NewTopic seckillClaimDltTopic() {
        return TopicBuilder.name(SECKILL_CLAIM_DLT).partitions(1).replicas(1).build();
    }
}