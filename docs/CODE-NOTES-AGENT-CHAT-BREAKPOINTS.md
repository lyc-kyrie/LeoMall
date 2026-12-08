# 智能导购「断点级」全链路追踪：H5 发一句话 → 回复渲染

> 写作时间：2026-12-07。所有行号均为**当日仓库代码的实际行号**（逐文件通读核实）。
> 主路径 = 流式 SSE（`/agent/chat/stream`）；同步兜底路径单独列在 §7。
> 旧文档 `CODE-NOTES-AGENT-CHAT-FULL-CHAIN.md` 的行号已过期，以本文为准。
>
> 调试建议：浏览器 DevTools 断点打在 BP1-BP5/BP30-BP34；Java 断点打在 BP7-BP14/BP26-BP29；
> Python 断点（或 logger）打在 BP15-BP25。nginx 段（BP6）只能靠 access log / tcpdump 观察。

---

## 0. 链路总览（四个进程边界）

```
[H5 浏览器]                    [nginx]              [Spring Boot BFF :8080]           [Python FastAPI :8000]
AgentChat/index.vue send()
  → api/agent.js agentChatStream
    → fetch POST /leomall/wx/agent/chat/stream ──→ location ^~ /leomall/ ──→ WxAgentController.chatStream
       (X-Leomall-Token)                          proxy_buffering off        ├ LoginUser 解析 userId
                                                                             ├ AgentChatGuard 三闸
                                                                             ├ agentChatExecutor 线程池
                                                                             ├ resolveSession（MySQL）
                                                                             └ AgentGateway.chatStream ──→ POST /commerce/intents/stream
                                                                                (X-Internal-Token)          ├ require_internal_token
                                                                                                            ├ bus.subscribe(session)
                                                                                                            └ orchestrator.handle_intent
                                                                                                               ├ SessionRegistry.get_or_create
                                                                                                               ├ 语义缓存 / 偏好 hint
                                                                                                               └ agent.reply_stream（ReAct ≤15 轮）
                                                                                                                  ├ ThrottledChatModel → LLM 网关（流式）
                                                                                                                  └ product_search_tool → CatalogSearchUseCase
                                                                                                                     （embedding → Qdrant → rerank → 硬过滤）
回流：token.delta → SSE delta → Java 透传 delta → nginx → H5 live.content += token
      final（含 hits）→ Java normalizeReply → persistTurn（主库校验+落库）→ SSE done → H5 覆盖渲染 + 商品卡
```

---

## 1. 阶段 A：H5 前端发送（BP1–BP5）

### BP1 触发发送
`h5/src/components/AgentChat/index.vue`
- **L95** `@keyup.enter="send"`（输入框回车）
- **L97** `<button ... :disabled="sending" @click="send">`（点发送按钮）

### BP2 send() 前置校验
`index.vue` **L313–L323**
- L314 `const text = this.inputText.trim()`
- L316 `if (!text || this.sending) return` —— 空串 / 上一轮未结束直接返回
- L319 `if (!isLoggedIn())`（`h5/src/utils/login-state.js`）→ L320 `pushSystem('你还没有登录…')`，**不发请求**

### BP3 落气泡、建轮次、拿取消句柄
`index.vue` **L325–L337**
- L325 清空输入框
- L326 push 用户消息 `{role:'user', content:text}`
- L329 push AI 占位气泡 `{role:'assistant', content:''}`（模板 L68–L71：content 为空且 sending 时显示「思考中…」）
- L330 `const live = this.messages[this.messages.length - 1]` —— 取 Vue 响应式代理（改原始对象不触发视图）
- L331 `const turn = ++this.turnSeq` —— 竞态控制：切会话/新会话后旧回调全部失效
- L333 `this.sending = true`
- L336–L337 `new AbortController()` 存入 `this.streamAbort`

