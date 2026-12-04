# 智能导购全链路分析：从 H5 发一句话到回复渲染

> 范围：移动端 H5（Vue2 + Vant）悬浮「智能导购」面板 → Spring Boot BFF → Python Agent → 回到前端渲染。
> 本文所有代码路径均基于仓库当前代码，行号为写作时的实际行号。

---

## 0. 结论先行

一条消息要穿过 **四个进程边界**、**两次协议转换**：

```
H5 组件 (fetch + 手写 SSE 解析)
   │  POST /leomall/wx/agent/chat/stream   Header: X-Leomall-Token
   ▼
Spring Boot wx-api（鉴权 → 限流守卫 → 有界线程池 → SseEmitter）
   │  POST http://127.0.0.1:8000/commerce/intents/stream   Header: X-Internal-Token
   ▼
Python FastAPI（内部 token 校验 → Orchestrator → AgentScope Agent ReAct 循环）
   │  LLM 流式 token + product_search_tool 召回
   ▼
Agent 事件总线 token.delta / tool.result
   │  SSE: event: delta / final
   ▼
Spring Boot 回流：主库校验商品 → 写 MySQL 三张表 → SSE: delta / done
   │
   ▼
H5：live.content 逐字追加 → done 全量覆盖 → goods-card 渲染 + 点击埋点
```

一句话概括：**H5 只负责发问与渲染；Java 只做鉴权、限流、商品卡兜底校验与落库；Python 负责理解、检索、生成。**

---

## 1. 全链路时序（主路径：流式 SSE）

| # | 动作 | 位置 | 说明 |
|---|---|---|---|
| 1 | 用户点悬浮球 / 「我的」页入口 | `h5/src/App.vue` L10、`h5/src/views/user/tabbar-user-module.vue` L57 | 全局组件常驻，`window.dispatchEvent('leomall:agent-open')` 唤起 |
| 2 | 打开面板、注入欢迎语 | `h5/src/components/AgentChat/index.vue` L158-164 | 首次打开才 pushWelcome |
| 3 | 输入框回车 / 点发送 | `index.vue` L266 `send()` | 空串、`sending` 中直接 return；未登录前置拦截 |
| 4 | 落用户气泡 + AI 占位气泡 | `index.vue` L277-284 | 占位气泡用于承载流式文字 |
| 5 | 构造请求、建立 fetch 流 | `h5/src/api/agent.js` L49-112 | `POST {VITE_BASE_API||'/leomall/wx'}/agent/chat/stream`，手写 header `X-Leomall-Token` |
| 6 | 前端逐帧解析 SSE | `agent.js` L22-36、L129-166 | 兼容 `\r\n`；`delta` 回调 token，`done` 收全量，`error` 抛错 |
| 7 | 后端解析登录态 | `LoginUserHandlerMethodArgumentResolver.java` L12-32 | `X-Leomall-Token` → JWT → userId |
| 8 | 限流 / 配额 / 并发守卫 | `AgentChatGuard.java` L47-70 | 6 次/分、100 次/日、单用户并发 2 |
| 9 | 提交到导购专用线程池 | `WxAgentController.java` L162-229 + `AgentAsyncConfig.java` L27-49 | 16 线程 + 64 队列，池满立即 802 |
| 10 | 会话解析 / 自动开新会话 | `WxAgentController.java` L240-261 | 越权或失效 sessionId 一律新建，不报错 |
| 11 | 转发 Python Agent | `AgentGateway.java` L86-144 | JDK `HttpURLConnection`，3s 连接 / 45s 读超时，在途上限 20 |
| 12 | Python 内部鉴权 + 幂等 + 订阅事件 | `agent/app/presentation/server.py` L424-520 | `X-Internal-Token`；流式路径不做同步幂等 |
| 13 | 组装意图、写 ContextVar | `agent/app/application/agents/orchestrator.py` L140-151 | `ShoppingContext` 供工具/子 Agent 读取 |
| 14 | 语义缓存 / 偏好注入 | `orchestrator.py` L160-168、L411-435 | 仅首轮查缓存；偏好按相关性注入 hint |
| 15 | Agent ReAct 循环 | `main_agent.py` L106-168 | 最多 15 轮工具调用 |
| 16 | 模型流式输出 | `llm.py` L217-245 + `orchestrator.py` L333-350 | `TextBlockDeltaEvent` → `token.delta` 事件 |
| 17 | 工具检索（按需） | `product_search_tool.py` L22-134 → `catalog_search.py` L79-123 | 向量召回 + rerank，失败降级关键词 |
| 18 | Python 侧 SSE 输出 | `server.py` L442-520 | `delta` 逐 token、`final` 全量结果 |
| 19 | Java 解析 Python 流 | `AgentGateway.java` L98-131 | `final` 事件 → `normalizeReply` |
| 20 | 主库校验 + 落库 + 组装商品卡 | `WxAgentController.java` L264-359 | 逐条 `goodsService.findById` 校验在售，最多 4 条 |
| 21 | 回推 `done` | `WxAgentController.java` L209-210 | `ResponseUtil.ok(data)` |
| 22 | 前端收尾渲染 | `index.vue` L297-305 | `live.content = data.reply` 覆盖；卡片切片 4 条 |
| 23 | 点卡片 → 埋点 → 跳详情 | `index.vue` L376-390、`WxAgentController.java` L443-454 | `agent/click` 写 `clicked=1`，再 `$router.push('detail')` |

