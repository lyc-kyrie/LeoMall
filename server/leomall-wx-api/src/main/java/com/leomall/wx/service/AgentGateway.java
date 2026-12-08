package com.leomall.wx.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import com.leomall.core.metrics.LeomallMetrics;
import com.leomall.core.util.JacksonUtil;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.function.Consumer;

/**
 * 调用外部 Python Agent 服务的 BFF 网关。
 *
 * 项目当前没有任何 HTTP 客户端依赖（无 RestTemplate / OkHttp / WebFlux），
 * 这里用 JDK 8 原生 HttpURLConnection，避免引入与 Servlet 栈冲突的依赖。
 * 服务只监听 127.0.0.1，且用 X-Internal-Token 做服务间鉴权。
 *
 * 安全约定：buyer_id 由本类从 @LoginUser 解析出的 userId 注入，
 * 绝不接受前端传入，避免用户伪造他人身份。
 *
 * 【本类承担的 5 件事，读代码时按这个顺序看】
 *   1) 限流之外的「韧性」：Semaphore 在途上限 + 熔断（防止 Python 挂了把 Java 线程池拖死）
 *   2) 协议转换：Java camelCase 世界 → Python snake_case 世界（buildBody / normalizeReply）
 *   3) 两种调用姿势：同步 postJson 与流式逐行解析 SSE（chatStream）
 *   4) 错误归类：客户端断开（ClientDisconnectedException）不计熔断
 *   5) 返回值规范化：把 Python 的 JSON 统一成控制器/前端能直接用的 Map
 */
@Component
public class AgentGateway {

    private final Log logger = LogFactory.getLog(AgentGateway.class);
    private static final ObjectMapper MAPPER = new ObjectMapper();

    /** Python Agent 地址，默认本机 8000（只监听回环，见 application-wx.yml 的 leomall.agent.*） */
    @Value("${leomall.agent.base-url:http://127.0.0.1:8000}")
    private String baseUrl;

    /** 服务间令牌，必须与 agent/.env 的 INTERNAL_API_TOKEN 一致，否则 Python 侧返回 401 */
    @Value("${leomall.agent.internal-token:}")
    private String internalToken;

    @Value("${leomall.agent.connect-timeout-ms:3000}")
    private int connectTimeoutMs;

    /** 读超时 60s：要覆盖 Agent 完整一轮（LLM 生成 + 工具召回），比连接超时宽松得多 */
    @Value("${leomall.agent.read-timeout-ms:60000}")
    private int readTimeoutMs;

    // P1-8 / 阶段1：全局在途上限（本实例线程保护，保持进程内）+ 熔断状态共享。
    // 熔断计数/开路标志走 StateStore：Redis 启用后任一实例触发熔断，
    // 所有实例同时快速失败，避免故障期间继续向 Agent 压请求。
    private static final int MAX_INFLIGHT = 20;           // 同时在途的 Agent 调用上限
    private static final int BREAKER_FAILURE_THRESHOLD = 5; // 60s 内失败 5 次即开路
    private static final String BREAKER_FAIL_KEY = "leomall:agent:breaker:fail"; // 失败计数（TTL 60s 滑动）
    private static final String BREAKER_OPEN_KEY = "leomall:agent:breaker:open"; // 开路标志（TTL 30s）
    private final java.util.concurrent.Semaphore inflight = new java.util.concurrent.Semaphore(MAX_INFLIGHT);

    @org.springframework.beans.factory.annotation.Autowired
    private com.leomall.core.state.StateStore stateStore; // 无 Redis 时退化为进程内 Map

    /** O2：熔断拒绝计数（只记「开路期间的快速失败」，不含真实调用失败） */
    @org.springframework.beans.factory.annotation.Autowired
    private LeomallMetrics metrics;

