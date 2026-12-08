package com.leomall.wx.web;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import com.leomall.core.metrics.LeomallMetrics;
import com.leomall.core.util.JacksonUtil;
import com.leomall.core.util.ResponseUtil;
import com.leomall.core.web.TraceIdFilter;
import org.slf4j.MDC;
import com.leomall.db.domain.LeomallAgentMessage;
import com.leomall.db.domain.LeomallAgentRecommendation;
import com.leomall.db.domain.LeomallAgentSession;
import com.leomall.db.domain.LeomallGoods;
import com.leomall.db.service.LeomallAgentMessageService;
import com.leomall.db.service.LeomallAgentRecommendationService;
import com.leomall.db.service.LeomallAgentSessionService;
import com.leomall.db.service.LeomallGoodsService;
import com.leomall.wx.annotation.LoginUser;
import com.leomall.wx.service.AgentChatGuard;
import com.leomall.wx.service.AgentGateway;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.request.async.DeferredResult;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 智能导购（H5 用户端）接口。
 *
 * 链路：H5 带 X-Leomall-Token 提问 → @LoginUser 解析 userId → AgentGateway 注入 buyer_id
 * 转发 Python Agent → 返回的 goods_id 逐条用 LeomallGoodsService 校验在售 →
 * 会话 / 消息 / 推荐写 MySQL → 返回真实商品卡。
 *
 * 前端不能传 buyer_id；所有会话查询都按 userId 隔离，避免越权读取他人对话。
 *
 * 【这个类在全链路里的定位】
 *   Java BFF 是「唯一认识主库」的一层：它既不理解自然语言，也不生成文案，
 *   只做四件事 —— 鉴权、限流、转发、把 Agent 的商品 ID 回主库校验并落库。
 *   这样即使 Python 侧的快照过期或模型编造商品，也不会把下架/不存在的商品推给买家。
 */
@RestController
@RequestMapping("/leomall/wx/agent")
public class WxAgentController {

    private final Log logger = LogFactory.getLog(WxAgentController.class);
    /** 统一的时间格式：所有返回给前端的 addTime 都走这个格式 */
    private static final DateTimeFormatter TIME_FORMAT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    /** 单次提问的最大长度：超长 query 既费 token 也可能是注入尝试，直接截断 */
    private static final int MAX_QUERY_LENGTH = 500;
    /** 历史消息一次最多返回多少条（SQL 层就按此上限查，避免全量加载） */
    private static final int MAX_HISTORY = 100;

    @Autowired
    private AgentGateway agentGateway;          // 调 Python Agent 的 HTTP 网关
    @Autowired
    private AgentChatGuard agentChatGuard;      // 限流 / 日配额 / 并发守卫
    @Autowired
    @Qualifier("agentChatExecutor")             // 必须指定 bean 名，否则容器里可能有多个线程池
    private ThreadPoolExecutor agentChatExecutor; // 导购专用有界线程池（见 AgentAsyncConfig）
    @Value("${leomall.agent.chat.async-timeout-ms:55000}")
    private long chatAsyncTimeoutMs;            // 异步/SSE 超时，默认 55s（略小于网关读超时 45s+ 余量）
    @Autowired
    private LeomallAgentSessionService sessionService;
    @Autowired
    private LeomallAgentMessageService messageService;
    @Autowired
    private LeomallAgentRecommendationService recommendationService;
    @Autowired
    private LeomallGoodsService goodsService;   // 主库商品表：商品卡「是否可展示」的最终裁决者

    /** O2：导购结果指标；一轮只记一次（超时后跑完的任务不重复计 ok） */
    @Autowired
    private LeomallMetrics metrics;

