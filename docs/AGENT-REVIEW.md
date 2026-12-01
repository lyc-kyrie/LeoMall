# LeoMall Agent 模块评审：亮点与不足

> 评审日期：2026-11-25
> 范围：`agent/` 全部应用源码（约 35 个核心文件已逐一通读），并交叉检索验证接线关系；未改动任何代码。
> 约定：每条问题给出定位（文件/行号以当前工作区为准）、原理分析与修改方案。与 `docs/AUDIT.md`（2026-11-23 全项目审计）互补，本文聚焦 Agent 模块内部设计质量。

---

## 一、模块事实概览

- 技术栈：Python 3.11 + FastAPI + AgentScope 2.x + SQLAlchemy(async) + Qdrant + Redis(可选)。
- 架构：DDD 四层（domain / application / infrastructure / presentation），`app/composition.py` 为唯一装配根，API 进程与 worker 进程共用同一份接线。
- Agent 拓扑：MainAgent（Leo，每会话一实例、状态落盘可恢复）+ SearchAgent / TradeAgent（每次派发新建、上下文隔离），通过 `task_dispatch`（SubAgent as Tool，`is_concurrency_safe=True`）实现同轮真并行；TradeAgent 在 leomall 集成下默认停用（`ENABLE_TRADE_TOOLS=0`），下单走商城原生流程。
- 检索链：embedding 召回(Qdrant, top 20) → rerank 精排 → 结构化硬约束过滤 → top 4 商品卡；降级链 `embedding_rerank → embedding_only → keyword_2gram`，`recall_strategy` 如实标注。
- 记忆：`remember/forget_preference_tool` 写路径 + orchestrator 每轮按相关性注入 `<buyer-preferences>` hint 读路径；dislike 全量保留不参与截断。
- 韧性：网关闸门（并发+起跑间隔）、模型退避重试+备用模型回退、编排层瞬时错误兜底重试、工具超时+三态熔断（可 Redis 跨实例共享）。
- 护栏：Schema/Sequencing 断言、循环检测、漂移检测、L3 工具输出注入过滤、L4 输出脱敏、请求级 Token 预算四档。
- 异步：Redis Stream 消费者组 + ack + pending 重投 + 死信 + 双流优先级 + SETNX 幂等；事件经 Pub/Sub 背板跨进程转发到 WS/SSE。
- 测试：`tests/` 22 个测试文件（domain/harness/缓存/队列/SQL/偏好/检索/幂等/并行），`eval/` 召回标注集 + 回归脚本，`scripts/` 含 locust 压测与 e2e 冒烟。

---

## 二、亮点

### 1. 分层与装配纪律（composition.py）
- 端口-适配器落地扎实：`SessionStore / ConversationStore / OrderRepository / PreferenceStore / TaskQueue / EmbeddingClient / ProductVectorIndex / Reranker` 全部是 domain 端口，SQLite / JSON 文件 / 服务型数据库切换只改装配根。
- API 与 worker 共用 `build_container()`，杜绝"两处各自 new 一套导致行为漂移"；全进程唯一的 throttle / sequencing / loop_detector / 熔断注册表由装配根下发，注释明确"各限一份等于没限"。

### 2. 多 Agent 编排的取舍清晰
- "默认单干、满足可并行/上下文隔离/链深才派发"写进提示词与工具 docstring，主 Agent 与子 Agent 持有同一批业务工具，避免为派发而派发。
- **偏好服务端注入**（task_dispatch_tool.py L54-72）：buyer_id 从 ContextVar 取，绕开"提示词要求模型把偏好抄进 demands"的软约束——模型漏抄不再静默降级；且只给 search_agent 注入、不给 trade_agent 注入（省 token、减少发挥空间），粒度考虑到位。
- 子 Agent 每次新建实例实现上下文隔离，中间过程经 EventBus 直达前端，主 Agent 只收结论。