---

## 2. 分层详解

### 2.1 前端入口层

**挂载点**：`h5/src/App.vue` L10 把 `<agent-chat>` 放在 `#app` 内、`router-view` 之外——所以它跨路由常驻，从「我的」页也能唤起。

**打开面板**：
- `index.vue` L148-151 `mounted()` 监听 `leomall:agent-open`；
- `h5/src/views/user/tabbar-user-module.vue` L57 由「AI 导购」卡片派发该事件；
- `openPanel()` L158-164：`messages` 为空才推欢迎语（刷新页面后靠 `created()` 里的历史恢复）。

**发送前置判断**（`send()` L266-275）：
```js
if (!text || this.sending) return
if (!window.localStorage.getItem('Authorization')) {
  this.pushSystem('你还没有登录…')   // 不发请求，避免把 501 误报成服务故障
  return
}
```
登录令牌来自 `h5/src/views/login/login.vue` L88 写入的 `Authorization`。

**为什么流式用手写 fetch 而不是 EventSource**（`agent.js` L38-48 注释）：
1. 需要自定义认证头 `X-Leomall-Token`，`EventSource` 只能 GET、不能带头；
2. 需要取消与空闲超时（默认 120s 无数据中止），`EventSource` 无此能力；
3. `done` 到达即可主动 `cancel()`，避免连接挂到服务端超时。

**竞态控制**（`index.vue`）：
- `turnSeq`（L282 `const turn = ++this.turnSeq`）：新会话/切会话会自增，旧流的回调因 `turn !== this.turnSeq` 直接丢弃；
- `streamAbort`（L287-288）：每次发送独立 `AbortController`，卸载/切会话时 `abortStream()`。

**收尾覆盖**（L303-305）：
```js
// 以 final 全量文本为准覆盖流式片段（上游瞬时错误重试可能产生重复 delta）
live.content = data.reply || live.content || '抱歉…'
live.recommendations = (data.recommendations || []).slice(0, 4)
```

**兜底路径**（L306-317 + `sendLegacy()` L329-356）：流式通道完全不可用（后端未升级/网关不支持/首包就失败）时，移除占位气泡，退回同步 `POST /agent/chat`。

### 2.2 Java BFF 接入层

控制器：`server/leomall-wx-api/src/main/java/com/leomall/wx/web/WxAgentController.java`，类级 `@RequestMapping("/leomall/wx/agent")`。

**鉴权**：`@LoginUser Integer userId` 由 `LoginUserHandlerMethodArgumentResolver` 解析：
```java
String token = request.getHeader("X-Leomall-Token");
if (token == null || token.isEmpty()) return null;
return UserTokenManager.getUserId(token);   // JwtHelper.verifyTokenAndGetUserId
```
`userId == null` → `ResponseUtil.unlogin()`（errno 501）。

