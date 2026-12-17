# KamaAgenticRAG 亮点分析与 LeoMall 智能导购助手落地方案

> 范围：对照阅读 `C:\Users\LIU\Desktop\LYCHome\KamaAgenticRAG-main`（backend 全量源码 + policies/configs + 前端 trace）与 `LeoMall/agent`（application / infrastructure / composition / prompts / knowledge / eval）。
> 结论先行：**KamaAgenticRAG 值得 LeoMall 借的是"机制化的边界与状态"——事实核对、工具预算与去重、结构化多轮条件、证据链、只读数据源策略——而不是它的手写 Agent Loop 本体。** LeoMall 基于 AgentScope 2.x 已经拥有协议层、上下文压缩、会话锁、语义缓存、队列与事件背板，直接照搬会退化；应把 Kama 的确定性护栏补进 LeoMall 现有中间件与编排层。

---

## 一、KamaAgenticRAG 是什么

围绕虚构支付公司 FlowPay 客服场景的 **Agentic RAG 教学项目**，分四个阶段逐步加能力，每个阶段是 `backend/src/flowpay/workflows/sN.py` 一个独立文件（只放编排、提示词、专有状态），下层能力在 `core/`：

| 阶段 | 工作流 ID | 能力一句话 |
|---|---|---|
| s1 朴素 RAG | `flowpay-document-rag` | 带最近两轮对话背景检索 1 次（top_k=10）→ 生成带来源的 Markdown，作为对照基线 |
| s2 自主检索 | `flowpay-agentic-rag` | 手写 Agent Loop，模型自选 `search_documents`（语义片段）或 `read_document`（按编号整篇读回），最多 3 次工具 / 5 次模型调用 |
| s3 多源调查 | `flowpay-multi-source-rag` | 文档 + 4 张只读表（支付/事件/投递/端点）+ 3 份日志（API 请求/投递尝试/平台事故），最多 8 次工具 / 10 次模型调用，按上一步查到的编号决定下一步 |
| s4 多轮协作 | `flowpay-multi-turn-rag` | 条件跨轮累积、缺项用 `ask_user` 显式追问、用户改口后旧结论作废并按新条件重查 |

工程外圈：PostgreSQL + pgvector 知识库（100 篇 / 712 块，集合不可变）、Ollama 嵌入 `qwen3-embedding:0.6b`（1024 维，revision 锁定 digest）、FastAPI + SSE 事件接口、独立事件日志表、benchmark 评测脚本。

---

## 二、KamaAgenticRAG 的亮点拆解

### 1. 分阶段能力阶梯 + "阶段即一等公民"

- 每个阶段自带 `id / version / card(StageCard{label, description, examples, reply_hint})`，`/api/meta` 返回给前端；`STAGE=s1..s4 make up` 可切换；`/api/sessions/{id}/stream` 把事件按 `seq` 回放。
- 阶段之间**不继承、不互相调用 `run`**，只共享 `core` 的能力接口（`AgentRuntime` 提供 `chat / toolbox / search_knowledge / query_sql / query_logs / read_document / field_values`）。好处是每一阶段的行为差异可对照、可评测、可单测（`tests/workflows/test_s1.py … test_s4.py` 共约 6 万字节）。
- `AGENTS.md` 明确约束：workflows 不创建 SDK/DB 客户端、不实现 HTTP/SSE/SQL/文件读取、"不得把整个教学循环藏进下层实现"；`core` 不依赖 workflows / router / bootstrap / scripts；已知结构不用 `dict[str, Any]`。

**为什么有效**：把"策略（怎么查、何时停、怎么问）"和"协议（tool_call_id 配对、参数解码、错误纠正）"彻底分层。策略改动只动一个 workflow 文件，协议正确性由 core 单测兜底。

### 2. 手写 AgentTurn：协议正确性收敛 + 输出自愈

`core/agent/turn.py` 把一轮 agent 抽象成 `think → perform → observe → accept`，每个环节只保证协议细节：

- `think()`：模型输出不合协议（工具调用被截断 `finish_reason != "tool_calls"`、空正文、多条 choice）时，把草稿 + 纠正要求（`correction_messages`）在剩余预算内回传重试；**纠正草稿不进成功检查点**。
- `perform()`：`ToolInputError`（参数校验失败）不抛异常，包装成可纠正的观察回填给模型；工具内部故障才上抛。
- `observe()`：原 `tool_call_id` 与 `assistant.tool_calls` 成对保留；同时收集本次工具返回里出现过的业务记录编号 `seen`。
- `accept() / pause() / give_up()`：正常回答 / 追问挂起（`status="waiting_user"`，检查点照常推进）/ 无资料直接放弃（不调模型、不推进检查点）。
- `Reply / Action / Observation` 是领域视图：`is_answer = not actions`；`Observation.annotate(note)` 可追加阶段附注（feedback）而不改工具原始 payload。

### 3. 提交前事实核对（`disputed`）——零模型成本的反编造护栏

`turn.py` 里 `RECORD_ID = \b[a-z]{2,6}_[A-Za-z0-9_]*\d[A-Za-z0-9_]*\b`（匹配 `pay_bg_001_0003` 这类业务编号，排除 `FP-4021` 之类错误码）：

- `seen` = 本轮所有工具返回中出现的编号 ∪ **用户在会话中自己给出过的编号**（`given_record_ids` 跨轮累计；只认 `role=="user"` 的消息，assistant 历史回答不算，防止模型"自证"）。
- `disputed(reply)`：回答里出现 `seen` 之外的编号 → 发出 `answer.disputed` 追踪事件 → 把编号清单作为系统消息回传："请改写回答：只引用工具实际返回的记录，或说明这一项无法确认。" → 返回 True 让循环继续重写。
- 预算只剩最后一次时不要求改写（否则模型没机会交任何答案）；纯文本比对，不额外调用模型。

**价值**：确定性、近零成本、可单测（`tests/workflows/test_agent_loop.py` 覆盖），直接堵住"编号/记录张冠李戴"这类最常见的 RAG 幻觉。

### 4. 双预算 + 统一工具额度 + 参数级去重 + 受控收尾