    /**
     * 一轮对话（同步版）：提问 → 推荐 → 落库 → 返回商品卡。
     *
     * 阶段2C（P1-8 异步化）：返回 DeferredResult，阻塞部分（Agent 调用 + 校验落库）
     * 移入独立有界线程池 agentChatExecutor，Tomcat 线程即时释放。
     * HTTP 契约不变（同一 POST、同一 JSON 结构），H5 前端零改动。
     * 快速失败路径：未登录 501 / 参数 401 / 限流 803 / 池满 802 / 异步超时 802。
     *
     * @param userId 由 LoginUserHandlerMethodArgumentResolver 从请求头解析，前端无法伪造
     * @param body   原始 JSON 串（{sessionId, query}）
     */
    @PostMapping("chat")
    public DeferredResult<Object> chat(@LoginUser Integer userId, @RequestBody String body) {
        // 超时时间在建对象时就固定：到点没 setResult 会自动触发 onTimeout
        DeferredResult<Object> result = new DeferredResult<>(chatAsyncTimeoutMs);
        // O4：traceId 必须在请求线程取好，显式带进异步任务（MDC 在异步线程会丢）
        final String traceId = MDC.get(TraceIdFilter.MDC_KEY);
        // O2：一轮只记一次结果（超时与随后跑完的任务会竞争这个开关）
        AtomicBoolean settled = new AtomicBoolean(false);
        if (userId == null) {
            // 501：前端据此提示「重新登录」，而不是弹「服务故障」
            metrics.agentChat("unlogin", 0);
            result.setResult(ResponseUtil.unlogin());
            return result;
        }
        String query = JacksonUtil.parseString(body, "query");
        if (StringUtils.isEmpty(query) || query.trim().isEmpty()) {
            metrics.agentChat("bad_request", 0);
            result.setResult(ResponseUtil.badArgument());
            return result;
        }
        // trim + 截断后固化为 final 变量：后面要进 lambda，Java 要求 effectively final
        final String trimmedQuery = query.trim().length() > MAX_QUERY_LENGTH
                ? query.trim().substring(0, MAX_QUERY_LENGTH) : query.trim();

        // P1-8：每用户限流（约6次/分钟）+ 每日配额（100次）+ 并发上限（2），
        // 防 LLM 成本滥用。在请求线程完成，拒绝时不占用线程池。
        String reject = agentChatGuard.tryAcquire(userId);
        if (reject != null) {
            metrics.agentChat("ratelimited", 0);
            result.setResult(ResponseUtil.fail(803, reject));
            return result;
        }

        final String requestedSessionId = JacksonUtil.parseString(body, "sessionId");
        // 异步超时：任务可能仍在跑（由其 finally 释放守卫）或仍在排队（执行后释放），
        // 这里只负责给客户端一个确定的失败响应；setResult 幂等，后到的任务结果被丢弃。
        result.onTimeout(() -> {
            logger.warn("导购聊天异步超时（" + chatAsyncTimeoutMs + "ms），userId=" + userId);
            if (settled.compareAndSet(false, true)) {
                metrics.agentChat("timeout", 0);
            }
            result.setResult(ResponseUtil.fail(802, "智能助手响应超时，请稍后重试"));
        });

        try {
            agentChatExecutor.execute(() -> {
                try {
                    // 真正的重活：解析会话 → 调 Agent → 校验落库
                    result.setResult(doChat(userId, requestedSessionId, trimmedQuery, settled, traceId));
                } catch (Exception e) {
                    // 兜底异常：给前端一个 502 语义的失败，而不是让 DeferredResult 一直挂着
                    logger.error("导购聊天处理失败，userId=" + userId, e);
                    if (settled.compareAndSet(false, true)) {
                        metrics.agentChat("error", 0);
                    }
                    result.setResult(ResponseUtil.serious());
                } finally {
                    // 无论成功失败都必须释放守卫（并发计数 / inflight key）
                    agentChatGuard.release(userId);
                }
            });
        } catch (RejectedExecutionException rex) {
            // 池满且队列满（AbortPolicy 抛异常）：快速失败，不排队，并立刻归还守卫名额
            agentChatGuard.release(userId);
            if (settled.compareAndSet(false, true)) {
                metrics.agentChat("busy", 0);
            }
            result.setResult(ResponseUtil.fail(802, "智能助手繁忙，请稍后重试"));
        }
        return result;
    }