**守卫**（`AgentChatGuard.tryAcquire`）：
- 日配额 100（`leomall:agent:chat:daily:{userId}:{epochDay}`，TTL 48h）；
- 分钟窗口 6 次（`leomall:agent:chat:rate:{userId}:{minuteBucket}`，TTL 2min）；
- 单用户并发 2（`leomall:agent:chat:inflight:{userId}`，TTL 180s 自愈）。
计数走 `StateStore`：开 Redis 则跨实例共享，否则进程内。

**异步化**（阶段2C）：`chat/stream` 返回 `SseEmitter(chatAsyncTimeoutMs=55s)`，重活丢进 `agentChatExecutor`（`AgentAsyncConfig`：16 线程 / `ArrayBlockingQueue(64)` / `AbortPolicy`）。池满 → 释放守卫 → 直接 `error` 802，不排队。

**SSE 事件契约**（`chatStream` L153-160 注释）：

| 事件 | 数据 | 产生点 |
|---|---|---|
| `delta` | `{"token":"..."}` 原样透传 | Python `token.delta` |
| `done` | `ResponseUtil.ok(data)`，含 `sessionId/reply/recommendations/latencyMs/model/degraded/addTime` | `persistTurn` 之后 |
| `error` | `ResponseUtil.fail(803/802/501...)` | 守卫拒绝、异常、池满 |

**客户端断开**：`delta` 发送抛 `IOException/IllegalStateException` → 包装成 `AgentGateway.ClientDisconnectedException` 上抛 → 控制器 `L211-213` 只 `complete()`，不写 error，也不计入熔断。

### 2.3 Java → Python 的网关层

`server/leomall-wx-api/src/main/java/com/leomall/wx/service/AgentGateway.java`

- 传输：JDK 原生 `HttpURLConnection`（项目无 RestTemplate/WebFlux），只连 `127.0.0.1:8000`（`application-wx.yml` 的 `leomall.agent.base-url`）。
- 鉴权：`X-Internal-Token`，值与 `agent/.env` 的 `INTERNAL_API_TOKEN` 必须一致。
- 请求体（`buildBody` L171-179）：
```json
{"shopping_session_id":"lt-1-xxxx","buyer_id":"1","locale":"zh-CN","currency":"CNY","raw_query":"..."}
```
`buyer_id` 由服务端从 `@LoginUser` 注入，前端无法伪造——这是防越权的关键。
- 响应规范化（`normalizeReply` L181-197）：snake_case → camelCase
  `shopping_session_id→sessionId`、`final_text→finalText`、`pic_url→picUrl`、`retail_price→retailPrice`…
- 双层韧性：`Semaphore(MAX_INFLIGHT=20)` + 熔断（60s 内 5 次失败 → 开路 30s）；客户端断开不计失败。

### 2.4 Python 服务入口

`agent/app/presentation/server.py`

**中间件/启动**：
- `lifespan` L269-308：`build_container()` 装配依赖；未配 `INTERNAL_API_TOKEN` 且非回环地址直接拒绝启动（P0-6 自检）。
- `require_internal_token` L245-255：所有 HTTP 端点统一校验。
- 后台任务：`catalog_refresher` 每 300s `product_repo.reload()` 热加载商品快照。

**流式端点 `POST /commerce/intents/stream`**（L424-520）：
```python
queue = c.bus.subscribe(session_id)
task = asyncio.create_task(c.orchestrator.handle_intent(intent))
...
while not task.done():
    event = await asyncio.wait_for(queue.get(), timeout=0.25)
    if etype == "token.delta":  yield sse("delta", {"token": ...})
    if etype == "tool.result" and tool == "product_search_tool": hits.extend(...)
...
yield sse("final", SubmitIntentResponse(... recommendations=_to_recommendations(hits)))
```
三个要点：
1. **token 靠事件总线旁路拿**：编排层把模型 delta 发到 `TradeEventBus`，端点订阅同一 `session_id` 再转 SSE；
2. **商品卡靠收集 `tool.result`**：不是让模型在文本里吐 JSON，而是抓工具事件里的 `hits`，去重排序后截断 4 条（`_to_recommendations` L148-177）；
3. **异常不炸连接**：`except` 里 `yield sse("error", ...)`，然后正常收尾。