### 3. "不配就降级"的全链路可用性设计
- 无 LLM 密钥 → 本地确定性推荐（预算正则 + 同义词扩展 + 关键词召回），链路零密钥可验收；无 Redis → 单进程直跑；无 Qdrant 服务 → 本地嵌入模式；rerank 失败 → 按向量分排序；建库/建表失败只告警不阻断启动。
- 每层降级都**如实标注**（`degraded` / `recall_strategy` / `model.fallback` / `cache.hit` 事件），不静默降级——这是同类项目里少见的诚实度。

### 4. 弹性工程有大量实测痕迹
- `ThrottledChatModel`（llm.py）把闸门名额**持有到流耗尽**（`_release_after_stream`），修掉"async with 内 return 导致限流形同虚设"的经典错误；usage 在最后一个 chunk 上，读完再记账。
- 双层重试职责划分明确：模型层管建流阶段，编排层兜 SSE 流中间的限流（openai.APIError），判据共用 `transient.py` 一份标记表；重试时 `inputs=[]` 防止买家发言重复入上下文。
- 工具超时按类型分级（检索 15s / 订单 10s / 派发 180s），先在超时保护内收集全部 chunk 再对外 yield，不把半截流交给 Agent；三态熔断含半开探测，`SharedCircuitBreakerRegistry` Redis 故障时**放行**而非拒绝（不把可用性故障放大成事故）。
- `_safe_field` 兼容 `ChatResponse.usage.__getattr__` 抛 KeyError 的非标准实现——注释记录实测踩坑，可信度高。

### 5. 长期记忆的工程化细节
- dislike（黑名单）**不参与相关性截断**（preference_selector.py）：把"漏掉黑名单是安全问题、漏掉 like 只是不够贴"这条定性判断落成了代码规则。
- 偏好作为 hint 消息注入而非拼进 system prompt，保护 Prompt Cache 稳定前缀；注入内容指纹去重，避免每轮重复填充。
- 撤回只做**精确 statement 匹配**，未命中把现存偏好回给模型重试，不假装删除成功；"不要塑料"vs"不要塑料包装"的误删风险被明确防住。
- buyer_id 一律从 ShoppingContext 取真实值，不信任模型入参（remember/forget 两个工具均是）。

### 6. 语义缓存的安全边界（semantic_cache.py）
四重失效机制齐备：按 buyer 分桶（防跨买家泄露）、偏好指纹入桶 key（撤回偏好后旧回复作废）、模型名+提示词指纹入 namespace（改 prompt 后旧缓存作废）、写操作/上下文依赖问句正则排除 + 有历史不命中 + error 回复不入缓存。注释多处标注"实测踩过"，边界不是拍脑袋。

### 7. 过程可观测
类型化事件总线（12 种事件）+ 跨进程背板（origin 标识防 Pub/Sub 回环自投递）；护栏命中、熔断、降级、缓存命中、上下文压缩全部发事件；对话轮次与事件轨迹批量入库（token.delta 不入库控量）；OTel 按需启用、未配置近零开销。前端 EventTimeline 可直接回放 Agent 行为。

### 8. 队列削峰与幂等
Stream 消费者组 + 成功才 ack + pending 重投 + 投递超限进死信 + 解析失败直接死信不卡队列；长会话按轮数分到低优先流（xreadgroup 传参顺序实现优先级，简单有效）；同步直跑路径也补了进程内幂等（P3-10）；worker 优雅退出（停领新消息、等在途跑完）。

### 9. 安全基线
全端点统一 `X-Internal-Token`（含 WS 订阅）；未配 token 且非回环绑定**拒绝启动**；`/health` 与 `/health/detail` 分级暴露；订单读/取消强制 buyer_id 归属校验；密钥字段 `repr=False`、README 明确密钥注入纪律；L4 脱敏刻意收窄范围（product_id 属对外契约不脱敏），避免误伤正常回复。

### 10. 注释与测试文化
几乎每个非显然决策都有"为什么"注释（含对文档示例缺陷的修正记录，如模块级状态改为按会话分桶）；测试覆盖护栏、缓存、队列、SQL、偏好注入、幂等、并行等关键路径，且有召回评测标注集与回归脚本——不是只有 happy path 的演示工程。

---

## 三、不足（问题清单）

### 高优先级