    /** 聊天重活（在 agentChatExecutor 线程执行）：会话 → Agent → 校验落库 → 商品卡。 */
    private Object doChat(Integer userId, String requestedSessionId, String query, AtomicBoolean settled,
                          String traceId) {
        long metricStarted = System.currentTimeMillis();
        // 先拿会话（不存在/越权就新建），保证 Agent 侧有稳定的 shopping_session_id
        LeomallAgentSession session = resolveSession(userId, requestedSessionId, query);
        long started = System.currentTimeMillis();
        Map<String, Object> reply;
        try {
            reply = agentGateway.chat(session.getSessionId(), userId, query, traceId);
        } catch (Exception e) {
            // Agent 不可用（超时/断路器打开/内部 401）：统一 802，前端可读 errmsg
            logger.error("调用智能导购 Agent 失败", e);
            if (settled.compareAndSet(false, true)) {
                metrics.agentChat("agent_error", System.currentTimeMillis() - metricStarted);
            }
            return ResponseUtil.fail(802, "智能助手暂时不可用，请稍后重试");
        }
        int latencyMs = (int) (System.currentTimeMillis() - started);
        // 落库 + 主库校验 + 组装商品卡，最后包成 ResponseUtil.ok(data)
        Object payload = ResponseUtil.ok(persistTurn(userId, session, query, reply, latencyMs));
        if (settled.compareAndSet(false, true)) {
            metrics.agentChat("ok", System.currentTimeMillis() - metricStarted);
        }
        return payload;
    }

    /**
     * 一轮对话的流式版本（2026-11-25）：SSE 逐 token 推送，done 事件给与 /chat 相同的数据结构。
     *
     * 事件协议（H5 fetch 流消费）：
     *   event: delta  data: {"token": "..."}          —— Agent 原始 token 透传
     *   event: done   data: ResponseUtil.ok(data)      —— 含校验后的商品卡 / sessionId / reply
     *   event: error  data: ResponseUtil.fail(...)     —— 803 限流 / 802 不可用 / 501 未登录等
     *
     * 守卫（限流/配额/并发）、会话隔离、推荐逐条主库校验与 /chat 完全一致。
     * 区别只在于「怎么把结果交回去」：同步版一次性 setResult，这边是边收 token 边 send。
     */
    @PostMapping("chat/stream")
    public SseEmitter chatStream(@LoginUser Integer userId, @RequestBody String body) {
        // SseEmitter 的超时也走同一个配置：到点自动 complete，客户端会收到流结束
        SseEmitter emitter = new SseEmitter(chatAsyncTimeoutMs);
        // O2：与同步版同一套结果标签，超时与迟到任务只记一次
        AtomicBoolean settled = new AtomicBoolean(false);
        // O4：同同步版，请求线程取 traceId 传进异步任务与 Agent
        final String traceId = MDC.get(TraceIdFilter.MDC_KEY);
        if (userId == null) {
            // 未登录：先发一个 error 事件再收尾，前端才能读到 501
            metrics.agentChat("unlogin", 0);
            sendEvent(emitter, "error", JacksonUtil.toJson(ResponseUtil.unlogin()));
            emitter.complete();
            return emitter;
        }
        String query = JacksonUtil.parseString(body, "query");
        if (StringUtils.isEmpty(query) || query.trim().isEmpty()) {
            metrics.agentChat("bad_request", 0);
            sendEvent(emitter, "error", JacksonUtil.toJson(ResponseUtil.badArgument()));
            emitter.complete();
            return emitter;
        }
        final String trimmedQuery = query.trim().length() > MAX_QUERY_LENGTH
                ? query.trim().substring(0, MAX_QUERY_LENGTH) : query.trim();

        // 守卫同样在请求线程完成：被限流时连线程池都不进
        String reject = agentChatGuard.tryAcquire(userId);
        if (reject != null) {
            metrics.agentChat("ratelimited", 0);
            sendEvent(emitter, "error", JacksonUtil.toJson(ResponseUtil.fail(803, reject)));
            emitter.complete();
            return emitter;
        }
        final String requestedSessionId = JacksonUtil.parseString(body, "sessionId");
        emitter.onTimeout(() -> {
            // 超时只是关掉这条 SSE；线程池里的任务仍会跑完并落库（见 persistTurn）
            logger.warn("导购流式聊天超时（" + chatAsyncTimeoutMs + "ms），userId=" + userId);
            if (settled.compareAndSet(false, true)) {
                metrics.agentChat("timeout", 0);
            }
            emitter.complete();
        });

        try {
            agentChatExecutor.execute(() -> {
                long metricStarted = System.currentTimeMillis();
                try {
                    LeomallAgentSession session = resolveSession(userId, requestedSessionId, trimmedQuery);
                    long started = System.currentTimeMillis();
                    // chatStream 的第三个参数是「收到一个 token 就回调一次」的消费者
                    Map<String, Object> reply = agentGateway.chatStream(
                            session.getSessionId(), userId, trimmedQuery,
                            deltaJson -> {
                                try {
                                    // 原样透传 Python 侧 {"token":"..."} 的 JSON 串，Java 不做解析
                                    emitter.send(SseEmitter.event().name("delta")
                                            .data(deltaJson, MediaType.APPLICATION_JSON));
                                } catch (IOException | IllegalStateException e) {
                                    // 买家端已断开：中止上游读取，不计熔断
                                    // （抛自定义异常让 AgentGateway 停止读 socket，否则会白跑完整轮）
                                    throw new AgentGateway.ClientDisconnectedException(e);
                                }
                            }, traceId);
                    int latencyMs = (int) (System.currentTimeMillis() - started);
                    // 流结束后才做「主库校验 + 落库 + 组装卡片」，保证 done 里的数据是最终版本
                    Map<String, Object> data = persistTurn(userId, session, trimmedQuery, reply, latencyMs);
                    sendEvent(emitter, "done", JacksonUtil.toJson(ResponseUtil.ok(data)));
                    if (settled.compareAndSet(false, true)) {
                        metrics.agentChat("ok", System.currentTimeMillis() - metricStarted);
                    }
                    emitter.complete();
                } catch (AgentGateway.ClientDisconnectedException cde) {
                    // 客户端主动断开：只 complete，不写 error，也不触发熔断计数
                    logger.info("导购流式聊天客户端断开，userId=" + userId);
                    if (settled.compareAndSet(false, true)) {
                        metrics.agentChat("client_disconnect", 0);
                    }
                    emitter.complete();
                } catch (Exception e) {
                    // 其它异常：发 error 事件后正常收尾，绝不让连接裸挂到超时
                    logger.error("导购流式聊天处理失败，userId=" + userId, e);
                    if (settled.compareAndSet(false, true)) {
                        metrics.agentChat("agent_error", System.currentTimeMillis() - metricStarted);
                    }
                    sendEvent(emitter, "error",
                            JacksonUtil.toJson(ResponseUtil.fail(802, "智能助手暂时不可用，请稍后重试")));
                    emitter.complete();
                } finally {
                    agentChatGuard.release(userId);
                }
            });
        } catch (RejectedExecutionException rex) {
            // 池满：立即 802，与同步版语义一致
            agentChatGuard.release(userId);
            if (settled.compareAndSet(false, true)) {
                metrics.agentChat("busy", 0);
            }
            sendEvent(emitter, "error", JacksonUtil.toJson(ResponseUtil.fail(802, "智能助手繁忙，请稍后重试")));
            emitter.complete();
        }
        return emitter;
    }