**两种运行模式**（`server.py` L372-381、L448-459）：
- `local_fallback=True`（无 `LLM_API_KEY` 时 `settings.py` L109-116 自动开启）：完全绕过 Agent，走 `_local_recommend` L202-239 的关键词检索 + 预算正则，`model="local-fallback"`、`degraded=true`；
- 正常模式：走 Orchestrator + LLM。

**队列模式**：配了 `REDIS_URL` 且 `QUEUE_ENABLED=1` 时，`/commerce/intents/stream` 退化为“入队—等待—一次给 final”，没有 token 流（L443-447）。

### 2.5 Agent 编排层

`agent/app/application/agents/orchestrator.py` — `MainAgentOrchestrator.handle_intent`（L140-196）：

```
ShoppingContext.set(快照)                    ← ContextVar，工具里 ShoppingContext.current_session_id()
init_budget()                                ← 可选 Token 预算四档降级
drift_detector.start_turn()                  ← 默认关
trace = bus.subscribe(session_id)            ← 录本轮事件轨迹
agent = sessions.get_or_create(session_id)   ← 每会话一个 MainAgent 实例
 ├─ 语义缓存 lookup（仅首轮、非写操作）        ← 命中则零模型调用，发 cache.hit
 ├─ _build_inputs：偏好 hint + UserMsg        ← 偏好变化才注入，避免每轮重复占上下文
 ├─ _reply_with_retry → _consume_reply        ← 瞬时错误最多重试 2 次（6s/18s）
 ├─ _guard_final_text：L4 输出审核            ← 命中只脱敏不阻断
 ├─ _check_drift / _publish_compression
 └─ bus.publish("final.result")
finally: sessions.persist() + _record_conversation()
```

**_consume_reply（L329-350）** 是 token 的真正来源：
```python
async for event in agent.reply_stream(inputs or None, yield_final_msg=True):
    if isinstance(event, Msg):                 final_text = event.get_text_content()
    elif isinstance(event, TextBlockDeltaEvent): bus.publish(session_id, "token.delta", {"token": event.delta})
    elif isinstance(event, ToolCallStartEvent):  call_names[...] = event.tool_call_name
    elif isinstance(event, ToolResultEndEvent):  记录 Task 计划 / 漂移观测
```

**MainAgent 装配**（`main_agent.py` L106-168）：
- 工具：`product_search_tool`、`category_insight_tool`、`[web_search_tool]`、Task 四件套、`task_dispatch`、`remember/forget_preference_tool`；
- `ReActConfig(max_iters=15)`；
- `ContextConfig(trigger_ratio=0.75, reserve_ratio=0.15)`（`context_policy.py` L52-68）：超 75% 窗口自动压缩早期消息；
- 中间件洋葱：`HarnessToolMiddleware`（顺序断言/循环检测/schema/L3 注入过滤）在外，`ToolResilienceMiddleware`（超时/熔断）在内；
- `enable_trade_tools` 默认 false：Agent 不建单，只引导到商城原生下单。

**会话状态**（`SessionRegistry` L171-210）：按 `shopping_session_id` 缓存 Agent 实例；每轮落盘 `AgentState`（SQLite/JSON），服务重启可恢复多轮上下文。

### 2.6 工具与召回层

`product_search_tool.py` L22-134：
1. 参数强转与钳制（`top_k` 上限 4，`price_max_major` 字符串转 float）；
2. `bus.publish("tool.invoke", {...})`；
3. `CatalogSearchUseCase.execute(spec)`；
4. `bus.publish("tool.result", {"tool":"product_search_tool","hits":[...]})` —— 这一步就是 Java/Python 端点拿商品卡的唯一来源；
5. 返回 `ToolChunk(TextBlock(json))` 给模型。

`catalog_search.py` L79-123 的召回链：
```
embedding → Qdrant 向量召回 top_n=20 → 还原 Product 聚合 → rerank 精排
   ↘ 任一步异常 → 关键词 2-gram/3-gram 召回（keyword_2gram）
   → 硬约束过滤（上架/类目/价格区间/新品/热卖）→ top_k 截断 → 组装商品卡
```
`recall_strategy` 如实标注 `embedding_rerank / embedding_only / keyword_2gram`，被硬约束挡掉的候选进 `filtered_out`（最多 3 条），供模型解释“有货但超预算”。