### BP4 调用流式 API
`index.vue` **L340–L346**
```js
const res = await agentChatStream({ sessionId: this.sessionId, query: text }, token => {
  if (turn !== this.turnSeq) return   // L342 旧轮次迟到回调丢弃
  streamed = true                     // L343
  live.content += token               // L344 逐字追加
  this.scrollToBottom()               // L345
}, { signal: ctrl ? ctrl.signal : undefined })
```

### BP5 fetch 建流（手写 SSE 客户端）
`h5/src/api/agent.js` **L92–L161** `agentChatStream()`
- L94 `const base = import.meta.env.VITE_BASE_API || '/leomall/wx'`
- L96 空闲超时默认 120s（`idleTimeout`，衡量「无数据时长」，L115–L122 每收到数据重置）
- L98 内部 `AbortController`；L103–L113 桥接组件传入的外部 signal
- **L151–L161** `fetch(base + '/agent/chat/stream', { method:'POST', headers:{ 'Content-Type':'application/json', 'X-Leomall-Token': localStorage.getItem('Authorization') }, body: JSON.stringify({sessionId, query}), signal })`
  - 不用 EventSource 的原因（L69–L72 注释）：要 POST + 自定义认证头 + 可取消。
- L162–L177 非 2xx / 无 body：解析错误体挂 `errno/errmsg` 后抛 `stream unavailable`

> 同步接口（agentChat/agentSessions/agentHistory/agentClear/agentClick）走
> `h5/src/utils/request.js`：L19–L25 axios 实例（baseURL 同一套约定、timeout 15s）；
> L28–L39 请求拦截器补 `X-Leomall-Token`；L67–L121 响应拦截器（导购全部 `silentError`，
> L74–L76 业务码非 0 时 reject 整个 response，由组件自行翻译 errno）。

---

## 2. 阶段 B：nginx（BP6）

`deploy/cloud/nginx/leomall.conf`
- **L86** `location ^~ /leomall/` —— BFF 段唯一入口（^~ 防静态正则截走）
- L92–L94 入口限流；注意 map L28–L34：**只有非流式 `/agent/chat$` 被 nginx 限流**（20r/m），
  `/chat/stream` 不限流（长连接会误伤），配额交给应用层 AgentChatGuard
- **L101** `proxy_pass http://backend:8080;`
- L103 `proxy_http_version 1.1`（SSE 前提）
- L111–L112 `proxy_read_timeout 90s`（超时阶梯：nginx 90s > BFF 异步 55s > BFF→Agent 读超时）
- **L118** `proxy_buffering off;` —— 流式逐字生效的唯一保障（BFF 未回 X-Accel-Buffering 头）

---

## 3. 阶段 C：Spring Boot BFF 去程（BP7–BP14）

### BP7 登录态解析（进 Controller 之前）
`server/leomall-wx-api/.../annotation/support/LoginUserHandlerMethodArgumentResolver.java`
- L31–L33 `supportsParameter`：Integer + @LoginUser 才处理
- **L45** `String token = request.getHeader("X-Leomall-Token")`
- L46–L48 空 token → 返回 null（Controller 转 501）
- **L50** `UserTokenManager.getUserId(token)` —— JWT 验签取 userId，失败返回 null 不抛异常

### BP8 chatStream 入口 + 快速失败
`server/leomall-wx-api/.../web/WxAgentController.java` **L183–L214**
- **L184** `public SseEmitter chatStream(@LoginUser Integer userId, @RequestBody String body)`
- L186 `new SseEmitter(chatAsyncTimeoutMs)`（默认 55s，L76–L77 配置）
- L187–L192 userId==null → `sendEvent("error", unlogin())`（errno 501）+ complete
- L193–L198 query 空 → error 401（badArgument）
- L199–L200 trim + 截断 500 字（MAX_QUERY_LENGTH，L65）
- L209 解析 `sessionId`；L210–L214 `emitter.onTimeout` → 只 complete（任务仍会跑完落库）