- `Budget(model_calls, tool_calls)`：`may_think()` / `has_tool_calls_left()` / `must_answer()` / `tools_available()` / `extend()`（只升不降，供执行中加码）；`spend_model_call` 越界直接 `RuntimeError` 暴露循环写错。
- **最后一次模型调用收走工具**：`think()` 在 `must_answer()` 时传 `tools=[]` 并附 `CLOSING`（"本轮工具预算已关闭，请根据已有信息直接回答并说明限制"）；`Reply.forced` 区分"模型自认够了"与"预算耗尽被要求收尾"，`StopReason(answered / budget_exhausted / need_user_input / no_evidence)` 写进检查点供评测与界面区分。
- **所有工具共用一份工具预算与去重集合**（s2/s3/s4 的 `claim()`）：`key = f"{tool}:{target.casefold()}"`，**零命中也计费**；重复查询、预算耗尽都作为"观察"文本回传模型（`"这个查询已经执行过，请使用已有结果或换一个条件"` / `"工具预算已耗尽，请说明已知结论和限制"`），而不是静默失败或硬中断。
- s4 的 `done` 去重集合跨轮写进检查点（`queried`），同一查询下一轮不再打库；条件改了 key 自然不同，重查不会被挡。
- 工具预算耗尽后的"能查的先查"提示："只缺其中一项时，先把查得动的查完，再带着已有结果去问"。

**价值**：把"不要重复搜 / 不要无限循环"从提示词祈使句变成**机制**；预算是可观测、可评测的成本上限（写入检查点 `model_calls / tool_calls`）。

### 5. 知识库证据链：不可变集合 + 溯源不占模型上下文

- **向量空间身份核对**：`same_vector_space(collection.build_config.embedding, embeddings.identity)` 比对 provider / model / revision / base_url / dimensions / request_options，不匹配直接 `ValueError`，绝不"悄悄检索成噪声"；嵌入端口 11434 参与身份（主机名 `127.0.0.1`/`host.docker.internal`/`ollama` 归一），digest 与配置 `revision` 不符拒绝启动。
- **集合不可变**：`building → ready` 后文档、分块、向量都不可改写；同 ID 同配置可重试，配置或内容不同拒绝，要新版本就建新集合。`mark_ready` 按 **每个文档的块数清单** 精确核对，不以总块数代替。
- **构建可续跑**：`missing_embeddings` 以 `embedding IS NULL` 为进度游标（进度在库里，不在内存）；`save_embeddings` 逐项核对文本 `text_hash` 与向量绑定，单项失败整批回滚。
- **分块保留原文定位**：`documents.py` 按 Markdown front matter + ATX 标题分节（跳过围栏代码块中的 `#`），块前缀 = 文档标题 + 标题路径，字符窗口切块，`MarkdownLocator` 记录 heading / start_char / end_char / start_line / end_line / prefix；`chunk_no` 从 1 连续。
- **模型只看四字段**：`for_model()` 只投影 `{id, title, text, score}`；`PassageSource`（collection_id / doc_id / chunk_no / path / sha256 / locator / metadata）留在 `PassageSet`、事件日志和前端——注释写明"source 字段改造前实测占检索载荷的 84%"。
- **PassageSet 累积去重**：检索与整篇读回都 `add` 到本轮集合，`accept()` 把**全部**片段（不只是回答引用过的）作为可展开引用交给界面；检查点恢复时校验 `collection_id`，防旧版本引用串到新集合。
- **`read_document` 与 `search_documents` 分工**：语义检索给零散片段（limit 1..10，`extra="forbid"`），整篇读回按 `doc_id` 顺序返回全部分块（不重新嵌入、不重新排序，代价可预期）；提示词明确"片段只讲了一半时整篇读回，不要反复换词重搜"。
- 检索过程分事件记录：`knowledge.request / knowledge.response / knowledge.error / knowledge.canceled`，与 `document.*` 分开，便于定位是嵌入失败还是 DB 查询失败。

### 6. 只读业务数据源：策略即代码（`policies/sources.toml`）

- **登记的是"关系"而不是"某条查询"**：`SqlSource` 含 `relation`（可带 JOIN/别名）、`scope`（每次必填，永远进 WHERE，账户+环境隔离由 SQL 保证而不是靠提示词）、`filters`（模型按需组合）、`select`、`order_by`、`columns`（表列白名单，授权器拒绝未列出的表列）、`values`（取值封闭字段的合法取值）、`max_rows`、`timeout_seconds`。新增一种问法不需要新增登记项。
- **取值封闭写进工具 JSON Schema 的 `enum`**（`data_sources/tools.py::schema`）：模型填不出登记之外的值；`reader.check_values` 再拦一次（纵深防御）——注释点出关键理由：**"空结果既可能是真的没有，也可能是问法不对"**。
- **三层只读约束**：只读连接 + `query_only` + SQLite 授权器（表列白名单）+ 条件值一律绑定参数（拼不进 SQL 文本）+ 进度回调限时。
- **数据版本可验证**：manifest sha256、policy sha256、每个文件 sha256；`within()` 解析符号链接后仍须在数据根内；查询前后核对摘要，变化即拒绝；**拒绝 SQLite 活动日志（-wal/-journal）**，因为旁路日志会让"看似固定的快照"悄悄变化。
- **溯源不塞进模型上下文**：工具只回 `{rows, truncated}`；文件、版本、原始 query 写在 `source.response` 事件里（`rows_for_model` 注释：重复放进上下文只会挤占预算）。
- 无账户列的表（`webhook_deliveries`）通过 `relation = "webhook_deliveries d JOIN events e ..."` 连到有账户列的关系，`scope` 映射到 `e.account_id / e.environment`。
- 日志源单独规格：`filter_fields / result_fields / time_field / values`，`window=True` 时追加 `start / end`（ISO 8601 必须带时区）；日志行的 `{line, record}` 只把 `record` 给模型，`line` 留在事件里。

### 7. s4 多轮条件状态机：条件跨轮累积、显式追问、改口作废