商品目录来自 `LeomallProductRepository`（离线快照 `data/leomall_catalog.json`），由 `agent/scripts/export_leomall_catalog.py` 从主库导出。

### 2.7 回流：校验、落库、组装商品卡

`WxAgentController.persistTurn`（L264-359）是整条链路里唯一“认识主库”的环节：

```java
// 1. 写用户消息
userMessage.setContent(query); messageService.add(userMessage);
// 2. 写助手消息（finalText 截断 2000 字）
assistantMessage.setContent(truncate(str(reply.get("finalText")), 2000));
messageService.add(assistantMessage);   // selectKey LAST_INSERT_ID 回填 id
// 3. 逐条主库校验，最多 4 条
LeomallGoods goods = goodsService.findById(goodsId);
if (goods == null || !goods.getIsOnSale() || goods.getDeleted()) continue;
// 4. 写推荐记录（快照：名称/图片/价格/分数/位次）
recommendationService.add(record);
// 5. 更新会话摘要：turnCount+1、lastQuery、model
```
返回 `data` 包含 `sessionId / messageId / reply / recommendations / latencyMs / model / degraded / addTime`。

**为什么必须校验**：Python 侧的商品卡来自快照文件，可能滞后于主库（改价/下架）。Java 用 `goods_id` 回主库查一次，杜绝“幻觉商品”和“已下架商品”被推给买家，同时把价格以主库为准落库。

MySQL 三张表（`sql/leomall_agent.sql`）：

| 表 | 作用 | 关键字段 |
|---|---|---|
| `leomall_agent_session` | 会话 | `session_id` 唯一、`title`、`turn_count`、`last_query`、`status`(0正常/1已清空) |
| `leomall_agent_message` | 逐轮消息 | `role`(user/assistant)、`content`、`model`、`latency_ms`、`degraded` |
| `leomall_agent_recommendation` | 推荐快照 | `message_id`、`goods_id`、`score`、`sort_rank`、`clicked` |

**双持久化分工**（容易误解，单独说明）：
- Java MySQL：面向用户与**管理后台**的会话/消息/推荐记录（`AdminAgentController` 读它出统计）；
- Python SQLite（`DATABASE_URL` 默认 `data/leomall.db`）：Agent 自己的 `AgentState` 快照、买家偏好、对话轨迹（`SqlSessionStore / SqlPreferenceStore / SqlConversationStore`）。
两者互不替代，前者是业务台账，后者是 Agent 的“记忆”。

### 2.8 回到前端渲染

`index.vue`：
- 流式阶段每个 token：`live.content += token`（L294）；
- `done` 到达：`live.content = data.reply` 覆盖、`live.recommendations` 取前 4（L304-305）；
- 模板 L51-61：`msg.recommendations` 非空才渲染 `goods-card` 列表；
- `recItem()` L196-204 做字段映射：`goodsId→id`、`picUrl`、`retailPrice`、`counterPrice`；
- 点击 `goDetail()` L376-390：先 `agent/click` 埋点（有 `recommendationId` 才发），再收起面板、`$router.push({name:'detail', params:{itemId}})`。

---

## 3. 数据契约速查

### 3.1 请求

```json
POST /leomall/wx/agent/chat/stream
X-Leomall-Token: <JWT>
{"sessionId":"lt-1-xxxxxxxx","query":"200元以内的纯棉四件套"}
```
`query` 服务端 `trim` 后截断 500 字（`MAX_QUERY_LENGTH`）。

### 3.2 服务端 → 前端 SSE

```
event:delta
data:{"token":"给"}

event:delta
data:{"token":"你"}

event:done
data:{"errno":0,"errmsg":"成功","data":{"sessionId":"lt-1-xxxx","messageId":12,"reply":"…","recommendations":[{"recommendationId":9,"goodsId":1024,"name":"…","picUrl":"…","retailPrice":199.0,"counterPrice":299.0,"score":0.82,"rank":1}],"latencyMs":4210,"model":"…","degraded":false,"addTime":"2026-12-03 10:00:00"}}
```

### 3.3 字段映射（Python snake → Java camel）