    /**
     * 发一个 SSE 事件并吞掉 IO 异常。
     * SSE 是「尽力而为」的通道：客户端断开时 send 必然抛异常，
     * 这里不向上抛，避免异常穿透到业务逻辑里干扰落库。
     */
    private static void sendEvent(SseEmitter emitter, String name, String json) {
        try {
            emitter.send(SseEmitter.event().name(name).data(json, MediaType.APPLICATION_JSON));
        } catch (IOException | IllegalStateException e) {
            // 客户端已断开或 emitter 已收尾：忽略
        }
    }

    /** 会话解析（/chat 与 /chat/stream 共用）：越权/失效会话号一律开新会话，不报 506。 */
    private LeomallAgentSession resolveSession(Integer userId, String requestedSessionId, String query) {
        LeomallAgentSession session = null;
        if (!StringUtils.isEmpty(requestedSessionId)) {
            // 会话必须属于当前登录用户，避免越权读取他人对话
            session = sessionService.findBySessionIdAndUser(requestedSessionId, userId);
        }
        if (session == null) {
            // 浏览器可能残留已失效或属于其他登录账号的会话号。
            // 不沿用、也不报 506，直接为当前用户开启新会话，避免前端反复提示"无操作权限"。
            // sessionId 格式 lt-{userId}-{16位随机}：带 userId 前缀便于排查，随机段保证唯一
            String sessionId = "lt-" + userId + "-" + UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            session = new LeomallAgentSession();
            session.setUserId(userId);
            session.setSessionId(sessionId);
            session.setTitle(truncate(query, 120)); // 首句提问即会话标题
            session.setTurnCount(0);
            session.setLastQuery("");
            session.setStatus(0);                    // 0=正常，1=已清空
            session.setModel("");
            sessionService.add(session);
        }
        return session;
    }