- `Case.known: dict[ConditionField, str]` 是会话级结构化状态，随检查点持久化；`CONDITION_FIELDS` 限定 8 个字段的 `Literal`，`SCOPE_FIELDS = (account_id, environment)`。
- `conditions_in(text)`：**从用户自然语言里抽取可直接当查询条件的字段**——带前缀的业务编号正则（`acct / pay / req / evt / del / we / cus` 前缀即字段名，不必问模型这是什么），环境中英文词表（production/prod/生产/线上/正式 → production，sandbox/沙箱/沙盒/测试环境 → sandbox）；**两种环境同时出现时不取值**（"分不清就交给模型去问，比记下一个可能错的条件好"）；抽不出来也不是错误，模型仍可调 `ask_user`。
- `Revision(added, changed, dropped)` + `Case.apply()`：同字段换值即"改口"；`discard_out_of_scope()` 在换账户/环境时丢弃此前登记的其他编号（旧编号在新记录集合里根本不存在，留着会被模型当有效条件接着用）。
- `briefing(case, revision)`：把已知条件逐条列全 + 改口单独说一遍（"基于旧值查到的结果不再适用，需要按新条件重查"）+ 作废编号列表，作为系统消息注入——注释写明"模型只看消息，不看 Case 对象"。
- **`ask_user` 工具的机制化保证**：`AskUserArguments.missing` 用 `ConditionField` 的 enum 限定，模型填不出别的字段；`question` ≤500 字；处理函数里若 `missing` 中有 `known` 字段 → 退回给模型："这些条件用户已经提供：…。请直接使用；仍然缺少 …，可以只问这些"；同一轮已有待回复追问 → 不再发出；**追问要等本轮其余工具结果全部回填完之后才 `pause`**（否则检查点里留下没有配对的 `tool_calls`，下一轮供应商会拒绝）；本轮以 `waiting_user` 结束，下一轮从检查点接着走。

### 8. 事件溯源、检查点与可恢复执行

- `event_log` 是**历史事实的唯一来源**：会话 = 事件序列，`session_view` 由投影层重建（`session.created / message.user / run.started / knowledge.* / document.* / model.* / tool.* / answer.rejected / answer.disputed / message.assistant(带 evidence 全部原文) / run.finished(state 检查点) / run.interrupted / run.canceled / run.failed`）。
- `SessionManager`：受理即**原子提交**（`message.user` + `run.started` 同批写入）→ 后台 `asyncio.Task` 执行；**页面断开只停订阅，不等于任务停止**；取消走 `cancel` 接口，`cancel_run` 先 `task.cancel()` 并 `await gather` 等退出，再核对是否补写取消事件（防止"取消响应先返回、旧任务随后提交成功"的竞态）；`shutdown` 与 `recover` 把未结束 run 标记 `interrupted`，**不自动重发**外部请求，恢复必须由用户显式 `resume`（从最后检查点重跑原输入，不重复追加用户消息）。
- **幂等**：`request_id` 相同且内容相同重试返回原 run；内容不同 `409 Conflict`；`workflow id+version` 不匹配要求新建会话（防止旧状态被新代码解释）；同一会话同时只允许一个 active run。
- **配置快照入库**：`run.started` 携带 `config`（模型、提示词、数据版本等快照），历史可解释。
- **存储故障不伪装成功**：终态写入失败置 `storage_error` → 拒绝新请求、`/api/health` 503。
- **SSE 只推已持久化事件**：按 `seq` 游标轮询存储，支持 `after` 与 `Last-Event-ID` 续传（取较大值，客户端仍去重）；心跳注释不消耗序号、不写会话日志；`export` 导出整段 NDJSON 可离线复核。

### 9. 评测与可观测性

- `scripts/benchmark/evidence.py`：从事件日志读出"本轮实际看到的文档小节 + 工具返回过的记录编号"，与 benchmark 的 evidence ID 对齐（分块规则不同就按 `## ` 小节标题对齐，不按偏移换算），计算证据覆盖率；`answer.disputed / forced / stop_reason / budget` 全部落库可统计。
- 前端 `run-trace` + `trace.ts` 投影层：按 run 展示模型调用 / 工具 / 检索事件 / 异常，可筛选、折叠、看原始日志。

---

## 三、LeoMall 智能导购助手现状基线

| 维度 | KamaAgenticRAG | LeoMall（`agent/`） | 差距判断 |
|---|---|---|---|
| Agent 运行 | 手写 `AgentTurn` 循环，OpenAI 兼容协议 | AgentScope 2.x `Agent` + `ReActConfig(max_iters=15/6)` + `reply_stream` 事件流 | LeoMall 更成熟，**不重写** |
| 系统提示词 | 各 `sN.py` 内嵌 `SYSTEM` | `application/prompts/leomall.yml`，指纹进语义缓存 namespace | LeoMall 做法更好 |
| 工具治理 | `Budget` + `claim()` 共享预算与去重；耗尽有 `CLOSING` 收尾 | `HarnessToolMiddleware`（Sequencing / LoopDetector / Schema / L3 注入过滤）+ `ToolResilienceMiddleware`；LoopDetector 只按工具名连续 3 次提示；无工具次数预算、无参数级去重 | **缺口：预算 + 参数级去重 + 受控收尾** |
| 回答事实核对 | `disputed()` 提交前按记录编号比对，纯文本零成本 | prompt 禁止编造；`recommend_products_tool` 校验 `goods_id` 来自本轮登记表；**正文里的价格/商品名无确定性核对** | **缺口：正文事实核对** |
| 商品卡选择契约 | 无（课程场景无卡片） | `RecommendationRegistry` + `recommend_products_tool`：服务端只认登记过的 `goods_id`，卡片字段取原始登记，模型改不了价格 | LeoMall 已有且更贴合电商 |
| 检索 | pgvector 余弦 + metadata 过滤（`@>`），片段检索 / 整篇读回两种工具 | Qdrant 向量 → rerank → 硬约束过滤 → keyword 2-gram 兜底；硬过滤已前置，候选不足补召回，`filtered_out` 回传被拒原因；dislike 关键词硬过滤 | LeoMall 商品检索更强 |
| 品类知识 RAG | 不可变集合 + 向量空间身份 + 分块定位 + `PassageSet` 证据链 + `read_document` | AgentScope `KnowledgeBase` + Qdrant；3 篇 md，`ApproxTokenChunker(512/50)`；`bootstrap_category_knowledge` 只要 `document_id` 存在就跳过（**改文件不生效**）；`category_insight_tool` 返回 `{content, source, score}` 给模型，`tool.result` 只发 `hit_count`，无证据随回答下发 | **缺口：知识版本化 + 证据链** |
| 多轮条件状态 | `Case` + `Revision` + `briefing` + `ask_user` 机制 | 偏好 `like/dislike` 跨会话持久化 + `PreferenceSelector`（dislike 不截断）+ 变更/撤回 hint + 压缩后重注入；**预算/类目/属性等检索约束只靠 prompt"只对本轮生效"，无结构化状态** | **缺口：购物约束状态机** |
| 工具参数约束 | `enum` 写入 Schema + reader 二次校验；`scope` 必填 | 自由 `category` 字符串、`category_id` 整数、bool 可能是字符串；非法类目静默不命中/无提示 | **缺口：封闭取值校验** |
| 业务数据源 | `sources.toml` 登记关系 + 白名单 + 取值封闭 + 版本校验 + 只读三层 | 只有离线商品快照 JSON + 3 篇知识 md（无订单/优惠等只读业务源，交易按产品决策关闭） | 视业务需要选择性建设 |
| 持久化与恢复 | 事件溯源 + run 检查点 + `resume` + `Last-Event-ID` 续传 + `request_id` 幂等 | `AgentState` 每轮落盘（乐观锁 version）；`SessionLockRegistry` 同会话串行；对话流水 + 事件入 SQL；Redis Stream 队列 + 事件背板；同步语义缓存（buyer + 偏好指纹 + prompt 指纹 + 目录版本）；**无 run 级检查点/恢复、无 SSE 游标续传、`stop_reason` 未结构化** | 部分缺口，选择性吸收 |
| 评测 | benchmark evidence 覆盖率对照事件日志 | `eval/cases.yaml`、`product_recall.jsonl`、`category_recall.jsonl`、`scripts/eval/*`（召回指标） | 可补"证据覆盖/护栏命中"类指标 |