### BP9 每用户三闸守卫（请求线程内，拒绝不进池）
`server/leomall-wx-api/.../service/AgentChatGuard.java` **L55–L85** `tryAcquire(userId)`
- 闸1 L57–L61：日配额 100（key 带 epochDay）
- 闸2 L64–L71：分钟固定窗口 6 次（`System.currentTimeMillis()/60000` 作桶）
- 闸3 L74–L80：单用户并发 2（超了**回滚**刚自增的计数，TTL 180s 自愈）
- L83 三闸全过才日配额 +1；返回 null=放行
- 对应 Controller L203–L208：拒绝 → `error` 事件 errno **803** + complete

### BP10 提交导购专用线程池
`WxAgentController.java` **L217** `agentChatExecutor.execute(() -> {...})`
- 池定义：`config/AgentAsyncConfig.java` **L38–L62**：固定 16 线程 + ArrayBlockingQueue(64) + AbortPolicy
- Controller L254–L259：`RejectedExecutionException` → release 守卫 + error **802**「繁忙」

### BP11 会话解析（线程池内第一步）
`WxAgentController.java` **L219** → `resolveSession()` **L277–L299**
- L281 `sessionService.findBySessionIdAndUser(requestedSessionId, userId)` —— 双条件防越权
- L283–L297 查不到（失效/他人会话）→ **静默新建**：`sessionId = "lt-{userId}-{16位随机}"`（L287），
  首句提问截 120 字作标题（L291），`sessionService.add(session)` 写 `leomall_agent_session`

### BP12 调网关（带 delta 回调）
`WxAgentController.java` **L222–L234**
```java
Map<String,Object> reply = agentGateway.chatStream(session.getSessionId(), userId, trimmedQuery,
    deltaJson -> { emitter.send(SseEmitter.event().name("delta").data(deltaJson, APPLICATION_JSON)); });
```
- L227–L228 delta **原样透传**（Java 不解析 token JSON）
- L229–L233 send 抛 IO/IllegalState（买家断开）→ 抛 `ClientDisconnectedException` 中止上游读取

### BP13 AgentGateway：熔断/在途闸 + 协议转换 + 发请求
`server/leomall-wx-api/.../service/AgentGateway.java`
- **L107** `ensureAvailable()` → **L184–L191**：熔断 open 键（Redis/进程内 StateStore）→ 抛「熔断中」；
  `Semaphore(20).tryAcquire()` 失败 → 抛「繁忙」
- **L111** `openPost("/commerce/intents/stream", buildBody(...), "text/event-stream")`
- `buildBody()` **L211–L219**：camelCase→snake_case；**L214 `buyer_id = String.valueOf(userId)`**（服务端注入，前端传什么都不采信）；shopping_session_id / locale=zh-CN / currency=CNY / raw_query
- `openPost()` **L297–L317**：L299 拼 URL（默认 `http://127.0.0.1:8000`，L49）；
  L304–L305 连接 3s / 读 60s（默认值，L56–L61）；**L308–L311 `X-Internal-Token`**（须与 agent/.env 的 INTERNAL_API_TOKEN 一致）；L313–L315 写 body

### BP14 Java 侧逐行解析 Python 的 SSE
`AgentGateway.java` **L112–L147**
- L112–L115 非 2xx（如内部 token 错 401）→ IOException（→ Controller 802）
- L119–L124 BufferedReader 逐行读
- L125–L139 空行=帧结束，按事件名分发：
  - **L129–L131** `delta` → `onDelta.accept(payload)`（回到 BP12 的 emitter.send）
  - **L132–L133** `final` → `normalizeReply(...)`（见 BP27）
  - **L134–L135** `error` → 记 streamError，读完再抛
- L140–L144 `event:` / `data:` 行累积

---

## 4. 阶段 D：Python Agent（BP15–BP25）