    /** 返回已规范化的回复：sessionId / finalText / recommendations / model / degraded / recallStrategy。 */
    public Map<String, Object> chat(String sessionId, Integer userId, String rawQuery, String traceId) throws IOException {
        // 1) 先检查熔断 + 抢在途名额（抢不到直接抛，不发请求）
        ensureAvailable();
        try {
            // 2) 同步 POST /commerce/intents，拿到完整 JSON
            String response = postJson("/commerce/intents", buildBody(sessionId, userId, rawQuery), traceId);
            // 3) snake_case → camelCase，并校验返回体形状
            Map<String, Object> result = normalizeReply(MAPPER.readTree(response), sessionId, response);
            // 4) 成功即清零失败计数（半开恢复：只要成功一次就认为服务已恢复）
            stateStore.delete(BREAKER_FAIL_KEY);
            return result;
        } catch (IOException | RuntimeException e) {
            // 5) 失败计数，达到阈值后开路 30s
            recordFailure();
            throw e;
        } finally {
            // 6) 无论成败都归还名额，否则 Semaphore 会被耗尽
            inflight.release();
        }
    }

    /**
     * SSE 流式调用（2026-11-25）：delta 事件把原始 JSON 串（{"token": "..."}）逐段回调 onDelta，
     * final 事件给出与 {@link #chat} 相同结构的规范化结果。
     * 买家端断开（onDelta 抛 {@link ClientDisconnectedException}）不计入熔断。
     *
     * 这里手写了一个极简 SSE 解析器（正好对应 H5 侧 api/agent.js 的 parseSseFrame）：
     *   「空行」结束一帧；event: 记事件名；data: 累积负载（多行 data 直接拼接）。
     */
    public Map<String, Object> chatStream(String sessionId, Integer userId, String rawQuery,
                                          Consumer<String> onDelta, String traceId) throws IOException {
        ensureAvailable();
        HttpURLConnection conn = null;
        try {
            // Accept: text/event-stream —— Python 侧据此走流式分支
            conn = openPost("/commerce/intents/stream", buildBody(sessionId, userId, rawQuery), "text/event-stream", traceId);
            int code = conn.getResponseCode();
            if (code < 200 || code >= 300) {
                // 非 2xx（如内部 token 错 → 401）：把错误体一起抛出来，方便定位
                throw new IOException("Agent 服务 HTTP " + code + "：" + abbreviate(readAll(conn.getErrorStream())));
            }
            Map<String, Object> result = null;   // final 事件的规范化结果
            String streamError = null;           // error 事件的原始负载
            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                String eventName = "";
                StringBuilder data = new StringBuilder();
                while ((line = reader.readLine()) != null) {
                    if (line.isEmpty()) {
                        // 空行 = 一帧结束，按事件名分发
                        if (data.length() > 0) {
                            String payload = data.toString();
                            if ("delta".equals(eventName)) {
                                // 原样把 {"token":"..."} 交给控制器去 send，Java 不解析，省一次序列化
                                onDelta.accept(payload);
                            } else if ("final".equals(eventName)) {
                                result = normalizeReply(MAPPER.readTree(payload), sessionId, payload);
                            } else if ("error".equals(eventName)) {
                                streamError = payload; // 先记下，读完再抛（避免半路中断丢信息）
                            }
                        }
                        eventName = "";
                        data.setLength(0);
                    } else if (line.startsWith("event:")) {
                        eventName = line.substring(6).trim(); // 'event:' 6 个字符
                    } else if (line.startsWith("data:")) {
                        data.append(line.substring(5).trim()); // 'data:' 5 个字符
                    }
                    // 以 ':' 开头的注释/心跳行不做处理，直接忽略
                }
            }
            if (streamError != null) {
                throw new IOException("Agent 流式处理失败：" + abbreviate(streamError));
            }
            if (result == null) {
                // 流正常结束但没有 final：协议不完整，视为失败
                throw new IOException("Agent 流未返回最终结果");
            }
            stateStore.delete(BREAKER_FAIL_KEY);
            return result;
        } catch (ClientDisconnectedException e) {
            // 买家端断开不是网关故障：不计熔断，直接上抛由控制器收尾
            throw e;
        } catch (IOException | RuntimeException e) {
            recordFailure();
            throw e;
        } finally {
            // 释放名额 + 断开连接（HttpURLConnection 复用连接池，必须显式 disconnect）
            inflight.release();
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    /** 买家端 SSE 连接已断开（控制器 send 失败时抛出），用于熔断豁免。 */
    public static class ClientDisconnectedException extends RuntimeException {
        public ClientDisconnectedException(Throwable cause) {
            super(cause);
        }
    }

    /**
     * 调用前的两道闸：
     *   1) 熔断是否开路（开源 ⇒ 快速失败，连请求都不发）
     *   2) 在途名额 Semaphore.tryAcquire（非阻塞，抢不到立即失败，不堆积线程）
     */
    private void ensureAvailable() throws IOException {
        if (stateStore.get(BREAKER_OPEN_KEY) != null) {
            metrics.agentCircuitOpen();
            throw new IOException("Agent 服务熔断中，暂时不可用");
        }
        if (!inflight.tryAcquire()) {
            throw new IOException("Agent 服务繁忙，请稍后重试");
        }
    }

    /**
     * 记录一次失败并在 60s 窗口内累计；达到阈值就开路 30s 并清零计数。
     * 采用「固定窗口 + 冷启动自动恢复」的极简熔断：30s 后 open 键自然过期，
     * 下一个请求会放行（半开），成功则清零、失败则重新计数。
     */
    private void recordFailure() {
        if (stateStore.increment(BREAKER_FAIL_KEY, java.time.Duration.ofSeconds(60))
                >= BREAKER_FAILURE_THRESHOLD) {
            stateStore.set(BREAKER_OPEN_KEY, "1", java.time.Duration.ofSeconds(30));
            stateStore.delete(BREAKER_FAIL_KEY);
            logger.warn("Agent 连续失败达到阈值，熔断 30 秒");
        }
    }

    /**
     * 组装请求体（Java → Python 的字段映射）。
     * 注意 buyer_id 来自服务端解析出的 userId，前端传什么都不会被采信。
     */
    private String buildBody(String sessionId, Integer userId, String rawQuery) {
        Map<String, Object> body = new HashMap<>();
        body.put("shopping_session_id", sessionId); // Python 侧的主键，等于 Java 的 sessionId
        body.put("buyer_id", String.valueOf(userId));
        body.put("locale", "zh-CN");
        body.put("currency", "CNY");
        body.put("raw_query", rawQuery);
        return JacksonUtil.toJson(body);
    }

    /**
     * 响应规范化：snake_case → camelCase。
     * shopping_session_id→sessionId、final_text→finalText、pic_url→picUrl、retail_price→retailPrice…
     * 这样控制器和前端不必感知 Python 的命名风格；同时在这里把「错误体」识别出来提前抛。
     */
    private Map<String, Object> normalizeReply(JsonNode root, String sessionId, String rawForError)
            throws IOException {
        if (root == null || !root.isObject()) {
            throw new IOException("Agent 服务返回格式异常：" + abbreviate(rawForError));
        }
        // FastAPI 的 HTTPException 会返回 {"detail": "..."}；没有 final_text 就认定是错误体
        if (root.hasNonNull("detail") && !root.has("final_text")) {
            throw new IOException("Agent 服务拒绝请求：" + root.get("detail").asText());
        }
        Map<String, Object> result = new HashMap<>();
        result.put("sessionId", text(root, "shopping_session_id", sessionId)); // 缺省沿用入参 sessionId
        result.put("finalText", text(root, "final_text", ""));
        result.put("model", text(root, "model", ""));
        result.put("degraded", root.path("degraded").asBoolean(false));
        result.put("recallStrategy", text(root, "recall_strategy", ""));
        result.put("recommendations", parseRecommendations(root.path("recommendations")));
        return result;
    }

    /** 把 Python 的推荐数组逐项转成 camelCase；顺带做字段校验与上限截断。 */
    private List<Map<String, Object>> parseRecommendations(JsonNode array) {
        List<Map<String, Object>> items = new ArrayList<>();
        if (array == null || !array.isArray()) {
            return items;
        }
        for (JsonNode node : array) {
            // 产品决策 2026-11-25：推荐上限 4（Python 侧已截断，此处双保险）
            if (items.size() >= 4) {
                break;
            }
            int goodsId = node.path("goods_id").asInt(0);
            if (goodsId <= 0) {
                continue; // 没有合法 goods_id 的项直接丢弃（控制器还要再回主库查一次）
            }
            Map<String, Object> item = new HashMap<>();
            item.put("goodsId", goodsId);
            // rank 缺省时按当前顺序补 1-based 位次；score 缺省 0
            item.put("rank", node.path("rank").asInt(items.size() + 1));
            item.put("score", node.path("score").asDouble(0));
            item.put("name", text(node, "name", ""));
            item.put("brief", text(node, "brief", ""));
            item.put("picUrl", text(node, "pic_url", ""));
            item.put("retailPrice", node.path("retail_price").asDouble(0));
            item.put("counterPrice", node.path("counter_price").asDouble(0));
            item.put("categoryName", text(node, "category_name", ""));
            items.add(item);
        }
        return items;
    }

    /** 同步 POST：读完整响应体，非 2xx 抛 IOException（错误体一并带上，便于排查）。 */
    private String postJson(String path, String json, String traceId) throws IOException {
        HttpURLConnection conn = null;
        try {
            conn = openPost(path, json, "application/json", traceId);
            int code = conn.getResponseCode();
            // 2xx 读 inputStream，否则读 errorStream（HttpURLConnection 的固定用法）
            InputStream stream = code >= 200 && code < 300 ? conn.getInputStream() : conn.getErrorStream();
            String payload = readAll(stream);
            if (code < 200 || code >= 300) {
                throw new IOException("Agent 服务 HTTP " + code + "：" + abbreviate(payload));
            }
            return payload;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    /** 建立 POST 连接并写出请求体（不读响应）；流式路径需要保持连接逐行读 SSE。 */
    private HttpURLConnection openPost(String path, String json, String accept, String traceId) throws IOException {
        // replaceAll("/+$","") 去掉 base-url 末尾多余斜杠，避免拼出 //commerce
        URL url = new URL(baseUrl.trim().replaceAll("/+$", "") + path);
        HttpURLConnection conn = (HttpURLConnection) url.openConnection();
        conn.setRequestMethod("POST");
        conn.setDoOutput(true); // 允许写 request body
        conn.setDoInput(true);  // 允许读 response
        conn.setConnectTimeout(connectTimeoutMs);
        conn.setReadTimeout(readTimeoutMs);
        conn.setRequestProperty("Content-Type", "application/json;charset=UTF-8");
        conn.setRequestProperty("Accept", accept); // 流式路径传 text/event-stream
        if (internalToken != null && !internalToken.trim().isEmpty()) {
            // 服务间鉴权头；Python 侧 require_internal_token 会校验
            conn.setRequestProperty("X-Internal-Token", internalToken.trim());
        }
        // O4：把本次请求的 traceId 传给 Agent（W3C traceparent）。
        // traceId 由控制器在自己的线程取好后显式传入——导购调用在异步线程执行，
        // 不再依赖 MDC 的跨线程传播（实测该路径上 MDC 会在调用前被清掉）。
        // Python 侧 OTel 若开了 W3C 传播，整条 BFF→Agent 链路就是同一个 trace。
        if (traceId != null && !traceId.isEmpty()) {
            String spanId = UUID.randomUUID().toString().replace("-", "").substring(0, 16);
            conn.setRequestProperty("traceparent", "00-" + traceId + "-" + spanId + "-01");
        }
        // 写出请求体后不 close 连接，交给调用方继续读响应
        try (OutputStream out = conn.getOutputStream()) {
            out.write(json.getBytes(StandardCharsets.UTF_8));
        }
        return conn;
    }

    /** 把 InputStream 读成字符串（按行拼接，丢弃原始换行——JSON 本身不需要它们）。 */
    private String readAll(InputStream stream) throws IOException {
        if (stream == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                sb.append(line);
            }
        }
        return sb.toString();
    }

    // ---- 小工具 ----

    /** 取字符串字段，缺失/null 时用 fallback（避免到处判 null）。 */
    private static String text(JsonNode node, String field, String fallback) {
        JsonNode value = node.get(field);
        return value == null || value.isNull() ? fallback : value.asText();
    }

    /** 日志/异常里截断超长报文，防止一条日志刷屏。 */
    private static String abbreviate(String value) {
        if (value == null) {
            return "";
        }
        return value.length() > 200 ? value.substring(0, 200) + "..." : value;
    }
}