    /**
     * 一轮对话的落库与商品卡构建（/chat 与 /chat/stream 共用），返回 data 部分。
     *
     * 这是整条链路里唯一「认识主库」的环节，按顺序做 5 件事：
     *   1) 写用户消息
     *   2) 写助手消息（finalText 截断 2000 字，避免超长文本撑爆行）
     *   3) 逐条回主库校验 goods_id（在售 + 未删除），最多 4 条
     *   4) 写推荐快照（名称/图片/价格/分数/位次）
     *   5) 更新会话摘要（turnCount+1 / lastQuery / model）
     */
    private Map<String, Object> persistTurn(Integer userId, LeomallAgentSession session, String query,
                                            Map<String, Object> reply, int latencyMs) {
        String sessionId = session.getSessionId();

        // ---- 1) 用户消息 ----
        LeomallAgentMessage userMessage = new LeomallAgentMessage();
        userMessage.setSessionId(sessionId);
        userMessage.setUserId(userId);
        userMessage.setRole("user");
        userMessage.setContent(query);
        userMessage.setModel("");        // 用户消息不涉及模型
        userMessage.setLatencyMs(0);     // 也不计耗时
        userMessage.setDegraded(false);
        messageService.add(userMessage);

        // ---- 2) Agent 回复 ----
        String model = str(reply.get("model"));                       // 例如 "local-fallback" 或具体模型名
        boolean degraded = Boolean.TRUE.equals(reply.get("degraded")); // 是否降级（无 LLM 密钥时 true）
        LeomallAgentMessage assistantMessage = new LeomallAgentMessage();
        assistantMessage.setSessionId(sessionId);
        assistantMessage.setUserId(userId);
        assistantMessage.setRole("assistant");
        // 落库内容截断 2000 字：MySQL 列长度保护，也避免历史接口返回超大 JSON
        assistantMessage.setContent(truncate(str(reply.get("finalText")), 2000));
        assistantMessage.setModel(truncate(model, 60));
        assistantMessage.setLatencyMs(latencyMs);
        assistantMessage.setDegraded(degraded);
        messageService.add(assistantMessage);
        // insert 后 MyBatis 会把自增主键回填到实体（selectKey LAST_INSERT_ID），
        // 下面 recommendation 表要靠这个 messageId 关联
        Integer messageId = assistantMessage.getId();

        // ---- 3) 推荐商品：一律用主库校验，防止 Agent 幻觉 / 下架商品 / 快照价格滞后 ----
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> rawItems =
                (List<Map<String, Object>>) reply.getOrDefault("recommendations", new ArrayList<Map<String, Object>>());
        List<Map<String, Object>> cards = new ArrayList<>();
        int rank = 0; // 位次只在「通过校验」后才 +1，保证卡片 rank 连续、不跳号
        for (Map<String, Object> raw : rawItems) {
            // 产品决策 2026-11-25：推荐上限 4（第 4 道钳制，前面工具/Python/网关各有一道）
            if (rank >= 4) {
                break;
            }
            Object idValue = raw.get("goodsId");
            // JSON 反序列化后数字可能是 Integer/Long/Double，统一按 Number 取 int
            Integer goodsId = idValue instanceof Number ? ((Number) idValue).intValue() : null;
            if (goodsId == null || goodsId <= 0) {
                continue; // 脏数据直接跳过
            }
            LeomallGoods goods = goodsService.findById(goodsId);
            // 三个条件缺一不可：存在、在售、未删除。任一不满足则该卡被静默丢弃（不影响文字回复）
            if (goods == null || !Boolean.TRUE.equals(goods.getIsOnSale())
                    || Boolean.TRUE.equals(goods.getDeleted())) {
                continue;
            }
            rank++;
            // ---- 4) 推荐快照：价格/图片一律取主库值，而不是 Agent 快照里的旧值 ----
            LeomallAgentRecommendation record = new LeomallAgentRecommendation();
            record.setMessageId(messageId);
            record.setSessionId(sessionId);
            record.setUserId(userId);
            record.setGoodsId(goodsId);
            record.setGoodsName(truncate(goods.getName(), 120));
            record.setGoodsPic(truncate(goods.getPicUrl(), 250));
            record.setRetailPrice(goods.getRetailPrice());
            record.setScore(BigDecimal.valueOf(doubleValue(raw.get("score")))); // 召回分数，用于效果分析
            record.setSortRank(rank);
            record.setClicked(false); // 点击埋点初始为 false，/click 接口置 true
            recommendationService.add(record);

            // 返回给前端的卡片：字段名与 H5 的 recItem() 一一对应
            Map<String, Object> card = new HashMap<>();
            card.put("recommendationId", record.getId()); // 前端埋点用的主键，Java 侧新生成
            card.put("goodsId", goodsId);
            card.put("name", goods.getName());
            card.put("brief", goods.getBrief());
            card.put("picUrl", goods.getPicUrl());
            card.put("retailPrice", goods.getRetailPrice());
            card.put("counterPrice", goods.getCounterPrice());
            card.put("score", doubleValue(raw.get("score")));
            card.put("rank", rank);
            cards.add(card);
        }

        // ---- 5) 更新会话摘要 ----
        // 只 new 一个 patch 对象、只 set 要改的字段：updateById 依赖 MyBatis 的「非空字段更新」
        LeomallAgentSession patch = new LeomallAgentSession();
        patch.setId(session.getId());
        patch.setTurnCount((session.getTurnCount() == null ? 0 : session.getTurnCount()) + 1);
        patch.setLastQuery(truncate(query, 250));
        patch.setModel(truncate(model, 60));
        sessionService.updateById(patch);

        // ---- 组装 done / chat 共用的 data ----
        Map<String, Object> data = new HashMap<>();
        data.put("sessionId", sessionId);
        data.put("messageId", messageId);
        data.put("reply", assistantMessage.getContent()); // 已截断的最终文本
        data.put("recommendations", cards);               // 已校验的商品卡
        data.put("latencyMs", latencyMs);
        data.put("model", model);
        data.put("degraded", degraded);
        data.put("addTime", formatTime(assistantMessage.getAddTime()));
        return data;
    }