### BP15 FastAPI 入口 + 内部鉴权
`agent/app/presentation/server.py`
- **L477–L478** `@api.post("/commerce/intents/stream", dependencies=[Depends(require_internal_token)])`
- `require_internal_token` **L280–L292**：Header `X-Internal-Token` ≠ 配置值 → HTTPException **401**
- `container()` **L353–L357**：容器未就绪 → 503
- **L495–L496** `c = container()`；session_id 兜底生成
- L498–L500 `sse()` 拼帧函数（ensure_ascii=False 保中文）

### BP16 event_stream 生成器：分支 + 订阅 + 起任务
`server.py` **L502–L532**
- L504–L508 队列启用分支：转同步 submit_intent，一次性 final（无 token 流）
- L509–L521 **local_fallback 分支**（无 LLM_API_KEY）：`_local_recommend()` **L233–L273**
  （正则抽预算 L120–L134 → 同义词扩展 L152–L166 → 直跑检索 → 模板文案），
  final 带 `model="local-fallback", degraded=True`
- 正常路径：**L523–L529** 组装 `SubmitIntentInput`；
  **L531** `queue = c.bus.subscribe(session_id)`（先订阅再起任务，防漏早期事件）；
  **L532** `task = asyncio.create_task(c.orchestrator.handle_intent(intent))`

### BP17 orchestrator.handle_intent：上下文与预算
`agent/app/application/agents/orchestrator.py` **L150–L231**
- **L168–L174** `ShoppingContextSnapshot` + `ShoppingContext.set(snapshot)`（ContextVar，工具透明读会话/买家）
- L177 `init_budget()`（TOKEN_BUDGET_TOTAL=0 时不启用）
- L181 `trace = bus.subscribe(session_id)`（第二个订阅者：录事件轨迹）
- **L185** `agent = await self._sessions.get_or_create(session_id)`

### BP18 取/建会话 Agent（多轮记忆所在）
`agent/app/application/agents/main_agent.py`
- `SessionRegistry.get_or_create` **L192–L197**：进程内缓存 → `_try_restore` **L210–L226**（SessionStore 读快照，三级容错：读失败/无快照/损坏均按新会话）→ `MainAgentFactory.build(restored_state)`
- `build()` **L114–L180**：
  - L116 加载 `prompts/leomall.yml` 的 main_agent 段（人设+工具规范）
  - L126–L161 工具集：search_factory 业务工具（含 product_search_tool）、交易工具默认关（L120–L124）、
    Task 四件套（L131–L134）、task_dispatch 子 Agent 调度（L137–L150）、remember/forget_preference（L152–L160）
  - **L169** `model=create_chat_model(settings, throttle, bus)`（见 BP21）
  - L173–L176 上下文策略：窗口超 75% 压缩、保留 15%
  - **L178** `ReActConfig(max_iters=15)` —— 一轮最多 15 次「想→调工具→看结果」

### BP19 语义缓存 + 偏好注入
`orchestrator.py`
- **L189–L194** `_lookup_cache()` **L251–L269**：仅首轮（无历史）且非写操作；命中发 `cache.hit` 事件、
  直接返回 final（**前端只会看到文字一次性出现，没有逐字流**）
- **L197** `_build_inputs()` **L470–L501**：读 PreferenceStore → PreferenceSelector 按 query 相关性选 top_k
  → 渲染结果与上次不同才注入 `UserMsg("memory_hint", <buyer-preferences>)`（L500），返回 `[hint, user_msg]`

### BP20 ReAct 事件流消费（token 的真正源头）
`orchestrator.py`
- **L200** `_reply_with_retry()` **L339–L370**：瞬时错误最多重试 2 次（退避 6s→18s，L352），
  重试期间发 `error{retrying:true}` 事件；重试不再重复送 inputs（L368）
