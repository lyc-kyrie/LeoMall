# LeoMall Agent 端缺陷分析与优化建议（2026-12-17 复核）

> 范围：`agent/` 全部核心源码、测试与 `docs/AGENT-REVIEW.md`（2026-11-25）逐项复核。
> 验证：`uv run pytest -q` 当前为 **288 passed, 2 skipped**（测试全绿，但缺少装配级/端到端断言，掩盖了下面的接线缺口）。

整体评价：分层、端口适配器、降级诚实度、注释与单测基础都明显好于一般教学项目；当前最大的问题不是“缺少模块”，而是**模块写好了但生产装配没接上**，以及**错误语义、并发、推荐链路契约**存在链路级漏洞。

---

## 一、高优先级（P0：正确性 / 稳定性 / 安全）

### P0-1 业务工具完全绕过 Harness 护栏（旧评审 H1 仍未修复）

**定位**
- `app/application/agents/search_agent.py` `_resilience()`（L54-55）只返回 `ToolResilienceMiddleware`；`build_tools()`（L57-82）产出的 `product_search_tool` / `category_insight_tool` / `web_search_tool` 都只挂这一层。
- `app/application/agents/trade_agent.py` `_resilience()`（L58-59）同样只有韧性中间件。
- `app/application/agents/main_agent.py` L126-161 中，业务工具直接复用上述工厂的 `build_tools()`；`HarnessToolMiddleware` 只挂在 `task_dispatch`、`remember_preference_tool`、`forget_preference_tool` 上。

**后果**
1. `content_filter.py` 的 L3 提示词注入过滤对 `web_search_tool`、`product_search_tool` 的返回不生效——而网页正文、商品标题/简介正是第三方可控内容，威胁模型指向的入口反而裸奔。
2. `assertions.py` 为 `product_search_tool` / `category_insight_tool` 定义的 Schema 断言、`SequencingTracker` 的前置校验、`LoopDetector` 的循环检测，对最常见的检索工具全部是死代码。
3. 未来若打开 `ENABLE_TRADE_TOOLS=1`，`create_order_tool` 的“先检索再下单”硬拒也不会生效。

**优化**
- 把共享的 `sequencing`、`loop_detector`、`bus`、`harness_enabled` 下发到 `SearchAgentFactory` / `TradeAgentFactory`（与 `throttle` 同模式）；
- 两工厂的 `_resilience()` 按“外 Harness、内 Resilience”顺序挂链；
- 新增装配级测试：从 `MainAgentFactory.build()` 取 `Toolkit`，断言每个业务工具的中间件链都包含 `HarnessToolMiddleware`。

### P0-2 同会话并发无互斥，AgentState 与对话记录存在覆盖竞态（旧评审 H2 仍存在）

**定位**
- `app/application/agents/orchestrator.py` `handle_intent()` 全程没有按 `shopping_session_id` 加锁；
- `app/application/agents/main_agent.py` `SessionRegistry.get_or_create()`（L192-197）非原子；
- `app/infrastructure/persistence/sql/repositories.py` 的 `SqlSessionStore.save()` 是 `merge` 全量覆盖写；`touch_session()`（L111-122）先 `get` 再 `add`，首次并发会撞主键；`append_turn()`（L124-142）用 `max(turn_index)+1`，并发可能撞号且无唯一约束。

**后果**
同会话两条不同问句并发（前端连点、双开页、SSE+sync 混用）会同时驱动同一个 Agent 实例：上下文交错、`persist()` 互相覆盖、last-write-wins 丢掉整轮历史；对话流水还可能因 `touch_session` 抛 `IntegrityError` 导致整轮记录全部丢失（`_record_conversation` 一个 try 包了全部步骤）。队列模式下多 worker 会升级为跨进程竞态。