---

## 四、落地方案（按优先级）

> 原则：**全部以"新增中间件 / 新增值对象 / 扩展现有事件字段"的方式接入，不改 AgentScope 的 ReAct 主循环，不破坏现有 317 个测试。**

### 方案 A（P0）回答事实核对 Guard —— 学 Kama `disputed`

**目标**：最终文案里出现的价格、商品名必须来自本轮工具返回，堵住"卡片对、文案编"的漏洞。

**落点**：
- 新增 `app/application/harness/fact_guard.py`（纯函数，无框架依赖，可单测）。
- `app/application/agents/orchestrator.py`：`_guard_final_text` 之前新增 `_check_facts(session_id, final_text, round_hits)`。

**设计**：
1. 从本轮 `product_search_tool` / `recommend_products_tool` 的 `tool.result` 事件（已有 `card_queue` 收集）构建 `seen`：
   - `prices`: 每个 hit 的 `retail_price` / `counter_price`，格式化为 `str(round(x, 2))` 与去尾零两种写法；
   - `names`: 每个 hit 的 `name`（含 `brief` 中出现的规格词不单独当名称，避免误杀）；
   - `ids`: `goods_id`（文案本就不应暴露，出现即违规）。
2. 抽取 `final_text` 中的金额：`/¥?\s*(\d+(?:\.\d+)?)\s*(?:元|块|RMB)/i` 以及"原价/专柜价 xx"；与 `prices` 做**集合比对（容差 0.01）**，不做运算（不做"两件共 xx 元"的推算，遇到"共/合计/加上"直接跳过）。
3. 抽取正文商品名：用本轮 `names` 做最长子串匹配；再扫描引号/书名号内疑似商品名的片段，若包含"套/款/装/机/灯/床/杯"等品类词且不在 `names` 中 → 记为疑似编造（宁可不判，降低误杀）。
4. 结果分两类：
   - 发现不符且本轮还剩修正机会 → 把不一致清单作为一条 `UserMsg("fact_guard", "你的回复里这些数字/商品名不在本轮工具结果中：…。请只保留工具返回过的价格与商品名，或改写为未确认。")` 再请求一次（1 次，不调工具，或走 `agent.reply_stream([msg])`，联调时验证 AgentScope 对追加消息的处理；与现有 `memory_hint` 注入同一先例）；
   - 修正后仍不符或没有修正机会 → 降级：用确定性清洗（删除含未确认金额的句子）或走 `_build_budget_fallback_reply(hits)` 的确定性文案。
5. 埋点：`fact_guard.checked / violated / corrected` 事件，`StopReason` 级别的 `degraded=True` 标记。

**验收**：`tests/test_fact_guard.py`：价格子串命中/容差/合计句跳过/未知名误杀；装配级用例：mock 模型输出错误价格 → 最终 `final_text` 不含该价格。

> 对应 Kama：`core/agent/turn.py::record_ids / seen / disputed / given_record_ids`。区别是 LeoMall 核对对象是价格与商品名而非业务记录编号，但"seen 集合只能由工具返回或用户原话构成"的原则不变。

### 方案 B（P0）工具调用预算 + 参数级去重 + 受控收尾 —— 学 Kama `Budget` 与 `claim()`

**目标**：把"别重复搜、别无限循环、超了要收尾"从提示词变成中间件机制。

**落点**：
- 新增 `app/application/harness/tool_budget.py`：`ToolBudgetTracker`（按 `shopping_session_id` 分桶，容量/TTL 处理对齐 `SequencingTracker` 的 `max_sessions=500` + `max_calls_per_session=100`）。
- 新增 `app/infrastructure/tool_budget_middleware.py`（继承 AgentScope `ToolMiddlewareBase`，写法完全对齐 `HarnessToolMiddleware.on_tool_call`）。
- `main_agent.py` / `search_agent.py` 的 `_resilience()` 链：**外→内** `ToolBudgetMiddleware → HarnessToolMiddleware → ToolResilienceMiddleware`（预算/去重在准入最前，被拒调用不占熔断名额，也不触发 Loop 计数）。
- `settings.py` 新增 `tool_budget_per_turn`（默认 6）、`tool_budget_enabled`。`composition.py` 全进程唯一实例，并通过 `sessions.add_evict_hook` 清理。