- `_consume_reply()` **L372–L404**：
  - **L384** `async for event in agent.reply_stream(inputs or None, yield_final_msg=True)`
  - L385–L387 `Msg` → `final_text = event.get_text_content()`（覆盖式全量文本）
  - **L388–L395** `TextBlockDeltaEvent` → **`bus.publish(session_id, "token.delta", {name, token})`**
  - L396–L397 `ToolCallStartEvent` → 记 tool_call_id→工具名
  - L398–L403 `ToolResultEndEvent` → Task 工具推 `plan.update`；记漂移轨迹

### BP21 模型调用（配额闸门 + 重试 + 备用模型）
`agent/app/infrastructure/llm.py`
- `create_chat_model()` **L246–L279**：OpenAICredential(api_key, base_url)；**L262 `stream=True`**（逐字输出的前提）；L272–L279 返回 `ThrottledChatModel`
- `ThrottledChatModel.__call__` **L66–L94**：
  - **L79–L80** `throttle.slot()` 拿全局并发/最小间隔名额
  - L82 `_call_with_fallback()` **L155–L187**：瞬时错误重试 ≤2 次 → 仍败切备用模型 + 发 `model.fallback` 事件
  - `_invoke_upstream()` **L112–L138**：预算档位非 main 时切备用模型（L127–L136）；
    **L138** `super().__call__(...)` —— AgentScope OpenAIChatModel 真正向 LLM 网关发请求
  - **L94 / L96–L110** 流式：名额移交 `_release_after_stream`，流读完（含中断）才释放 + 记账

### BP22 商品检索工具（商品卡的唯一来源）
`agent/app/application/tools/product_search_tool.py`
- **L30** 模型发起 tool call 进入 `product_search_tool(...)`
- L65–L97 参数强转；**L75** `top_k = max(1, min(int(top_k), 4))`（第 1 道钳制）
- **L100** `session_id = ShoppingContext.current_session_id()`（BP17 的 ContextVar）
- **L113** `bus.publish(session_id, "tool.invoke", {tool, args})`
- **L127** `result = await usecase.execute(spec)`（→ BP23）
- **L137–L146** `bus.publish(session_id, "tool.result", {tool, hit_count, recall_strategy, hits})`
  —— server.py 从这个事件捞商品卡，**不让模型在文本里吐 JSON**
- L149–L152 返回 ToolChunk（JSON 文本给模型组织话术用）

### BP23 检索用例（两阶段召回 + 硬约束）
`agent/app/application/usecases/catalog_search.py` `execute()` **L92–L142**
- **L99–L105** 向量召回 `_vector_recall()` **L177–L191**：
  L182 `embedder.embed(query)` → L183 `vector_index.search(embedding, top_n=20)`（Qdrant COSINE）
  → L184 `product_repo.find_by_ids(...)`（详情以快照仓库为准）
- **L108–L115** 精排 `_rerank()` **L195–L208**（cross-encoder；失败降级 embedding_only）
- **L116–L119** 向量空/失败 → `_keyword_recall()` **L212–L221**（中文 2/3-gram，tokenize L47–L71）
- **L124–L131** 硬约束过滤 `_reject_reason()` **L144–L161**（上架/类目/价格区间/新品/热卖）；
  被拒候选回传前 3 条摘要（模型可解释「有货但超预算」）
- **L132** `hits = filtered[:spec.top_k]`；L133–L142 组装结果（recall_strategy 如实标注）

### BP24 事件总线分发
`agent/app/infrastructure/eventbus.py`
- `publish()` **L124–L138**：白名单校验（L129）→ 构造 TradeEvent → `deliver_local` → 可选 Redis 背板广播
- `deliver_local()` **L118–L122**：给该 session 的**每个订阅者队列** put_nowait
  —— 此刻同时投递给：server.py 的 SSE 队列（BP16）+ orchestrator 的 trace 队列（BP17）