**优化**
- 进程内增加按 `session_id` 的 `asyncio.Lock`（带 TTL/LRU 的锁表），覆盖 `get_or_create` + 整轮执行；
- `agent_session_states` 增加 `version` 列，`save` 用乐观锁（`where version = expected`）并在冲突时重读/重试；
- 队列模式按 `session_id` 哈希路由到固定消费分片，或至少保证同会话任务串行；
- `touch_session` 改 upsert / `merge`；`append_turn` 改为事务内一次性写入 buyer+agent 两轮，并给 `(session_id, turn_index)` 加唯一约束。

### P0-3 编排层吞掉所有异常，队列重试/状态机/错误语义全部断裂，且 L4 审核被绕过（H3 + 新发现）

**定位**
- `orchestrator.handle_intent()` L210-216：`except Exception` 把异常转成 `f"[error] {err}"` 作为正常返回值；
- `app/worker.py` L51-75：`handle()` 依赖 `handle_intent` 抛异常来标记 `failed` 并触发队列重试；由于编排层吞掉异常，worker 实际永远走 `state="done"` 并 ack，消息不会重投、不会进死信；
- `server.py` L639-642：SSE 异常路径直接 `yield sse("error", {"message": str(err)})`，把内部异常原文下发；
- 同步/队列返回体中 `degraded` 仍为 `False`，异常被伪装成成功结果；同步幂等逻辑还会把 `[error]` 结果缓存 30 秒（旧评审 M4）。

**后果**
瞬时故障后用户收到 `[error] ...`（可能包含内部 URL、DSN、SQL 片段），HTTP/任务状态却是成功；队列不会重试，运维指标也看不到失败率。L4 `output_guard` 只挂在成功路径，恰好在最需要脱敏的错误路径失效。

**优化**
- 编排层区分业务结果与执行异常：定义 `SubmitIntentOutput(ok, error_code, user_text, degraded)` 或抛出专用异常；`final.result` 只在成功时发，失败发 `error` 事件；
- `error` 对外统一为通用文案（如“服务暂时不可用，请稍后重试”），原始异常只进日志与事件轨迹；错误文案也必须经过 `audit_output`；
- worker 根据 `ok` / 异常设置 `failed` 且不 ack（可重试错误）或直接进死信（不可重试错误）；
- 同步幂等只缓存成功结果，`[error]`/失败不缓存；`degraded` 如实反映本地降级、错误或模型回退。

### P0-4 商品卡旁路采集与模型最终推荐不一致（新发现）

**定位**
- `app/application/tools/product_search_tool.py` L137-146：每次 `product_search_tool` 调用，无论是否被模型采纳，都会把原始 `hits` 发到 `tool.result` 事件；
- `server.py` `_collect_hits()`（L204-231）和 SSE `drain_event()`（L599-613）把本轮**所有** `product_search_tool` 调用的 `hits` 全部累加；
- `_to_recommendations()`（L170-201）按 `score` 去重排序后取 4 条。不同召回策略（embedding 余弦、rerank 分数、keyword 词数）的 score 不可比；主/子 Agent 按偏好（尤其 `dislike` 黑名单）筛选掉的候选，原始事件里仍然存在。

**后果**
买家看到的商品卡可能不是模型文字里推荐的那几件：探索性检索召回但被模型判定无关的商品、命中 `dislike` 的商品仍可能出现在推荐卡里；并行多个子任务的结果也会被混合排序。

**优化**
- 让模型/子 Agent 输出结构化 `recommended_goods_ids`，或新增 `commit_recommendations(goods_ids, reasons)` 工具（服务端校验 `goods_id` 必须来自本轮召回），仅对“最终采纳”的商品发布商品卡；`product_search_tool` 的事件加 `call_id`，服务端按 `call_id` 取最终选中的那组；
- 在检索链路（`CatalogSearchUseCase` 或工具入参层）把 `dislike` 偏好做成硬过滤/黑名单排除，而不是只依赖提示词；
- 至少先把“未选中却上卡”的情况加测试覆盖。

### P0-5 队列模式丢失流式输出与商品卡（新发现）

