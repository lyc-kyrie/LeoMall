package com.leomall.wx.service;

import java.time.Duration;
import java.time.LocalDate;

import org.springframework.stereotype.Component;

import com.leomall.core.state.StateStore;

/**
 * P1-8 / 阶段1：智能导购聊天的每用户流量守卫。
 *
 * 每分钟 ≤6 次（固定窗口）+ 每日 100 次配额 + 每用户并发在途 ≤2，
 * 防 LLM 成本滥用与长请求占满 Tomcat 线程。
 * StateStore 支撑：Redis 启用后限额跨实例共享（多实例下同一用户
 * 无法通过轮询实例翻倍配额）；未启用时降级为进程内计数。
 *
 * 说明：固定窗口在相邻窗口边界处置最多可能出现 2 倍瞬时突发，
 * 属可接受的保守限流；并发计数带 TTL 自愈，实例崩溃不会永久泄漏。
 *
 * 【为什么放在 Controller 而不是网关】守卫在请求线程里同步完成，
 * 被拒绝的请求根本不进 agentChatExecutor，也就不占线程池 —— 这是「先限流、后异步」的顺序价值。
 */
@Component
public class AgentChatGuard {

    private static final int RATE_LIMIT_PER_MINUTE = 6;   // 每分钟 6 次（固定窗口）
    private static final int DAILY_LIMIT = 100;           // 每日 100 次（按自然日）
    private static final int MAX_CONCURRENT_PER_USER = 2; // 单用户同时在途 2 条

    private final StateStore state;

    public AgentChatGuard(StateStore state) {
        this.state = state;
    }

    /** 日配额 key：带 epochDay，跨天自然切换计数（不需要定时清理） */
    private static String dailyKey(Integer userId, long epochDay) {
        return "leomall:agent:chat:daily:" + userId + ":" + epochDay;
    }

    /** 并发在途 key：值为当前在途数，带 TTL 防崩溃后永久占用 */
    private static String inflightKey(Integer userId) {
        return "leomall:agent:chat:inflight:" + userId;
    }

    /**
     * 尝试获取一次聊天许可。
     *
     * 顺序有讲究：先查日配额（最便宜的读）→ 再自增分钟窗口（会被拒）→
     * 最后才动并发计数（要成对 release，失败必须回滚）。
     *
     * @return null 表示放行（调用方结束后必须 release）；否则返回拒绝原因
     */
    public String tryAcquire(Integer userId) {
        // ---- 闸 1：日配额（只读，超了直接拒绝）----
        long today = LocalDate.now().toEpochDay();
        String dailyUsed = state.get(dailyKey(userId, today));
        if (dailyUsed != null && Long.parseLong(dailyUsed) >= DAILY_LIMIT) {
            return "今日智能导购次数已用完，请明天再来";
        }

        // ---- 闸 2：分钟窗口 ----
        // 用「毫秒 / 60000」当下标，全实例同一分钟落在同一个 key（固定窗口，不是滑动窗口）
        long minuteBucket = System.currentTimeMillis() / 60_000L;
        long minuteCount = state.increment(
                "leomall:agent:chat:rate:" + userId + ":" + minuteBucket, Duration.ofMinutes(2));
        if (minuteCount > RATE_LIMIT_PER_MINUTE) {
            // 注意：这里不回滚分钟计数（本来就是「多用了一次」的语义），只是拒绝本次
            return "提问过于频繁，请稍后再试";
        }

        // ---- 闸 3：单用户并发 ----
        // TTL 随每次获取刷新：请求最长 60s，180s 兜底自愈崩溃泄漏
        long running = state.increment(inflightKey(userId), Duration.ofSeconds(180));
        if (running > MAX_CONCURRENT_PER_USER) {
            // 关键回滚：本次其实没拿到名额，要把刚自增的那一下减回去
            state.decrement(inflightKey(userId));
            return "上一个问题还在处理中，请稍候";
        }

        // 三项都过了才算「用掉一次」：日配额在这里 +1（TTL 48h，只为跨天不丢）
        state.increment(dailyKey(userId, today), Duration.ofHours(48));
        return null;
    }

    /** 释放并发在途计数（无论成功失败都要调用） */
    public void release(Integer userId) {
        state.decrement(inflightKey(userId));
    }
}