### BP25 Python 侧 SSE 输出 + 收尾
`server.py` event_stream 主循环 **L551–L590**
- **L553–L560** `while not task.done()`：`queue.get()` 0.25s 超时轮询 → `drain_event()` **L535–L549**：
  - L539–L540 `token.delta` → `yield sse("delta", {"token": ...})` —— **逐字下发**
  - L541–L548 `tool.result`(product_search_tool) → `hits.extend(...)`（多轮检索累加）
- L562–L565 task 结束后排空队列（最后几个 token 不丢）
- **L566** `result = await task`（取 handle_intent 返回值；异常在此抛出）
- **L567–L574** `SubmitIntentResponse(final_text, recommendations=_to_recommendations(hits), model, degraded=False)`
  → `yield sse("final", resp.model_dump())`
  - `_to_recommendations()` **L169–L200**：按 goods_id 去重取最高分 → 按分排序 → **截断 4**（第 2 道钳制）
- L575–L578 异常 → `yield sse("error", {message})`，连接正常收尾
- L579–L583 finally：退订 + 取消未完成任务
- **L585–L590** `StreamingResponse(media_type="text/event-stream", headers={"X-Accel-Buffering":"no"})`

> handle_intent 的收尾（与 BP25 并行发生）：`orchestrator.py`
> L202 `_guard_final_text`（L4 输出审核，只脱敏不阻断，L136–L148）→
> L207 `bus.publish("final.result")` → L208 写语义缓存 →
> finally L219 `sessions.persist()`（AgentState 落盘）+ L220 `_record_conversation()`（对话流水+事件轨迹入库，L285–L337）+ L231 `ShoppingContext.reset(token)`。

---

## 5. 阶段 E：Java 回流（BP26–BP29）

### BP26 delta 透传（每个 token 都走一次）
`AgentGateway.java` **L131** `onDelta.accept(payload)`
→ `WxAgentController.java` **L224–L234** `emitter.send(event().name("delta").data(deltaJson))`
→ nginx（BP6，buffering off）→ 浏览器。
send 失败 → L232 抛 `ClientDisconnectedException` → Gateway L157–L159 **不计熔断**直接上抛
→ Controller L240–L243 只 complete。

### BP27 final 规范化
`AgentGateway.java`
- **L133** `normalizeReply(MAPPER.readTree(payload), ...)` → **L226–L243**：
  snake→camel（shopping_session_id→sessionId、final_text→finalText…）；
  L232–L234 识别 FastAPI 错误体 `{"detail":...}` 提前抛
- `parseRecommendations()` **L246–L274**：**L253 截断 4**（第 3 道钳制）；L256–L258 goods_id≤0 丢弃；
  pic_url→picUrl、retail_price→retailPrice…
- L148–L154 error 事件 / 无 final → IOException
- **L155** 成功清零熔断失败计数；L160–L162 失败 `recordFailure()` **L198–L205**（60s 内 5 次 → 开路 30s）
- finally **L163–L168**：释放在途名额 + `conn.disconnect()`

### BP28 persistTurn：主库校验 + 落库（唯一认识主库的环节）
`WxAgentController.java` **L237** → `persistTurn()` **L311–L415**
1. **L316–L324** 写用户消息 → `leomall_agent_message`
2. **L327–L341** 写助手消息：finalText 截 2000（L334）、model/latencyMs/degraded；
   L341 MyBatis 回填自增 `messageId`
3. **L349–L393** 推荐逐条校验：
   - L351 rank≥4 break（第 4 道钳制）
   - **L360** `goodsService.findById(goodsId)` —— 回 MySQL 主库
   - **L362–L364** 不存在 / 不在售 / 已删除 → **静默丢弃**（防 Agent 幻觉/下架商品）
   - L368–L379 写推荐快照 `leomall_agent_recommendation`（名称/图片/价格取**主库**值，score 取 Agent 分，clicked=false）
   - L382–L392 组装前端卡片（recommendationId=快照主键，字段与 H5 recItem 一一对应）
