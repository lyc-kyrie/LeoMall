package com.leomall.wx.config;

import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import com.leomall.core.web.MdcThreadPoolExecutor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * 阶段2C（审计 P1-8 异步化）：导购聊天专用有界线程池。
 *
 * chat 的阻塞部分（Agent HTTP 调用最长 45s + 主库校验/落库）全部移入本池，
 * Controller 返回 DeferredResult，Tomcat 工作线程即时释放——慢 chat 不再
 * 占用 Servlet 线程，普通接口（下单/首页）不受导购流量影响。
 *
 * 有界队列 + AbortPolicy：池满且队列满时立即拒绝（Controller 转 802 快速失败），
 * 而不是无界堆积拖垮内存。与既有多层闸门叠加：
 * 每用户并发 2 / 每分钟 6 / 日 100（AgentChatGuard）→ 本池 16+64 → AgentGateway 在途 20。
 *
 * 【为什么用 JDK 原生 ThreadPoolExecutor 而不是 @Async】
 *   - 需要显式 AbortPolicy（拒绝时要拿到异常去回 802），@Async 的默认拒绝语义不好控；
 *   - 需要可配置的核心线程数与队列容量，且能被 Controller 直接注入调用。
 */
@Configuration
public class AgentAsyncConfig {

    /**
     * 导购专用线程池。
     *
     * @param threads       核心=最大线程数（16），避免扩容抖动
     * @param queueCapacity 有界队列（64），拒绝策略 AbortPolicy
     * @Bean 的 destroyMethod="shutdown"：容器关闭时平滑停池，不丢在跑的任务
     */
    @Bean(name = "agentChatExecutor", destroyMethod = "shutdown")
    public ThreadPoolExecutor agentChatExecutor(
            @Value("${leomall.agent.chat.threads:16}") int threads,
            @Value("${leomall.agent.chat.queue-capacity:64}") int queueCapacity) {
        // 自定义线程工厂：线程名带序号（jstack 里一眼能认出来），设为 daemon 不阻塞 JVM 退出
        ThreadFactory factory = new ThreadFactory() {
            private final AtomicInteger seq = new AtomicInteger();

            @Override
            public Thread newThread(Runnable r) {
                Thread t = new Thread(r, "agent-chat-" + seq.incrementAndGet());
                t.setDaemon(true);
                return t;
            }
        };
        ThreadPoolExecutor executor = new MdcThreadPoolExecutor(
                threads, threads,               // 固定大小：核心=最大
                60L, TimeUnit.SECONDS,          // 空闲回收时间（配合下面的 allowCoreThreadTimeOut）
                new ArrayBlockingQueue<>(queueCapacity), // 有界队列，防无界堆积
                factory,
                new ThreadPoolExecutor.AbortPolicy());   // 满了直接抛 RejectedExecutionException
        // 允许核心线程也超时回收：低峰期把线程还给系统
        executor.allowCoreThreadTimeOut(true);
        return executor;
    }
}