**定位**
- `server.py` `submit_intent_stream()` L568-572：`task_queue is not None` 时直接调用 `submit_intent(body)`，只 `yield final`，无 `delta` 流；
- `submit_intent()` L530-539 队列分支只返回 `final_text`，不收集 `hits`，`recommendations` 恒为空；
- 代码注释也承认“BFF 侧按 reply 中的商品名兜底展示”。

**后果**
生产环境一旦配置 `REDIS_URL` + `QUEUE_ENABLED=1`，流式导购退化为一次性返回，商品卡全部消失，与 P0-4 叠加后用户体验明显回退。

**优化**
- 队列模式也要允许 API 进程订阅事件：worker 事件经 Redis 背板转发到 API 总线，SSE 端点按 `session_id` 正常消费 `token.delta` / `tool.result`；
- `TaskStatus` 或 worker 结果中保存本轮 `hits` / `recommendations`，同步/异步接口都能返回；
- 补一条“队列开启 + SSE + 推荐商品卡”的端到端测试。

### P0-6 幂等键缓存失败结果（旧评审 M4 仍存在）

**定位**
- `server.py` `_enqueue()` L732-764：SETNX 幂等键 TTL 600 秒，任务失败后不删除；
- `_await_result()` L767-791：查到 `failed` 直接返回旧错误；
- 同步路径 `_sync_idem_finish()` 会在 `final_text.startswith("[error]")` 时仍缓存 30 秒。

**优化**
- 任务置为 `failed` 时删除对应 `idem` 键；生成失败结果时不调用 `_sync_idem_finish(fp, result)`；
- 区分“正在处理中”与“已完成/失败”状态，失败后允许同一问句重新提交。

### P0-7 语义缓存不随商品目录变更失效，命中还会丢商品卡（旧评审 M3 + 新发现）

**定位**
- `app/infrastructure/cache/semantic_cache.py`：`namespace` 只有模型名 + prompt 指纹（`composition.py` L161-168）；`scope` 只有偏好指纹；不包含商品快照版本；
- `remember()` L150-169 只保存 `reply`，不保存本轮 hits；`orchestrator._lookup_cache()`（L251-269）命中后直接返回文本，不产生商品卡事件。

**后果**
商品改价、下架后，24 小时 TTL 内语义缓存仍可能返回旧价格/旧商品；重复提问命中缓存时买家只看到文字，没有可点击商品卡。

**优化**
- 将商品快照版本（文件 mtime + size / hash，或导出脚本写入的 `catalog_version`）加入 `namespace` 或 `scope`，并作为 `reload()` 后主动失效依据；
- 缓存条目增加 `hits` 字段，`lookup` 返回文本 + 商品卡，命中路径通过 `final.result` 或 `recommendations` 一并下发；
- `scope` 在 lookup 与 remember 之间只计算一次，避免偏好中途变化导致写错桶。

---

## 二、中优先级（P1：体验 / 成本 / 可靠性）

### P1-1 Token 预算四档实际只有三档，fallback 档未实现（旧评审 M1）

**定位**
- `app/infrastructure/budget.py` 定义了 `exhausted` / `resolve_model` / `FALLBACK_NOTICE`，全仓无调用（仅测试引用）；
- `app/infrastructure/llm.py` `_invoke_upstream()` L126-138 只判断 `tier != "main"` 就切备用模型，剩余 <5% 仍继续调 LLM；`lite` 与 `minimal` 只差一条 hint；
- 备用模型是裸 `OpenAIChatModel`，绕过瞬时错误重试（注释已承认）。

**优化**
- 在 `_invoke_upstream` 入口检查 `get_budget().exhausted`，命中则抛 `BudgetExhausted`，由编排层用已收集的工具结果生成确定性收尾回复（复用 `FALLBACK_NOTICE`）；
- 增加 `llm_lite_model` 配置并用 `resolve_model` 路由；
- 给备用模型补一层轻量重试，并补预算降级的端到端测试。

### P1-2 偏好记忆在撤回/上下文压缩后失效（新发现）

