package com.leomall.wx.task;

import com.leomall.core.state.StateStore;
import com.leomall.wx.service.SeckillReconciliationService;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Duration;

/**
 * 数据一致性对账定时任务：「Redis 预扣 -> Kafka 异步落库」链路的最终一致性兜底。
 * 多实例防重：StateStore 分布式锁包裹，同一时刻仅一个实例执行
 * （锁 TTL 25s 略小于任务间隔 30s；hm-dianping 为单实例无此保护，LeoMall 必须加）。
 */
@Component
@ConditionalOnProperty(name = "leomall.seckill.enabled", havingValue = "true")
public class SeckillReconciliationTask {
    private static final Log logger = LogFactory.getLog(SeckillReconciliationTask.class);

    private static final String LOCK_KEY = "leomall:lock:seckill:reconcile";

    private final SeckillReconciliationService reconciliationService;
    private final StateStore stateStore;

    public SeckillReconciliationTask(SeckillReconciliationService reconciliationService,
                                     StateStore stateStore) {
        this.reconciliationService = reconciliationService;
        this.stateStore = stateStore;
    }

    @Scheduled(fixedDelayString = "${leomall.reconcile.fixed-delay:30000}")
    public void run() {
        String token = stateStore.tryLock(LOCK_KEY, Duration.ofSeconds(25));
        if (token == null) {
            // 其他实例正在对账
            return;
        }
        long start = System.currentTimeMillis();
        try {
            reconciliationService.reconcile();
        } catch (Exception e) {
            logger.error("对账任务执行异常", e);
        } finally {
            stateStore.unlock(LOCK_KEY, token);
        }
        logger.debug("对账任务完成 cost=" + (System.currentTimeMillis() - start) + "ms");
    }
}