**设计**：
1. 计数口径：`product_search_tool / category_insight_tool / web_search_tool / task_dispatch / recommend_products_tool / remember_preference_tool / forget_preference_tool` 全部计 1 次；**`task_dispatch` 内部子 Agent 的工具调用也记在同一会话账上**（否则派发成为预算漏洞）。
2. 去重 key = `f"{tool}:{normalized_args_key}"`：
   - `product_search_tool`：对 `args` 做 `json.dumps(sort_keys=True)` 后归一化（`None` 与缺省等价，`price_max_major` 转 `float` 保留两位，`top_k` 转 `int`）；
   - `recommend_products_tool`：`tuple(sorted(goods_ids))`；
   - `category_insight_tool`：`question.strip().casefold()`；
   - `remember/forget_preference_tool`：`statement.strip()`。
   命中重复 → 直接 `yield ToolChunk(ERROR, "[error] 这个查询本轮已经执行过，请使用已有结果或换一个条件。")`，不执行 `next_handler`。
3. 预算耗尽 → 不再执行工具，返回 `"[error] 本轮工具预算已耗尽，请根据已知信息直接回答并说明限制。"`；与 Kama 一样作为**可纠正的观察**回传，不 raise。
4. 收尾语义：在 `orchestrator._consume_reply` 统计 `ToolCallStartEvent` 次数；当预算用尽，下一轮需要让模型收尾——先给 `agent.reply_stream` 注入一条 `UserMsg("budget_hint", "本轮工具调用已达上限，请基于已有信息直接回答，并说明还有哪些未确认。")`（复用现有 `inputs` 参数）；是否移除工具由 AgentScope 能力决定，若无法移除则依赖该提示 + 现有 `ReActConfig(max_iters)` 兜底，并把 `SubmitIntentOutput` 增加 `stop_reason: "answered" | "budget_exhausted" | "cache_hit" | "degraded"`。
5. 与现有 LoopDetector 的关系：LoopDetector 保留，改为看 **`工具名 + 参数 key`** 的最近窗口重复（补上"换词重搜"拦截）；`SequencingTracker` 的前置校验不变。

**验收**：回归用例目前统一收在 `agent/tests/test_kama_borrow.py`（原计划的 `test_fact_guard.py / test_tool_budget.py / test_shopping_case.py / test_category_knowledge_version.py` 合并在一个文件按 `TestFactGuard / TestToolBudget / TestShoppingCase / TestKnowledgeVersionAndEvidence` 分组）。覆盖：重复同参调用被拒且工具本体不执行、零命中计费、子 Agent 计入同一会话账、预算耗尽返回可纠正错误、会话淘汰 reset；装配级 `SearchAgentFactory / TradeAgentFactory / MainAgentFactory` 的中间件链首位为 `ToolBudgetMiddleware`（未显式传预算时保持旧链首 `HarnessToolMiddleware`，兼容既有 P0-1 断言）。

> 对应 Kama：`core/agent/budget.py::Budget`、`core/agent/turn.py::CLOSING / StopReason`、`workflows/s2.py::claim()`。

### 方案 C（P0）知识库版本化 + 证据链 —— 学 Kama 不可变集合与 `PassageSet`

**目标**：知识文案改了要生效；回答能说清依据哪份资料；证据随结果下发且不挤占模型上下文。

**落点**：
- `app/infrastructure/rag/category_knowledge.py`：
  - 现状问题：`bootstrap_category_knowledge` 中 `if document_id in existing: continue`，改 `knowledge/*.md` 后不会重建，也没有版本标识。
  - 改法（不依赖未知的删除 API）：为知识库引入**内容指纹** `kb_version = sha256(所有 md 文件路径+内容按名排序)`；启动时计算当前指纹并与 Qdrant collection 里存储的 `kb_version`（写入 collection metadata 或本地 `data/kb_version.json`）比对，不一致 → 用**新集合名** `f"{settings.category_kb_collection}_{kb_version[:8]}"` 重建并原子切换（旧集合保留，可回滚）；与 Kama "ready 后不可变、变更建新集合"同构。
  - `settings.category_kb_collection` 解析为实际集合名；`Container` 暴露 `kb_version`。
- `app/application/tools/category_insight_tool.py`：
  - 给每条 insight 生成稳定引用 id：`doc:{source}#{short_hash}`（`source` 来自 `chunk.metadata.source` 文件名；若结果项带块号则用块号，需联调确认 AgentScope `KnowledgeBase.search` 返回的 chunk 结构）；
  - 回给模型投影 `{id, content, score}`（学 Kama `for_model` 省上下文）；**实际实现保留了 `source` 字段**（既有测试断言 `insights[0]["source"].endswith(".md")`），新增 `id`，完整溯源（source/title/snippet/score）走 `tool.result["evidence"]`，不进入模型上下文；
  - `tool.result` 事件发布 **`evidence`**（id / source 文件名 / 标题（文件首个 `# ` 标题）/ snippet ≤200 字 / score），前端/编排层用。
- `orchestrator.py`：本轮 `card_queue` 同时收集商品卡与 `evidence`；`final.result` 增加 `"evidence": [...]`；`SubmitIntentOutput` 增加 `evidence: tuple[dict, ...]`（`server.py` DTO 同步透传，BFF 不改也不破坏兼容，属新增字段）。
- 提示词 `leomall.yml`：要求模型在引用知识口径时用资料名（如《家居生活》），禁止把知识库片段当商品事实。
- 语义缓存：`composition.py` 的 `SemanticCache(namespace=...)` 追加 `:kb={kb_version}`，知识更新后旧缓存自动失效（与现有 prompt 指纹/目录版本同一做法）。

**验收**：`tests/test_kama_borrow.py::TestKnowledgeVersionAndEvidence`：改 md 内容/新增文件 → 指纹变化；同内容重启指纹一致；`category_insight_tool` 模型侧带 `id`（并保留 `source`），`tool.result` 带 evidence；`final.result` 含 evidence 且 `SemanticCache` 通过 `kb_version_provider` 随 kb_version 失效。

> 对应 Kama：`core/knowledge/store.py`（集合不可变 / `mark_ready` 清单核对）、`contracts.py::for_model`、`passages.py::PassageSet`、`documents.py`（标题路径进入片段前缀，LeoMall 现有 `TextParser` 可在建库时把文件名 + 小节标题写入 metadata 作为轻量替代）。