**定位**
- `orchestrator._build_inputs()` L470-501 只在 `rendered != _injected_preferences[session_id]` 时注入 hint；偏好被 `forget_preference_tool` 删除后没有“撤回提示”，旧 `<buyer-preferences>` 仍留在模型上下文里，模型可能继续遵守已删除的忌口；
- `_injected_preferences` 永不清理；上下文压缩后旧 hint 可能被摘要丢弃，但由于指纹未变，后续轮次不会重新注入。

**优化**
- 偏好变化时注入一条显式更新提示：“以下为最新偏好，此前 `<buyer-preferences>` 已失效”；撤回时注入“该偏好已撤回，不再作为约束”；
- `context.compressed` 发生后清空该会话的 `_injected_preferences`，下一轮强制重注入；
- 将偏好变更同步写入压缩摘要的事实清单。

### P1-3 队列 pending 不回收、事件背板断连不重连、事件队列无界（新发现）

**定位**
- `redis_stream_queue.py` `claim_stale()`（L198-215）全仓无调用，且只处理 `_STREAM` 不处理 `_LARGE_STREAM`；`consume()` 只读 `>` 新消息，worker 崩溃后 pending 消息永远不重投；
- `server.py` `_forward_remote_events()`（L295-305）捕获异常后只打日志并结束任务，没有重连循环；
- `eventbus.py` 所有订阅队列为无界 `asyncio.Queue()`；每产生一个 `token.delta` 就 `asyncio.create_task(backplane.publish)` 广播一次 Redis。

**优化**
- `consume()` 定期执行 `XAUTOCLAIM`（两条流都处理）或读 pending 的 `0` 位消息，回收超过 idle 的任务；
- 背板监听改为带指数退避的 reconnecting 循环；
- 事件队列设置 `maxsize` 并制定背压/丢弃策略（慢消费者不能无限吃内存）；token 做小批量合并（如 20-50ms 或每 N 个 token）再走 Redis 广播。

### P1-4 检索硬约束后置 + 固定 top20 召回，严格预算/类目下容易假空（新发现）

**定位**
- `catalog_search.py` `_RECALL_TOP_N = 20`（L41），先向量 top20 召回，再在 `execute()` L121-141 做 `category_id`/价格/新品/热卖硬过滤；过滤后直接截断，不补召回。
- `HttpReranker`（`http_reranker.py`）和 `web_search_tool` 每次新建 `httpx.AsyncClient`，无连接复用；`category_insight_tool` 的 `top_k` 未做上限钳制。

**后果**
预算很紧或类目很小众时，满足条件的商品可能不在 top20 里，返回空列表；模型只能回复“没有合适的”，而实际上有货。大量请求时新建 HTTP 客户端也增加延迟。

**优化**
- 把 `category_id`、价格区间、上下架、新品/热卖做成 Qdrant filter 或扩大召回（如 `max(20, top_k * 5)`）；
- 硬过滤后不足 `top_k` 时自动做一次关键词兜底或放宽约束，并把 `filtered_out` 如实回传；
- HTTP 客户端复用（模块级/依赖注入 `AsyncClient`）；`top_k` / `max_results` 做上限钳制。

### P1-5 目录热加载与向量索引脱节（旧评审 M5 仍存在）

**定位**
- `server.py` L326-338 定时 `product_repo.reload()` 只刷新 JSON 目录；`QdrantProductIndex` 仅在 `composition.py` 启动时 `bootstrap_product_index` 建一次；worker 进程连 JSON 热加载都没有；
- settings 注释提到的“管理端手动重建索引”入口不存在。

**优化**
- `reload()` 后比对商品指纹，变化时增量 embed + upsert，删除消失点；提供带内部 token 的 `POST /admin/index/rebuild`；
- worker 同样挂载 refresher，或把目录加载集中到共享存储/版本号并检测变化。

### P1-6 流式重试会让前端拼出重复文本（新发现）