    /** 当前用户的会话列表（按 userId 隔离），供 H5 历史侧栏使用。 */
    @GetMapping("sessions")
    public Object sessions(@LoginUser Integer userId) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        List<Map<String, Object>> list = new ArrayList<>();
        for (LeomallAgentSession s : sessionService.queryByUid(userId)) {
            Map<String, Object> item = new HashMap<>();
            item.put("id", s.getId());
            item.put("sessionId", s.getSessionId());
            item.put("title", s.getTitle());
            item.put("turnCount", s.getTurnCount());
            item.put("lastQuery", s.getLastQuery());
            item.put("status", s.getStatus());
            item.put("addTime", formatTime(s.getAddTime()));
            list.add(item);
        }
        return ResponseUtil.ok(list);
    }

    /** 单个会话的逐轮消息与推荐商品（H5 切会话/进入面板时恢复上下文）。 */
    @GetMapping("history")
    public Object history(@LoginUser Integer userId, String sessionId) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        if (StringUtils.isEmpty(sessionId)) {
            return ResponseUtil.badArgument();
        }
        // 这里必须按 (sessionId, userId) 双条件查：否则拿到别人的 sessionId 就能读别人的对话
        LeomallAgentSession session = sessionService.findBySessionIdAndUser(sessionId, userId);
        if (session == null) {
            return ResponseUtil.unauthz(); // 506：前端据此清本地 sessionId 并自动开新会话
        }
        Map<String, Object> sessionMap = new HashMap<>();
        sessionMap.put("id", session.getId());
        sessionMap.put("sessionId", session.getSessionId());
        sessionMap.put("title", session.getTitle());
        sessionMap.put("turnCount", session.getTurnCount());
        sessionMap.put("addTime", formatTime(session.getAddTime()));

        List<Map<String, Object>> messages = new ArrayList<>();
        // P3-6：SQL 层只取最近 MAX_HISTORY 条（升序返回），不再全量加载后截断
        List<LeomallAgentMessage> rows = messageService.queryRecentBySessionId(sessionId, MAX_HISTORY);
        for (LeomallAgentMessage m : rows) {
            Map<String, Object> item = new HashMap<>();
            item.put("id", m.getId());
            item.put("role", m.getRole());
            item.put("content", m.getContent());
            item.put("model", m.getModel());
            item.put("latencyMs", m.getLatencyMs());
            item.put("degraded", m.getDegraded());
            item.put("addTime", formatTime(m.getAddTime()));
            // 每条助手消息再查一次推荐快照（按 messageId 关联，见 cardsByMessageId）
            item.put("recommendations", cardsByMessageId(m.getId()));
            messages.add(item);
        }
        Map<String, Object> data = new HashMap<>();
        data.put("session", sessionMap);
        data.put("messages", messages);
        return ResponseUtil.ok(data);
    }

    /** 用户点「新会话」：只标记旧会话结束（status=1），不删除记录（管理端保留全量会话）。 */
    @PostMapping("clear")
    public Object clear(@LoginUser Integer userId, @RequestBody String body) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        String sessionId = JacksonUtil.parseString(body, "sessionId");
        if (!StringUtils.isEmpty(sessionId)) {
            LeomallAgentSession session = sessionService.findBySessionIdAndUser(sessionId, userId);
            if (session != null) {
                LeomallAgentSession patch = new LeomallAgentSession();
                patch.setId(session.getId());
                patch.setStatus(1);
                sessionService.updateById(patch);
            }
        }
        // 即使 sessionId 为空/不存在也返回成功：前端「新会话」不应被后端状态卡住
        return ResponseUtil.ok();
    }

    /** 商品卡点击埋点，用于管理端推荐效果统计（clicked=1 后不再重复更新）。 */
    @PostMapping("click")
    public Object click(@LoginUser Integer userId, @RequestBody String body) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        Integer recommendationId = JacksonUtil.parseInteger(body, "recommendationId");
        if (recommendationId == null) {
            return ResponseUtil.badArgument();
        }
        // 带上 userId 一起更新：只允许标记自己的推荐记录
        recommendationService.markClicked(recommendationId, userId);
        return ResponseUtil.ok();
    }

    // ---- helpers ----

    /**
     * 按 messageId 取推荐快照并转成前端卡片结构。
     * 注意历史卡片没有 counterPrice（快照表未存划线价），置 null 由前端兜底。
     */
    private List<Map<String, Object>> cardsByMessageId(Integer messageId) {
        List<Map<String, Object>> cards = new ArrayList<>();
        if (messageId == null) {
            return cards;
        }
        for (LeomallAgentRecommendation r : recommendationService.queryByMessageId(messageId)) {
            Map<String, Object> card = new HashMap<>();
            card.put("recommendationId", r.getId());
            card.put("goodsId", r.getGoodsId());
            card.put("name", r.getGoodsName());
            card.put("brief", "");
            card.put("picUrl", r.getGoodsPic());
            card.put("retailPrice", r.getRetailPrice());
            card.put("counterPrice", null);
            card.put("score", r.getScore());
            card.put("rank", r.getSortRank());
            card.put("clicked", r.getClicked());
            card.put("addTime", formatTime(r.getAddTime()));
            cards.add(card);
        }
        return cards;
    }

    // 小工具：null 安全的格式化/取值/截断，避免业务代码里到处写三目表达式
    private static String formatTime(LocalDateTime time) {
        return time == null ? "" : time.format(TIME_FORMAT);
    }

    private static String str(Object value) {
        return value == null ? "" : String.valueOf(value);
    }

    private static double doubleValue(Object value) {
        return value instanceof Number ? ((Number) value).doubleValue() : 0d;
    }

    private static String truncate(String value, int max) {
        if (value == null) {
            return "";
        }
        return value.length() <= max ? value : value.substring(0, max);
    }
}