### 方案 D（P0/P1）多轮购物约束状态机 `ShoppingCase` —— 学 Kama s4

**目标**：预算/类目/属性跨轮累积不丢、改口即失效、缺项显式追问、不重复索要已给字段；不再只靠 prompt 与模型自觉。

**落点**：
- 新增 `app/domain/catalog/shopping_case.py`（值对象，纯领域，无 IO）：
  ```python
  @dataclass(frozen=True)
  class BudgetRange:      # 元
      min: float | None = None
      max: float | None = None

  @dataclass
  class ShoppingCase:
      budget: BudgetRange | None = None
      category_id: int | None = None
      category_name: str | None = None
      attributes: tuple[str, ...] = ()   # 纯棉 / 1.8m / 送礼 ...
      is_new: bool = False
      is_hot: bool = False
      # apply(found) -> CaseRevision(added/changed/dropped)，换值即改口
  ```
- 新增 `app/application/memory/constraint_extractor.py`：
  - 预算抽取：`预算(?:是|为)?\s*(\d+)`、`(\d+(?:\.\d+)?)\s*(?:元|块)?\s*(?:以内|内|以下|封顶|左右)`、`不超过\s*(\d+)`、`(\d+)\s*[-~到至]\s*(\d+)\s*(?:元|块)`（区间 → min/max）；单位换算只认"元/块"，"千/万"可简单乘法；抽到同一轮多个冲突值 → 不取，交给模型在回复里澄清（学 Kama "两种环境同时出现不取值"）。
  - 类目抽取：从 `LeomallProductRepository.list_all()` 的唯一 `category_name` 构建别名表（快照更新时重建）；只认**最长匹配**，命中"四件套/被套"等属性词不升级为类目。
  - 改口/换话题词表：改口 `改成|换成|改为|说错了|不对|算了|不要`；换话题 `换个|另外|再看看别的|重新推荐` → 清空 budget/category（attributes 可保留也可清，建议全部清空并记录 dropped）。
- 改口作废：`CaseRevision` 产生 `changed/dropped` 时，`orchestrator` 在 `_handle_intent_locked` 开头清空 `RecommendationRegistry.clear(session_id)`（与现有"每轮清空"叠加，效果一致，但可更精确：只作废受影响的旧约束）。
- 注入：`_build_inputs` 在 `memory_hint` 之后追加 `UserMsg("shopping_case", briefing)`；`briefing` 逐条列全已知约束；有 `changed/dropped` 时明说"基于旧约束查到的候选不再适用，请用新约束重查"。
- **机制化补全参数**：`product_search_tool` 入口（在 `build_product_search_tool` 闭包内、`ShoppingContext` 取 session_id 后）当 `price_max_major/price_minor/category_id/is_new/is_hot` 未传时，从 `ShoppingCaseStore`（进程内 dict，淘汰钩子清理）取当前 case 值合并进 `ProductSearchSpec`；模型显式传值优先。这样即使模型忘了带预算，检索仍按已确认约束过滤。
- 持久化：`orchestrator` 会话状态里保存（与 `_injected_preferences` 同级 dict，进程内即可，键为 `shopping_session_id`；重启后约束丢失可由模型重新抽取，不要求跨进程）。
- `ask_user` 等价物：不新建工具（会改 ReAct 工具集）；改为在 `briefing` 末尾追加"若缺少发起本次检索的必要条件（如用户只说'便宜点的'却没有价格口径），先用一句话向买家确认，再检索"，并在 `ShoppingCase` 上记录 `pending_question` 字段防止连续两轮重复问同一项（同一字段已问过一次且用户未补充 → 不再提示追问，给出区间建议）。

**验收**：`tests/test_kama_borrow.py::TestShoppingCase*`：预算/区间/改口/换话题/多值冲突不取值；类目别名最长匹配；`product_search_tool` 未传参时继承 case、显式传参覆盖 case；改口后 `RecommendationRegistry` 清空；`briefing` 文本含 known + changed + dropped；clarify 提示同会话只出现一次。

> 对应 Kama：`workflows/s4.py` 的 `Case / Revision / conditions_in / briefing / ask_user_tool / restore_queried`。映射差异：Kama 字段是账户/业务编号，LeoMall 是预算/类目/属性/标签；Kama 跨进程检查点恢复，LeoMall 先用进程内会话状态，成本低。

### 方案 E（P1）工具参数封闭取值校验 —— 学 Kama `enum` + `check_values`

**落点**：`product_search_tool.py`（或新增 `app/application/tools/arg_validation.py` 被工具调用）：
- 启动/快照重载时生成 `category_ids: dict[int, str]`、`category_names: set[str]`、`brand_names: set[str]` 从 `product_repo.list_all()`，挂到工厂闭包；
- `category_id` 不在集合 → 返回 `ToolChunk(ERROR, "[error] category_id=xxx 不存在；可选类目（示例 20 个）：id=名称…")`，让模型自纠（学 Kama"合法取值列表回传"）；
- `category` 不在集合 → 不静默：用包含关系做一次规范化（"床品"→"床上用品"），匹配不到返回可选列表或置 `None` 并在 `tool.result` 记录 `category_dropped=true`；
- 数值护栏：`price_max_major` 必须在 `(0, 1_000_000]`，`price_min_major <= price_max_major`，非法返回可纠正错误；
- 若 AgentScope `FunctionTool` 支持自定义 `parameters` JSON Schema，再把 `category_id` 写成 `enum`（启动时生成 schema 需要重新注册工具，先做执行前校验即可，schema 化作为增强项，**不假设框架 API**）。

**验收**：非法类目/类目名/价格上下限倒挂/超上限各一条用例，均返回含合法取值的 `[error]` chunk 且不调用 `CatalogSearchUseCase`。

### 方案 F（P1，可选）只读业务数据源 Policy —— 学 Kama `sources.toml`

**边界判断**：LeoMall 的产品决策是"下单/查单/取消关闭，交易走商城原生流程"，**当前不建议把订单/用户数据接给导购助手**。若后续要支持"这个有货吗/有什么优惠/多久能到/支持七天无理由吗"，再按 Kama 方式建只读数据源层：