#### H1. 护栏中间件接线缺口：业务工具完全绕过 Harness
- **定位**：`app/application/agents/main_agent.py` L117-151（业务工具直接用 `search_factory.build_tools()` / `trade_factory.build_tools()`）；`search_agent.py` L54-55、`trade_agent.py` L58-59（`_resilience()` 只含 `ToolResilienceMiddleware`）；Harness 只挂在 `task_dispatch` / `remember` / `forget` 三个工具上（main_agent.py L128-151）。
- **后果**（已 grep 全仓确认 `HarnessToolMiddleware` 仅此一处实例化）：
  1. **L3 提示词注入过滤对 `web_search_tool` / `product_search_tool` 的返回不生效**——而 content_filter.py 的威胁模型明确指向"网页兜底搜索正文、商品标题描述"这些第三方内容。防护装在了不产生第三方内容的工具上。
  2. `assertions.py` 的 `TOOL_REQUIRED_FIELDS` 为 product_search / category_insight / 订单三工具定义了 Schema 断言，但这些调用不经过 Harness，断言是死代码。
  3. `PREREQUISITES` / `HARD_REJECT_TOOLS`（create_order 必须先检索）永远不会触发——当前 trade 停用掩盖了问题，一旦 `ENABLE_TRADE_TOOLS=1`，写路径在无任何顺序护栏下裸奔。
  4. LoopDetector 只记录派发/记忆工具调用，`product_search_tool` 连续打转（最常见的循环形态）检测不到。
- **为何测试没发现**：`test_harness_middleware.py` / `test_harness_guards.py` 直接构造中间件单测，验证的是组件本身而非生产装配。
- **修改方案**：把 sequencing / loop_detector 实例下发到 search/trade 工厂（与 throttle 同模式），在两工厂 `_resilience()` 中按 `harness_enabled` 前置 HarnessToolMiddleware；补一条"从 `MainAgentFactory.build()` 产物断言每个业务工具中间件链含 Harness"的装配级测试。

#### H2. 同会话并发无互斥，AgentState 存在竞态
- **定位**：`orchestrator.handle_intent` 全程无 per-session 锁；`SessionRegistry.get_or_create`（main_agent.py L180-184）非原子；同步幂等只拦"同会话同一句话"。
- **后果**：同会话两条**不同** query 并发（前端连点、双开页面、SSE+sync 混用）会同时驱动同一个 Agent 实例：上下文交错写入、`persist()` 相互覆盖快照。队列模式多 worker 时升级为跨进程竞态（各自 restore → 各跑各的 → state_json last-write-wins，丢一整轮上下文）。`_await_result` 按 session 订阅等 `final.result`，同会话并发任务还可能拿到对方的结果。
- **修改方案**：进程内加 per-session `asyncio.Lock`（handle_intent 入口获取）；队列模式按 session_id 哈希路由到固定消费分片，或对 state_json 加版本号乐观锁、冲突时重读合并。

#### H3. 错误回复绕过 L4 输出审核直达买家
- **定位**：`orchestrator.py` L178-182——except 分支 `final_text = f"[error] {err}"` 直接返回，未经过 `_guard_final_text`；`server.py` SSE 路径 L508-510 同样把 `str(err)` 原样下发。
- **原理**：异常字符串可能包含内部服务 URL（httpx 报错带完整 URL）、DSN、SQL 片段等，恰是 output_guard 要脱敏的对象；"脱敏只挂在成功路径"使 L4 在最需要它的场景失效。
- **修改方案**：错误路径同样过 `audit_output`；更稳妥的做法是对外统一返回通用文案（"服务暂时不可用"），原始异常只进日志与事件轨迹。

### 中优先级

#### M1. Token 预算"fallback 档"未实现，四档实际只有三档
- **定位**：`budget.py` 定义了 `exhausted` / `resolve_model` / `FALLBACK_NOTICE`，grep 全仓无任何调用；`llm.py` L108-117 只判 `tier != "main"` 就切备用模型。
- **后果**：剩余预算 <5% 时仍继续调 LLM（与文档"不再调 LLM，用已有中间结果做规则兜底"不符）；lite 与 minimal 档仅差一条 hint。预算护栏在最该兜底的一档失守。
- **方案**：在 `_invoke_upstream` 入口判 `get_budget().exhausted`，命中则抛专用异常由编排层转规则兜底回复（复用 FALLBACK_NOTICE），或返回基于已有工具结果的确定性总结。