4. **L397–L402** 会话摘要 patch：turnCount+1 / lastQuery / model
5. **L405–L414** data = {sessionId, messageId, reply, recommendations, latencyMs, model, degraded, addTime}

### BP29 done 下发 + 释放守卫
`WxAgentController.java`
- **L238** `sendEvent(emitter, "done", JacksonUtil.toJson(ResponseUtil.ok(data)))` → **L268–L274**（吞 IO 异常）
- **L239** `emitter.complete()`
- **L251** finally `agentChatGuard.release(userId)`（并发计数 -1）
- 其它异常：L244–L249 error 802 + complete

---

## 6. 阶段 F：H5 回流渲染（BP30–BP35）

### BP30 前端读流循环
`h5/src/api/agent.js` **L179–L228**
- L179–L180 `res.body.getReader()` + TextDecoder
- **L184** `await reader.read()`；L186 重置空闲计时；L187 `decode(value, {stream:true})`（中文跨块安全）
- L189 CRLF 归一化；**L192–L194** 按 `\n\n` 切帧
- **L195** `parseSseFrame(block)` **L49–L64**（event:/data: 解析，多行 data 用 \n 连接，心跳注释忽略）
- L198–L204 单帧 JSON 坏数据只跳过不炸流
- **L205–L209** `delta` → `onDelta(payload.token)`（回到 BP4 的回调）
- **L210–L212** `done` → `final = payload`，跳出循环
- L213–L216 `error` → 抛错（挂 errno）
- L221 无 done 视为协议异常；L223–L227 done 里 errno≠0 也按失败抛
- finally L231–L241：清定时器/监听器 + `reader.cancel()` 释放连接

### BP31 逐字渲染（每个 token）
`index.vue` **L340–L346** 回调：turn 校验 → `live.content += token` → `scrollToBottom()` **L220–L227**（$nextTick 后 scrollTop=scrollHeight）
模板 L68–L71：content 非空后「思考中…」消失，气泡逐字增长。

### BP32 done 收尾渲染
`index.vue` **L347–L356**
- L347 turn 校验（旧轮次直接丢弃结果）
- **L350–L353** `data.sessionId` 落地：`this.sessionId` + localStorage（首轮新建会话在这里被记住）
- **L355** `live.content = data.reply || live.content || '抱歉…'` —— **全量覆盖流式片段**（重试可能产生重复 delta）
- **L356** `live.recommendations = (data.recommendations||[]).slice(0,4)`
- 模板 **L73–L83**：recommendations 非空 → `<goods-card :goods="recItem(goods)" @click="goDetail(goods)">`；
  `recItem()` **L230–L238** 字段映射（goodsId→id 等）

### BP33 异常分支
`index.vue` **L357–L369**
- L359 `e.cancelled`（切会话/新会话/卸载主动中止）→ 静默返回
- L361 旧轮次异常丢弃
- L362–L364 **已收到过 token**：保留半截文字 + `pushSystem(errorMessage(e))`（**L298–L307**：501→重登录 / 506→新会话 / 502→服务不可用 / 超时→稍后再试）
- L366–L368 **一个 token 都没收到**：`messages.pop()` 移除占位 → `await this.sendLegacy(text)`（→ §7 同步兜底）

### BP34 finally 解锁
`index.vue` **L371–L379**：只清自己的 streamAbort（L373）；`turn === this.turnSeq` 才 `sending=false`（L375–L377）；scrollToBottom。

### BP35 点推荐卡（后续动作）
`index.vue` `goDetail()` **L437–L452**
- L441 `agentClick({recommendationId})` → `POST /agent/click` → `WxAgentController.click()` **L502–L514**
  → `recommendationService.markClicked(id, userId)`（写 clicked=1，供管理端转化统计）
- L448–L449 收起面板（防 z-index 2200 盖住详情页）
- L451 `$router.push({name:'detail', params:{itemId:String(goods.goodsId)}})`

---