| 项 | 建议 |
|---|---|
| 目录 | `agent/policies/sources.toml`（或 json），登记关系而非接口：`goods_stock_view / promotion_rule / freight_template / after_sale_rule` |
| scope | 必填且永远进 WHERE：`tenant_id`（若单租户可省）+ `status='on_sale'` |
| 白名单 | `columns` 禁止出现成本价/进价/供应商/手机号等列；SQL 由登记的关系 + 条件拼接，值全部绑定参数 |
| 取值封闭 | `status / promotion_type / region` 等写 `values`，同时进 Schema enum 与 reader 二次校验 |
| 版本 | 导出快照写入 `release_id + manifest_sha256`，查询前核对；快照查询走只读账号/只读连接 + `max_rows + timeout` |
| 溯源 | 工具只回 `{rows, truncated}`，`source_version + query` 写 `tool.result` 事件，不进模型上下文 |
| 装配 | `app/infrastructure/datasources/reader.py`（可参考 Kama 的 `DataSources`，但只移植策略校验与执行，不移植 SQLite/pg 具体实现），`AgentRuntime` 等价的 `ShoppingContext` 旁挂只读客户端 |

**验收**：无登记表/列/取值越界/路径越界/哈希不符各拒绝；工具 schema 不含白名单外列；超时与 `max_rows` 生效。

### 方案 G（P1）事件字段与评测对齐 —— 学 Kama 事件溯源与 evidence coverage

**落点**：
- `orchestrator.py` / `server.py`：
  - `final.result` 增加 `stop_reason`（`answered / budget_exhausted / cache_hit / degraded / error`）、`evidence`、`tool_calls`（本轮工具调用次数）、`fact_guard_violations`（若有）；`SubmitIntentOutput` 同步；
  - `conversation_events` 表（`repositories.py`）新增 `seq` 递增序号（每会话单调）与 `run_id`，SSE `drain_event` 支持 `Last-Event-ID`/`after` 重放（注意 `docs/AGENT-REVIEW-2026-12-17.md` 已记录 BFF 会忽略未知事件，需 BFF 透传或仅内部灰度）；
  - 对话流水已有的 `ConversationEventRecord` 补 `run.started`（含 prompt 指纹、模型名、目录版本、kb_version）与 `run.finished`（含 stop_reason）。
- `scripts/eval/`：新增 `run_evidence_coverage.py`（读 `conversation_events` 与 `eval/cases.yaml` 的期望资料/商品标注，计算知识证据覆盖率、工具调用分布、预算耗尽率、fact_guard 触发率）；`scripts/eval_regression.py` 增加这些指标的门槛断言。

**验收**：缓存命中/预算兜底/正常回答/异常四种路径的 `stop_reason` 正确；事件回放按 seq 无重复无遗漏；评测脚本可跑通并输出 JSON 报表。

---

## 五、不建议照搬的部分（明确不做什么）

| Kama 做法 | 不照搬的理由 | LeoMall 应保留/替代 |
|---|---|---|
| 手写 `AgentTurn` 循环与 OpenAI 协议解析 | LeoMall 用 AgentScope 2.x 已获得 tool_call_id 配对、流式事件、上下文压缩、Task 计划、并发派发；重写会破坏 317 个测试且无收益 | 保留 AgentScope；只把 Kama 的**协议之外的护栏**（预算/去重/事实核对）做成中间件 |
| `sources.toml` 接业务库给买家侧 | 导购助手交易关闭是产品决策；接库带来权限、账户隔离、PII/成本价泄露面 | 暂不接；要做也只做只读视图 + 列白名单 + scope（方案 F） |
| pgvector 预计算数据包 / 固定 11434 端口 | 是教学数据包配套；LeoMall 已有 Qdrant 增量同步（`ProductIndexSynchronizer`）与本地路径部署 | 保留 Qdrant；只吸收"集合版本化 + 向量空间身份校验"思想 |
| 自建事件溯源作为唯一事实来源重写执行模型 | LeoMall 已有会话锁、乐观锁快照、Redis Stream 队列、事件背板、SQL 对话流水，工程更复杂 | 只补 `run.*` 事件字段、`stop_reason`、SSE 游标与评测读取（方案 G） |
| s4 的账户/环境/业务编号字段模型 | 领域不同（支付排障 vs 购物资讯），字段与改口规则不可复用 | 在 LeoMall 领域重写为预算/类目/属性/标签（方案 D），保留"取不到值不硬猜、改口作废旧结论、不重复索要"三条原则 |
| 每阶段独立 `workflows/sN.py` + `STAGE` 切换 | LeoMall 是线上业务服务不是教学对照 | 保留单一编排；可把"阶段/模式"作为 `run.started` 元数据（`quick_search / multi_turn_refine / compare`）记录，用于评测分组 |

---

## 六、实施顺序与验收底线

| 批次 | 内容 | 预计改动面 | 必须新增的回归 |
|---|---|---|---|
| 第一批（止血，1-2 天） | 方案 A 事实核对 Guard、方案 B 工具预算 + 参数级去重 | `harness/`、`orchestrator.py`、`main_agent.py`、`search_agent.py`、`composition.py`、`settings.py` | `test_fact_guard.py`、`test_tool_budget.py` + 装配级中间件链断言 |
| 第二批（业务正确性，2-3 天） | 方案 C 知识库版本化 + 证据链、方案 D `ShoppingCase` | `category_knowledge.py`、`category_insight_tool.py`、`product_search_tool.py`、新增 `domain/catalog/shopping_case.py` + `constraint_extractor.py`、`composition.py`、`leomall.yml` | `test_category_knowledge_version.py`、`test_shopping_case.py`、`test_preferences` 回归 |
| 第三批（体验与评测，1-2 天） | 方案 E 参数校验、方案 G stop_reason / evidence / 评测指标 | `product_search_tool.py`、`orchestrator.py`、`server.py`、`repositories.py`、`scripts/eval/` | 非法参数用例、四路径 stop_reason 用例、评分脚本自测 |
| 第四批（按需） | 方案 F 只读数据源 policy | 新模块 + `policies/sources.toml` + composition 装配 | 越权/越界/哈希不符拒绝用例 |