#### M2. 漂移检测四信号有一半没接线
- **定位**：`composition.py` L214 `DriftDetector()` 未注入 judge（LLM 终审死路）；`orchestrator._check_drift` L380 调 `check(session_id)` 不传 `blacklist_hits`（偏好丢失信号死路）；`_observe_for_drift` L367 调 `observe_action` 不传 `tokens`（成本失控信号死路）。
- **后果**：即便显式开启 `DRIFT_DETECT_ENABLED=1`，实际只有"目标遗忘 + 探索发散"两个纯计算信号在工作。组件能力与装配能力脱节，与 H1 同类。
- **方案**：装配根注入轻量模型 judge；`_check_drift` 前读取买家 dislike 列表并与最近候选文本匹配传入；`_observe_for_drift` 从预算账本增量取本轮 tokens。

#### M3. 语义缓存命中丢商品卡
- **定位**：缓存只存 `reply` 文本（semantic_cache.py L165）；命中路径不产生 `tool.result` 事件，`server.py` `_collect_hits` 收集不到 hits → `recommendations=[]`。
- **后果**：同一问题第二次问，买家拿到文字里点名商品却没有可点击的商品卡，体验回退；队列模式同步接口同样无 recommendations（代码注释已承认，属同一契约缺口）。
- **方案**：`remember` 时把本轮 hits 一并存入条目，命中时随 `final.result` 事件带出（新增 payload 字段），presentation 层优先取事件内 hits。

#### M4. 幂等键缓存失败结果，10 分钟内重试被旧错误挡住
- **定位**：`server.py` `_enqueue` L595-626——SETNX TTL 600s，任务 failed 后 idem 键不删除；`_await_result` 查到 failed 直接返回旧 error。同步路径 `handle_intent` 吞异常返回 `[error]` 文本，被 `_sync_idem_finish` 当成功结果缓存 30s。
- **后果**：上游瞬时故障失败后，用户按提示"稍后重试"同一句话，10 分钟内永远命中失败任务，重试通道被幂等保护误杀。
- **方案**：任务置 failed 时删除对应 idem 键；同步路径对 `final_text.startswith("[error]")` 的响应不调用 `_sync_idem_finish(fp, result)`（只释放 pending）。

#### M5. 目录热加载与向量索引脱节，"管理端重建索引"入口不存在
- **定位**：`server.py` L287-297 定时 `product_repo.reload()` 只刷新 JSON 目录；向量索引仅在启动时 `bootstrap_product_index` 建一次；settings.py L96 注释称"向量索引重建仍走管理端手动触发"，但 server.py 无任何重建端点，grep 全仓只有评测脚本调用 bootstrap。worker 进程连 JSON 热加载都没有。
- **后果**：新上架商品在向量召回下不可见（关键词降级路径反而可见），直到重启；下架商品靠硬过滤兜住属侥幸正确。多副本下 API 与 worker 目录版本还会分叉。
- **方案**：reload 后比对商品指纹，变化时增量 embed + upsert（CachedEmbeddingClient 已能省掉未变文本的费用）、删除消失的 point；补一个需内部 token 的 `POST /admin/index/rebuild`；worker 同样挂 refresher。

#### M6. 进程内会话状态只增不减（内存泄漏）
- **定位**：`SessionRegistry._agents`（每会话一个含完整上下文的 Agent）、`orchestrator._injected_preferences`、`SequencingTracker._called`（跨轮保留是有意设计，但从不淘汰）、`DriftDetector._traces` 虽有轮末 reset 但异常路径外均按会话累积。除 `_sync_idem_done` 外均无 TTL/LRU。
- **后果**：长期运行、会话量大的服务内存单调增长；Agent 实例还持有模型客户端等资源。
- **方案**：SessionRegistry 加 LRU 上限 + 空闲 TTL（淘汰前 persist）；配套淘汰 sequencing / injected_preferences 的同会话条目。