| Python | Java | 前端 |
|---|---|---|
| `shopping_session_id` | `sessionId` | `data.sessionId` |
| `final_text` | `finalText`（落库截 2000） | `data.reply` |
| `recommendations[].goods_id` | `goodsId` | `recommendations[].goodsId` |
| `recommendations[].pic_url` | `picUrl` | `picUrl` |
| `retail_price / counter_price` | `retailPrice / counterPrice` | 同名字段 |
| — | `recommendationId`（Java 新生成） | 埋点用 |

### 3.4 上限 4 的四道钳制

| 层 | 位置 |
|---|---|
| 工具参数 | `product_search_tool.py` L65-66 |
| Python 合并层 | `server.py` `_to_recommendations(limit=4)` |
| Java 解析层 | `AgentGateway.parseRecommendations` L205-208 |
| Java 落库层 / 前端 | `WxAgentController` L301-303 / `index.vue` `MAX_RECOMMENDATIONS` |

---

## 4. 异常与分支路径

| 场景 | 表现 | 代码 |
|---|---|---|
| 未登录（前端拦截） | 本地系统气泡，不发请求 | `index.vue` L271-275 |
| 未登录（后端） | errno 501 | `WxAgentController` L90-93 / L165-169 |
| 空 query | errno 401 | L94-98 |
| 超频 / 超日配额 / 并发超 2 | errno 803 + 文案 | `AgentChatGuard` L47-70 |
| 线程池满 | errno 802「智能助手繁忙」 | L129-133 / L223-227 |
| 异步超时 55s | errno 802「响应超时」，后台任务仍跑完落库 | L113-116 |
| Agent 服务不可用 | errno 802，前端可读 errmsg | L144-147 |
| Python 内部 token 错 | HTTP 401 `detail` → Java IOException → 802 | `server.py` L245-255 |
| 客户端主动取消 | 不报错、不兜底 | `AgentChat` L307-308 |
| 流式通道不可用 | 移除占位气泡，回退同步 `/agent/chat` | `index.vue` L313-317 |
| 会话号失效/越权 | **不报 506**，自动开新会话 | `resolveSession` L240-261 |
| 历史会话已失效（506） | 清本地 sessionId，下次提问自动新建 | `index.vue` L237-243 |
| 无 LLM 密钥 | `local-fallback` 确定性推荐，`degraded=true` | `settings.py` L109-116、`server.py` L372-381 |
| Redis 队列开启 | 无 token 流，一次 `final` | `server.py` L443-447 |
| 商品不在售/已删 | 该卡被丢弃，不影响文字回复 | `persistTurn` L309-313 |

---

## 5. 关键设计意图（读代码时最容易忽略的点）

1. **为什么 Java 不直连数据库给 Agent**：Agent 拿的是离线快照（`export_leomall_catalog.py`），只读；所有“能否展示”的裁决权留在 BFF。
2. **为什么商品卡走工具事件而不是模型文本**：模型只负责说人话，结构化数据从 `tool.result` 旁路收集，避免解析模型输出、也避免模型编造。
3. **为什么流式还要“存全量”**：`done` 的 `reply` 覆盖 delta，解决上游重试导致的重复片段（`index.vue` L303 注释）。
4. **为什么 55s 超时后任务还继续**：`DeferredResult.setResult` 幂等，超时只是给客户端一个确定答复，线程池任务在 `finally` 释放守卫并落库（`WxAgentController` L111-116 注释）。
5. **为什么 default 不建单**：`enable_trade_tools=false`，Agent 侧订单表是“影子订单”，与商城不一致，下单统一走原生流程（`main_agent.py` L109-115 注释）。
6. **为什么限流放在 Controller 而不是网关**：守卫在请求线程完成，拒绝时根本不占线程池（`WxAgentController` L102-108）。

---

## 6. 代码路径索引