**验收底线**：
1. 所有方案都有**从 `build_container()` / `MainAgentFactory.build()` 产物出发的装配级断言**（避免再次出现"模块写好了但生产没接上"——见 `docs/AGENT-REVIEW-2026-12-17.md` 的教训）。
2. 跑全量 `uv run pytest -q` 现有 317 passed 不回归；新增用例覆盖每条护栏的"命中"与"不误杀"两侧。
3. 每项护栏落地后，补一条 `eval/cases.yaml` 场景并在 `scripts/eval_regression.py` 里加门禁。

---

## 七、关键文件索引

**KamaAgenticRAG**
- 阶段编排：`backend/src/flowpay/workflows/s1.py` … `s4.py`
- Agent 协议与护栏：`backend/src/flowpay/core/agent/turn.py`、`budget.py`、`reply.py`、`trace.py`
- 工具协议：`backend/src/flowpay/core/tools/toolbox.py`、`contracts.py`
- 知识库：`backend/src/flowpay/core/knowledge/{client,store,contracts,documents,passages,tools}.py`
- 只读数据源：`backend/src/flowpay/core/data_sources/{policy,reader,tools}.py`、`backend/policies/sources.toml`
- 执行与事件：`backend/src/flowpay/core/execution/{manager,runtime}.py`、`core/event_log/store.py`、`core/http/app.py`
- 评测：`scripts/benchmark/{evidence,run}.py`
- 编码约定：`AGENTS.md`

**LeoMall**
- 提示词：`agent/app/application/prompts/leomall.yml`
- 主 Agent / 子 Agent：`agent/app/application/agents/{main_agent,search_agent,orchestrator}.py`
- 护栏：`agent/app/application/harness/{assertions,loop_detector,drift_detector}.py`、`agent/app/infrastructure/harness_middleware.py`
- 检索与工具：`agent/app/application/usecases/catalog_search.py`、`agent/app/application/tools/{product_search_tool,category_insight_tool,recommend_products_tool}.py`
- 候选登记：`agent/app/application/agents/recommendation_registry.py`
- 记忆：`agent/app/domain/buyer/preference.py`、`agent/app/application/memory/preference_selector.py`
- 知识库：`agent/app/infrastructure/rag/category_knowledge.py`、`agent/knowledge/*.md`
- 缓存与装配：`agent/app/infrastructure/cache/semantic_cache.py`、`agent/app/composition.py`、`agent/app/infrastructure/settings.py`

---

## 八、实施进展（2026-12-17）

已按方案推进第一批至第三批（不含方案 F 与评测脚本），`compileall -q app` 通过，全量 `pytest -q`：**343 passed, 2 skipped**（基线 317 + 新增 `tests/test_kama_borrow.py` 26 条）。

| 方案 | 状态 | 实际落点 | 与本文档的差异 / 备注 |
|---|---|---|---|
| A 事实核对 Guard | 已实施 | `app/application/harness/fact_guard.py`、`orchestrator._apply_fact_guard`、`settings.fact_guard_enabled` | 价格容差 0.01，支持 `元/块/人民币/¥`；预算/汇总句跳过；命中时发布 `fact_guard.violated`，改写一次仍不符则确定性删句降级。无命中或本轮无商品卡（纯品类知识回答）不触发，避免误杀通用价格区间表述 |
| B 工具预算 + 参数级去重 | 已实施 | `app/application/harness/tool_budget.py`、`app/infrastructure/tool_budget_middleware.py`、`loop_detector.py`、`settings.tool_budget_enabled / tool_budget_per_turn`（默认 6） | 预算在中间件准入层执行，不走"注入 budget_hint 文本"的软提示；参数 key 中纯数字字符串按数值归一（`"300"` 与 `300.0` 等价），避免换类型绕过去重；Task 四件套豁免；`LoopDetector` 改为 `tool_name + 参数 key` 窗口检测，空 key 兼容旧调用；中间件仅在显式传入 `tool_budget` 时挂载于链首（`composition` 始终传入，手工工厂保持旧行为） |
| C 知识版本化 + 证据链 | 已实施 | `category_knowledge.knowledge_fingerprint()`、集合名 `{collection}_{fingerprint[:8]}`、`SemanticCache(kb_version_provider=...)`、`category_insight_tool` 的 `id` 与 `evidence` 事件、`Container.kb_version` | 模型侧 insights 保留 `source` 字段并新增 `id`；完整 evidence（id/source/title/snippet/score）只进 `tool.result` 与 `final.result`；`leomall.yml` 提示词未改动 |
| D ShoppingCase | 已实施 | `app/domain/catalog/shopping_case.py`、`app/application/memory/constraint_extractor.py`、`orchestrator._shopping_case_messages`、`product_search_tool` 约束继承 | 进程内 `ShoppingCaseStore`，会话淘汰自动清理；clarify 提示同会话仅一次；改口/换话题清空 `RecommendationRegistry`；检索工具显式入参优先于 case |
| E 参数封闭取值校验 | 已实施 | `product_search_tool.py`、`CatalogSearchUseCase.list_categories()` | 类目 id/名称必须存在（名称允许唯一子串规范化，如"户外"→"户外照明"）；价格 `(0, 1_000_000]` 且下限 ≤ 上限；非法值返回带合法列表的 ERROR ToolChunk，不调用检索用例；Schema enum 化未做 |
| G stop_reason / evidence 透传 | 部分实施 | `orchestrator.SubmitIntentOutput`、`dto.SubmitIntentResponse`、`TaskStatus`、`redis_stream_queue`、`server.py`（同步/队列/降级/流式/SSE final）、`worker.py` | 已实现 `stop_reason`（`answered / budget_exhausted / cache_hit / error`）与 `evidence` 全链路透传；`conversation_events` 的 `seq/run_id` 与 SSE 游标重放、`run.started/run.finished` 未做 |
| F 只读数据源 Policy | 未实施（可选） | — | 按文档建议暂不接业务库 |
| 评测脚本 | 未实施 | — | `scripts/eval/run_evidence_coverage.py` 与门禁断言待补；`eval/cases.yaml` 新场景待补 |
- 评测：`agent/eval/*`、`agent/scripts/eval/*`