#### M7. 网关闸门与熔断的多实例语义不完整
- **定位**：`throttle.py` 注释承认"多实例部署需换 Redis 令牌桶（见模块二）"，但 `RedisCache.zadd_and_count`（为此写的滑窗计数）全仓无调用；`breaker_shared` 默认 0。
- **后果**：水平扩容后网关看到的是 N×并发、N×速率，限流保护随扩容失效——而这正是最需要限流的场景。
- **方案**：实现 Redis 版 GatewayThrottle（滑窗 + 分布式信号量），装配根按 Redis 可用性选择，端口语义不变。

### 低优先级

#### L1. 内部 token 比较非常数时间
`server.py` L254 与 `connection.py` L42 用 `!=` 比较密钥，存在理论计时侧信道。改 `hmac.compare_digest`。

#### L2. 瞬时错误判据纯文案子串匹配
`transient.py` 按 `"429"`、`"timeout"` 等子串判定，业务异常文案含这些词会被误重试（写操作场景值得警惕），网关新错误码会漏判。建议：先按异常类型/status_code 快路径，文案匹配只作兜底；对非幂等操作的重试加白名单。

#### L3. worker 在 Windows 上无法启动
`worker.py` L47-49 `loop.add_signal_handler` 在 Windows Proactor 事件循环抛 NotImplementedError。容器部署不受影响，但本机（Windows）调试队列模式会直接挂。方案：try/except 回退 `signal.signal`。

#### L4. 空结果判定依赖 JSON 序列化格式
`orchestrator._observe_for_drift` L366 用 `'"hits": []' in text` 判空，`json.dumps` 换分隔符或工具改输出结构即静默失效。应解析 JSON 后判 `len(data["hits"])==0`。

#### L5. 跨境概念残留与 leomall 口径冲突
`web_search_tool` / `category_insight_tool` 的 docstring 与示例仍是"跨境政策 / 关税规则 / 美国免税额度"，knowledge/ 目录同名知识文件亦然；而主提示词明令"不涉及运费关税、不要向买家提及"。工具描述会诱导模型检索并谈论被禁概念。trade_agent + order 域整套代码默认停用但仍在维护面上。建议：清洗工具 docstring 与知识库示例为国内导购口径；停用域代码移入明确的 legacy 边界或删除。

#### L6. 发号与降级路径的小口径问题
- `next_order_id` 用 count+1、`turn_index` 用 max+1（注释均已承认并发撞号风险，前者生产必须换序列/雪花）。
- `local_fallback` 确定性推荐**不读买家偏好**：dislike 黑名单在降级模式下失效，可能推荐用户明确拒绝的材质——与"漏掉黑名单是安全问题"的自家定性冲突，建议在 `_local_recommend` 里对 hits 做 dislike 关键词排除。
- 语义缓存 unsafe 正则含单字"它/这个/前面"，中文口语问句大面积误伤（方向安全但命中率受损），可改为词边界更明确的模式。

#### L7. 存储演进边界已声明但未落地
`bootstrap_schema` 用 create_all 而非 Alembic 迁移；SQLite 单写者 + API/worker 双进程写依赖 WAL+busy_timeout，高并发需换服务型数据库（注释已声明"本仓未验证"）。属已知债务，列出备查。

---

## 四、总体评价

这是一个**设计密度和工程自觉都明显高于平均水平**的 Agent 模块：降级诚实、边界注释带实测依据、记忆与缓存的安全语义想得很细、测试与评测配套齐全。最突出的系统性风险不是"缺设计"，而是**"组件写好了、装配没接上"**——护栏中间件（H1）、预算 fallback 档（M1）、漂移信号（M2）、分布式限流（M7）四处均属此类，且单测全绿掩盖了缺口。建议优先补**装配级集成测试**（断言生产 build 产物上每个工具/信号的实际生效链路），再按 H1 → H2 → H3 → M4 的顺序修复；这四项都不需要大改架构，改动面小、收益直接。