## 7. 同步兜底路径（流式通道不可用时）

`index.vue` `sendLegacy()` **L383–L413**（最多 2 次：506 失效会话自动换新重试一次；其它错误提示后 break）
→ `api/agent.js` `agentChat()` **L28–L36**（axios，timeout 60s，silentError）
→ `request.js` 拦截器（BP5 附注）
→ nginx 同一 location（**此路径受 nginx 20r/m IP 限流**，conf L33）
→ `WxAgentController.chat()` **L98–L152**：DeferredResult(55s) + 同样的 501/401/803/802 快速失败 + 同一线程池
→ `doChat()` **L155–L170** → `AgentGateway.chat()` **L76–L95**：`postJson("/commerce/intents", ...)` **L277–L294**（Accept: application/json）
→ `server.py` `submit_intent()` **L406–L475**：
  - local_fallback 分支 L418–L427
  - 无队列直跑 L437–L464：**进程内幂等**（指纹=会话+问句 sha256，L79–L106；30s 窗口命中复用、处理中 409）
    → `_collect_hits()` **L203–L231**（订阅→await handle_intent→drain tool.result）
  - 有队列 L467–L475：`_enqueue()`（Redis SETNX 幂等，L668–L700）+ `_await_result()`（L703–L727）
→ 回程与主路径共用 `normalizeReply` + `persistTurn`，一次性 `ResponseUtil.ok(data)`
→ `sendLegacy` L394–L398 push 完整 assistant 消息（无逐字过程）。

---

## 8. 关键横切机制速查

| 机制 | 位置 | 要点 |
|---|---|---|
| 身份链 | request.js L31 / agent.js L156 → Resolver L45 → Gateway L214 | X-Leomall-Token(JWT)→userId→buyer_id，前端不可伪造 |
| 服务间鉴权 | Gateway L308–L311 → server.py L280–L292 | X-Internal-Token，不一致=401→802 |
| 三层限流 | nginx L92–L94（IP）/ Guard L55–L85（userId）/ llm.py L79（模型成本） | 由外到内分工不同 |
| 超时阶梯 | nginx 90s > SseEmitter/DeferredResult 55s > Gateway 读 60s(默认) > 前端空闲 120s | 注释宣称 45s，代码默认值实为 60000ms（见 §9-2） |
| 推荐上限 4 | tool L75 → server L199 → Gateway L253 → Controller L351 → 前端 L356 | 五道钳制 |
| 熔断 | Gateway L184–L205 | 60s 内 5 败开路 30s，客户端断开豁免 |
| 竞态控制 | index.vue turnSeq L331/L342/L347/L361/L375 | 切会话后旧流回调/结果/异常/finally 全部失效 |
| 事件双订阅 | eventbus L118–L122 | SSE 队列 + trace 队列互不影响 |
| 商品卡旁路 | tool L137 → server L541–L548 → final.recommendations | 不经模型文本，防幻觉；Java 再回主库校验 |

## 9. 阅读中发现的两处口径问题（不改代码，仅记录）

1. **超时口径不一致**：`WxAgentController.java` L77 注释称网关读超时 45s，nginx conf L15/L110 也写 45s；
   但 `AgentGateway.java` L60–L61 的代码默认值是 **60000ms**。若部署配置未显式覆盖
   `leomall.agent.read-timeout-ms`，实际阶梯为 nginx 90s > BFF 异步 55s > 网关读 60s——
   55s 的 SseEmitter 会先于网关读超时触发，注释与实现应对齐。
2. **队列模式下推荐丢失**：`server.py` L466–L475 队列路径返回的 SubmitIntentResponse 不含
   recommendations（注释也承认「推荐结果由 BFF 侧按 reply 中的商品名兜底展示」，但
   WxAgentController 并没有按商品名兜底的实现）。当前 P0 默认不启用 Redis 队列所以未暴露；
   启用队列前需要补齐这条路径的商品卡回传。