**定位**
- `orchestrator._reply_with_retry()` L339-370：第一次尝试已向 `token.delta` 推送部分文本，遇到瞬时错误后 `inputs=[]` 重新跑，再次推送同一轮文本；没有通知前端清空已累计的 buffer。

**优化**
- 重试前发 `stream.reset`（带 `attempt` / `sequence`）事件，SSE 透传，前端清空累积文本后再接收；或 token 事件携带递增序号，前端按序号覆盖。

### P1-7 漂移检测四类信号只接线一半（旧评审 M2 仍存在）

**定位**
- `composition.py` L227 `DriftDetector()` 未注入 `judge`，LLM 终审永远不执行；
- `orchestrator._check_drift()` L426-449 调 `check(session_id)` 未传 `blacklist_hits`，偏好丢失信号死路；
- `_observe_for_drift()` L406-424 调 `observe_action` 未传 `tokens`，成本失控信号死路。

**优化**
- 装配轻量 judge 模型；检查前读取买家 `dislike` 并匹配最近候选文本；从预算账本增量取 token 传入；如果短期不启用，删除/明确标注为实验代码，避免“看起来有护栏”。

### P1-8 会话/护栏状态只增不减（旧评审 M6）

**定位**
- `SessionRegistry._agents`、`orchestrator._injected_preferences`、`SequencingTracker._called`、`_loop_detector` 分桶均无 TTL/LRU 淘汰（`LoopDetector` 每轮 reset 但异常路径/未进入 finally 前仍可能残留）。

**优化**
- `SessionRegistry` 加 LRU 上限 + 空闲 TTL，淘汰前 `persist`；同时清理 injected_preferences / sequencing / loop 的同会话条目；给 `_called` 加长度上限或会话级 TTL。

### P1-9 多实例限流缺失（旧评审 M7）

**定位**
- `GatewayThrottle` 是进程内信号量；`RedisCache.zadd_and_count()` 已写好但全仓无调用；`breaker_shared` 默认 0。

**优化**
- 实现 Redis 滑窗 + 分布式信号量版本的 `GatewayThrottle`（复用 `zadd_and_count`），装配根按 Redis 可用性选择；多实例部署前必须落地，否则 N 副本等于 N 倍上游并发/速率。

---

## 三、低优先级与工程化（P2）

1. **本地降级路径质量问题（旧评审 L6 + 新发现）**：`server.py` `_local_recommend()` 不读买家 `dislike` 黑名单；`_expand_query()` 的正则会把任意裸数字删掉（如「5件套」→「件套」）；无会话历史、无事件轨迹入库、无同步幂等保护。建议只匹配预算短语，并把偏好过滤接入降级检索。
2. **提示词/工具描述残留跨境口径（旧评审 L5）**：`web_search_tool.py`、`category_insight_tool.py` 的 docstring 与 `knowledge/*.md` 仍写“跨境政策/关税/美国免税额度”，与主提示词“不要提及运费关税”冲突；`task_dispatch_tool.py` 的 docstring 要求 demands 必含“买家偏好/收货地址”，与主提示词“偏好无需转达、系统自动注入”冲突；`subagent_type` 的 `Literal` 仍暴露已停用的 `trade_agent`。应清洗文案，并在 `allow_trade=False` 时从 schema 隐藏 trade_agent。
3. **输入校验与安全细节**：`SubmitIntentRequest` 的 `raw_query` / `buyer_id` / `session_id` 无 `max_length`，可被超长文本放大 token 成本；内部 token 用 `!=` 比较（改 `hmac.compare_digest`）；WS 首包认证没有超时限制；会话/偏好/对话日志含 PII 但无保留期与清理任务。
4. **瞬时错误判据与重试安全（旧评审 L2）**：`transient.py` 纯文案子串匹配，业务异常文案含 `"429"` / `"timeout"` 会被误重试；优先按异常类型/HTTP status_code 判断，文案匹配仅作兜底，并对非幂等操作限制重试。
5. **Windows 下 worker 无法启动（旧评审 L3）**：`worker.py` L47-49 的 `loop.add_signal_handler` 在 Windows Proactor 循环抛 `NotImplementedError`，本机调试队列模式会挂，需 try/except 回退 `signal.signal`。
6. **可观测性与测试缺口**：`/metrics` 目前只有 HTTP 计数，缺少 LLM 调用耗时/token、工具错误率、缓存命中率、队列深度、活跃会话数；建议增加计数器/直方图。测试需要补装配级用例（工具中间件链、队列模式 SSE+商品卡、同会话并发、语义缓存失效、错误路径脱敏），否则「单测全绿、生产断链」会再次发生。