| 层 | 文件 | 职责 | 关键位置 |
|---|---|---|---|
| H5 挂载 | `h5/src/App.vue` | 全局常驻组件 | L10、L15 |
| H5 入口事件 | `h5/src/views/user/tabbar-user-module.vue` | 「我的」页唤醒 | L57 |
| H5 组件 | `h5/src/components/AgentChat/index.vue` | 面板、消息、流式、历史、埋点 | `send()` L266、`sendLegacy()` L329、`goDetail()` L376 |
| H5 API | `h5/src/api/agent.js` | 同步/流式/历史/清空/点击 | `agentChatStream` L49、`parseSseFrame` L22 |
| H5 请求 | `h5/src/utils/request.js` | baseURL、token 头、silentError | L5-21、L47-55 |
| H5 登录 | `h5/src/views/login/login.vue` | 写 `Authorization` | L88 |
| Java 控制器 | `server/leomall-wx-api/.../web/WxAgentController.java` | 鉴权/守卫/SSE/落库 | `chat` L87、`chatStream` L162、`persistTurn` L264、`history` L383、`click` L443 |
| Java 网关 | `server/leomall-wx-api/.../service/AgentGateway.java` | 调 Python、规范化 | `chat` L66、`chatStream` L86、`buildBody` L171 |
| Java 限流 | `.../service/AgentChatGuard.java` | 6/分、100/日、并发2 | L47-70 |
| Java 线程池 | `.../config/AgentAsyncConfig.java` | 16+64 有界池 | L27-49 |
| Java 鉴权 | `.../annotation/support/LoginUserHandlerMethodArgumentResolver.java` | JWT → userId | L12-32 |
| Java 配置 | `server/leomall-wx-api/src/main/resources/application-wx.yml` | agent base-url/timeout | `leomall.agent.*` |
| Java 建表 | `sql/leomall_agent.sql` | 三张表 | — |
| Python 入口 | `agent/app/presentation/server.py` | 路由/内部鉴权/SSE/本地降级 | `submit_intent_stream` L424、`_local_recommend` L202、`_to_recommendations` L148 |
| Python 编排 | `agent/app/application/agents/orchestrator.py` | 缓存/偏好/重试/事件映射 | `handle_intent` L140、`_consume_reply` L329 |
| Python Agent | `agent/app/application/agents/main_agent.py` | 工具装配、会话缓存 | `build` L106、`SessionRegistry` L171 |
| Python 工具 | `agent/app/application/tools/product_search_tool.py` | 检索工具 + 事件 | L22-134 |
| Python 用例 | `agent/app/application/usecases/catalog_search.py` | 两阶段召回 + 硬约束 | L79-123 |
| Python 模型 | `agent/app/infrastructure/llm.py` | 网关配额/回退 | `create_chat_model` L217 |
| Python 总线 | `agent/app/infrastructure/eventbus.py` | token.delta / tool.result | `publish` L107 |
| Python 装配 | `agent/app/composition.py` | 容器接线 | L132-272 |
| Python 配置 | `agent/app/infrastructure/settings.py` | 环境变量 | L104-189 |
| Python 提示词 | `agent/app/application/prompts/leomall.yml` | 人设/工具规范/回复约定 | `main_agent.system_prompt` |
| Python 护栏 | `agent/app/infrastructure/harness_middleware.py` | 顺序/循环/schema/L3 | L66-133 |
| Python 输出审核 | `agent/app/infrastructure/security/output_guard.py` | L4 脱敏 | L50-66 |

---

## 7. 排查清单（出问题时先看哪）

| 现象 | 先看 |
|---|---|
| 点发送没反应 | `index.vue` L266 `send()`、`Authorization` 是否存在 |
| 一直「思考中…」 | 后端 `/chat/stream` 是否建立连接；`AgentAsyncConfig` 池是否满；`AgentGateway` 45s 读超时 |
| 有文字没商品卡 | Python `tool.result` 是否产生；`_to_recommendations` 是否为空；Java `persistTurn` 是否因下架全部 continue |
| 商品卡与商城价格不一致 | 快照是否过期（`CATALOG_REFRESH_SECONDS` / 重跑导出脚本），Java 展示的是主库价格 |
| 回复是模板文案、`degraded=true` | 走了 `local_fallback`（未配 `LLM_API_KEY`） |
| 反复提示登录失效 | `LEOMALL_JWT_SECRET` 是否变更；`UserTokenManager` 验签 |
| 502/803 | `AgentChatGuard` 三项限额、`nginx` `limit_req` 导购路径限流 |
| 流式退化成一次性输出 | nginx `proxy_buffering` 是否关闭（`deploy/cloud/nginx/leomall.conf`） |