---

## 四、建议修复顺序

1. **第一批（1-2 天，止血）**：P0-1 Harness 接线、P0-2 会话锁+乐观锁、P0-3 错误语义与脱敏、P0-6 幂等失败结果；补三条装配/并发回归测试。
2. **第二批（业务正确性）**：P0-4 推荐商品卡选择契约（模型选中/服务端校验）、P0-5 队列模式 SSE+商品卡、P0-7 缓存目录版本与 hits。
3. **第三批（体验与成本）**：P1-1 预算 fallback、P1-2 偏好撤回/压缩一致性、P1-4 检索过滤前置、P1-6 流式 reset。
4. **第四批（可靠性与运维）**：P1-3 pending 回收/背板重连/事件背压、P1-5 索引同步、P1-7 漂移接线、P1-8 内存淘汰、P1-9 分布式限流、P2 清理与可观测性。

**验收底线**：对以上每一项补可自动回归的集成测试，尤其是“从 `build_container()` / `MainAgentFactory.build()` 产物出发”的装配级断言，以及“Redis 队列开启时仍能流式输出且带商品卡”的端到端用例。
---

## 五、修复进展（2026-12-17 当日）

- **P0-1 ～ P0-7 已修复**：见 `agent/tests/test_p0_fixes.py`，全量回归通过。
- **P1-1 ～ P1-9 已修复**：预算耗尽确定性收尾与 lite/minimal 模型路由；偏好撤回/更新提示与压缩后重注入；Redis 队列 pending 回收、事件总线有界背压与 token 批量 SSE（新增 `reset` 事件）；检索前置过滤关键词补齐与客户端复用/参数护栏；商品索引增量同步（`ProductIndexSynchronizer` + 管理端重建接口）；漂移检测装配（轻量 judge、dislike 黑名单扫描、token 增量）；SessionRegistry LRU/TTL 与护栏状态上限及淘汰钩子；Redis 分布式限流 `RedisGatewayThrottle`。
- **P2-1 ～ P2-6 已修复**：本地降级保留规格数字/接入 dislike 过滤/同步幂等；提示词与工具描述清理、`trade_agent` 按开关从 schema 隐藏；DTO 长度校验、`hmac.compare_digest`、WS 首包 5s 超时校验、SQL 会话保留期清理（`CONVERSATION_RETENTION_DAYS`，默认 30 天）；瞬时错误按类型/状态码判断且写工具执行后禁止整轮重试；Windows worker 信号回退；轻量 `Metrics` 与 `/metrics` runtime 指标。
- **回归测试**：新增 `agent/tests/test_p1_p2_fixes.py`（18 个用例），当前 `uv run pytest -q` 结果：`317 passed, 2 skipped`。
- **遗留/需联调**：
  - SSE `reset` 事件已由 Agent 输出，但 Java BFF `AgentGateway.chatStream` 目前只处理 `delta/final/error`，会忽略 `reset`；前端要清空累积文本需 BFF 透传或前端适配。
  - PII 保留期清理目前仅覆盖 SQL 存储；`DATABASE_URL=file` 的 JSON 文件存储未实现。
  - 本地降级路径尚未补齐会话历史与事件轨迹入库。
  - 真实 Redis/Qdrant/LLM/Java BFF 端到端联调未执行，当前验证为单测与编译检查。
