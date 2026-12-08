# 智能导购商品卡实现详解：从 MySQL 一行记录到可点击的卡片

> 写作时间：2026-12-08。行号为当日仓库代码实际行号（逐文件核实）。
> 姊妹篇：`CODE-NOTES-AGENT-CHAT-BREAKPOINTS.md`（全链路断点追踪）。
> 本文回答一个问题：**回复气泡下面那几张商品卡，数据从哪来、经过谁的手、为什么长这样、点了之后发生什么。**

---

## 0. 一句话架构

**商品卡走「事件旁路」，不走模型文本。**
模型只负责决定「搜什么、搜几次」和组织话术；卡片数据由检索工具以结构化事件（`tool.result`）发出，
Python 收敛去重 → Java 回主库校验并落快照 → 前端用共用 `goods-card` 组件渲染。
模型全程**没有机会编造一张卡**——它连卡片的 JSON 结构都不负责拼。

```
leomall_goods(MySQL 主库)
   │ scripts/export_leomall_catalog.py 离线导出
   ▼
agent 商品快照 JSON ──→ LeomallProductRepository ──→ Product 聚合
   │                                        Product.to_card()  ← 卡片数据的出生地
   ▼
product_search_tool ──→ CatalogSearchUseCase（召回/精排/硬过滤，产出 score）
   │ bus.publish("tool.result", {hits:[...]})     ← 旁路出口①（给前端）
   │ return ToolChunk(JSON 文本)                  ← 出口②（只给模型看，组织话术用）
   ▼
server.py drain_event 收集 hits → _to_recommendations（去重/排序/截4）
   │ SSE final.recommendations（snake_case, RecommendationItem DTO）
   ▼
AgentGateway.parseRecommendations（snake→camel，截4，goods_id>0）
   ▼
WxAgentController.persistTurn：
   goodsService.findById 回主库 → 在售+未删除校验 → 写 leomall_agent_recommendation 快照
   → 组装 card{recommendationId, goodsId, name, brief, picUrl, retailPrice, counterPrice, score, rank}
   │ SSE done.data.recommendations
   ▼
AgentChat/index.vue：slice(0,4) → recItem() 字段映射 → <goods-card> 双列网格
   │ 点击
   ▼
goDetail → POST /agent/click（markClicked 防越权）→ 收起面板 → 跳商品详情
```

---

## 1. 数据源：主库 → 离线快照 → Product 聚合

### 1.1 为什么是快照而不是直连主库
`agent/app/infrastructure/persistence/leomall_catalog.py` L7–L11 注释写明三条理由：
- Agent 是独立 Python 服务，不持有商城主库账号（安全边界）；
- 商品目录读多写少，快照够用，启动不依赖 MySQL 可达；
- 快照滞后的风险由 BFF 兜底：`persistTurn` 会按 goodsId 回主库二次校验 `isOnSale`。

### 1.2 快照加载
`leomall_catalog.py`
- L28–L33 `_PRODUCT_FIELDS` 白名单：与 `leomall_goods` 建表字段对齐 + `category_name/brand_name` 名称冗余；
- `load_catalog_snapshot()` L36–L65：文件缺失/解析失败**不抛异常**，返回空目录 + 修复指引日志
  （服务可启动，只是推荐为空）；L60 `product_id` 强转 str（保持端口契约）；
- `LeomallProductRepository` L68–L98：内存 dict；`reload()` L78–L85 供热加载
  （`server.py` L325–L337 定时器，快照为空保留原目录）；`find_by_ids()` L90–L95 过滤已不存在的 id。

### 1.3 卡片字段的出生地：`Product.to_card()`
`agent/app/domain/catalog/product.py` **L84–L101**
```python
{
  "goods_id": int(self.product_id),   # 关键：转回整数，BFF 拿它直接查主库
  "goods_sn", "name", "category_id", "category_name", "brand_id", "brand_name",
  "brief", "pic_url",
  "retail_price": round(..., 2), "counter_price": round(..., 2),
  "unit", "is_new", "is_hot",
}
```
注意：此时还**没有 score**——分数是检索链路后补的（见 §2.3）。

---

## 2. 生产：一次检索如何产出候选卡

### 2.1 模型触发
MainAgent 的 ReAct 循环（`main_agent.py` L178 `max_iters=15`）中，模型根据
`product_search_tool` 的 docstring schema（`product_search_tool.py` L40–L61）决定传参：
`normalized_query / category / category_id / top_k / price_max_major / price_min_major / is_new / is_hot`。

### 2.2 工具入口的防呆
`agent/app/application/tools/product_search_tool.py`
- L65–L97：模型可能把数字传成字符串 → 统一强转；非法值返回 `ToolResultState.ERROR` 的 ToolChunk
  让**模型自己纠正**，而不是抛异常打断循环；
- **L75** `top_k = max(1, min(int(top_k), 4))` —— 推荐上限 4 的**第 1 道钳制**；
- L100 会话号从 ContextVar 取（orchestrator 在 handle_intent 开头 set）；
- L113 发 `tool.invoke` 事件（前端过程展示/trace 用）。

### 2.3 检索与打分
`agent/app/application/usecases/catalog_search.py` `execute()` L92–L142：
- 向量召回 L177–L191：embed → Qdrant top20 → `find_by_ids` 还原 Product（**向量库只存 id+向量，
  详情永远以快照仓库为准**，避免两份数据漂移）；
- 精排 L195–L208：cross-encoder 对 `searchable_text()`（product.py L64–L82，名称+类目+品牌+关键字+简介+去 HTML 详情前 300 字）重打分；
- 降级链：`embedding_rerank → embedding_only → keyword_2gram`（L99–L119，如实标注 recall_strategy）；
- 硬约束 L144–L161：下架/类目/价格上下限/新品/热卖，**结构化过滤不交给模型**；
  被拒候选回传前 3 条摘要（L124–L131），模型才能解释「有货但超预算」而不是说「没有」；
- **L132 + `_to_card` L248–L253**：`Product.to_card()` 基础上补 `score`（round 4 位）与 `currency:"CNY"`。
  这就是最终 hit 的完整形态。

### 2.4 双出口（旁路设计的关键）
`product_search_tool.py`
- **L137–L146** `bus.publish(session_id, "tool.result", {tool, hit_count, recall_strategy, hits})`
  → 给前端（商品卡唯一来源）；
- **L149–L152** `return ToolChunk(json.dumps(result))` → 给模型看的**只是文本**，
  模型据此说「为你挑了 XX、YY」，但卡片的渲染与它说的内容无关。

---

## 3. 收敛：多轮检索的 hits 如何变成 ≤4 条推荐

`agent/app/presentation/server.py`
- **收集**：流式端点 `drain_event` L541–L548 —— 只认 `tool.result` 且 `tool=="product_search_tool"`
  的事件，`hits.extend(...)`。模型一轮里搜 3 次，hits 就累加 3 批；
  同步端点走 `_collect_hits()` L203–L231（先订阅→await→drain，同一逻辑）。
- **收敛**：`_to_recommendations()` **L169–L200**：
  1. L179–L181 `int(hit["goods_id"])` 失败的脏数据跳过；
  2. L182–L185 同一 goods_id 多次命中 → **保留分数最高的那条**；
  3. L186 按 score 降序排序；
  4. L187–L199 逐项转 `RecommendationItem`，rank 重排为 1-based，score round 4 位；
  5. L199 `ordered[:limit]` limit=4 —— **第 2 道钳制**。
- **DTO**：`presentation/dto.py` L25–L34 `RecommendationItem`（snake_case）：
  `goods_id, rank, score, name, brief, pic_url, retail_price, counter_price, category_name`。
  L37–L43 `SubmitIntentResponse.recommendations` 随 `final` 事件一次性下发
  （**delta 里没有卡片**，卡片只在 final/done 出现）。

> 两条特殊路径的卡片行为：
> - **local-fallback**（无 LLM 密钥，server.py L509–L521）：`_local_recommend` 直跑同一检索用例，
>   hits 走同样的 `_to_recommendations`，卡片正常有；空命中时兜底热卖/新品（L250–L258）。
> - **语义缓存命中**（orchestrator.py L189–L194）：不跑 Agent → 没有 tool.result → hits 为空 →
>   **该轮只有文字、没有商品卡**（见 §8-3）。

---

## 4. Java 第一手：协议转换 + 预清洗

`server/leomall-wx-api/.../service/AgentGateway.java` `parseRecommendations()` **L246–L274**
- L253 `items.size() >= 4` break —— **第 3 道钳制**（注释：Python 已截断，此处双保险）；
- L256–L258 `goods_id <= 0` 直接丢弃；
- L260–L271 snake→camel：`pic_url→picUrl、retail_price→retailPrice、counter_price→counterPrice、
  category_name→categoryName`；rank 缺省按顺序补 1-based，score 缺省 0。
此刻的 item 还只是「Agent 说的候选」，**尚不可信**。

---

## 5. Java 第二手：主库裁决 + 快照落库（卡片可信化的核心）

`WxAgentController.java` `persistTurn()` **L311–L415**（流式在 done 之前、同步在返回之前调用）：

### 5.1 前置：先写消息拿到 messageId
L316–L324 写用户消息；L327–L341 写助手消息（finalText 截 2000），
**L341** MyBatis insert 回填自增主键 `messageId` —— 推荐快照靠它关联到「哪一条回复」。

### 5.2 逐条裁决（L349–L393）
```java
if (rank >= 4) break;                          // L351 第 4 道钳制
Integer goodsId = ((Number) raw.get("goodsId")).intValue();  // L354–L356 兼容 Integer/Long/Double
LeomallGoods goods = goodsService.findById(goodsId);          // L360 回 MySQL 主库
if (goods == null || !isOnSale || deleted) continue;          // L362–L364 三条件缺一即静默丢弃
rank++;                                                        // L366 通过校验才 +1，位次连续不跳号
```
设计意图（类注释 L52–L55）：即使 Python 快照过期或模型幻觉出商品 id，
**下架/不存在的商品也到不了买家眼前**；丢弃是静默的，不影响文字回复。

### 5.3 快照落库（L368–L379）
写 `leomall_agent_recommendation`（建表：`sql/leomall_agent.sql` L69–L88）：

| 列 | 取值来源 | 说明 |
|---|---|---|
| message_id / session_id / user_id | Java 侧 | 三向关联：回复、会话、用户 |
| goods_id | Agent 候选（已校验） | `leomall_goods.id` |
| goods_name / goods_pic / retail_price | **主库 goods**，非 Agent 快照 | 价格/图片以主库为准，防快照滞后 |
| score | Agent 召回/精排分 | decimal(10,4)，效果分析用 |
| sort_rank | 校验通过后的连续位次 | 列名不叫 rank（MySQL 8 保留字，见 SQL L79 注释） |
| clicked | false | 点击埋点初始值 |

`LeomallAgentRecommendationService.add()` L21–L30：补 addTime/updateTime/deleted，insertSelective。

### 5.4 组装给前端的 card（L382–L392）
```java
card = { recommendationId: record.getId(),  // 快照主键，Java 新生成——埋点用它，不用 goodsId
         goodsId, name, brief, picUrl, retailPrice, counterPrice,  // 全部取主库
         score, rank }
```
注意 card 里**没有 isNew/isHot/categoryName**（Agent 给了但 Java 不透传，见 §8-1）。
最终 `data.recommendations = cards` 随 done 下发（L405–L414）。

---

## 6. 前端：渲染与交互

### 6.1 接收与截断
`h5/src/components/AgentChat/index.vue`
- L356 `live.recommendations = (data.recommendations || []).slice(0, MAX_RECOMMENDATIONS)`
  —— **第 5 道钳制**（L147 常量 4）；
- 模板 L73–L83：`msg.role==='assistant' && recommendations.length` 才渲染 `.agent-recs`；
- `recItem()` **L230–L238** 字段映射：`goodsId→id`，name/picUrl/retailPrice/counterPrice 原样——
  因为 `goods-card` 是搜索/列表页共用组件，吃的是商城通用 goods 结构；
- 样式 L654–L661：`display:grid; grid-template-columns:1fr 1fr; gap:8px` —— **双列网格，4 条正好两行**。

### 6.2 goods-card 组件本体
`h5/src/components/goods-card/index.vue`（全文 114 行）
- **L2** 根节点 `@click="$emit('click', goods.id)"` —— 组件只抛事件，跳转逻辑归调用方；
- **L4** `<img v-lazy="goods.picUrl" @error="onImgError">`：Vant 懒加载 +
  **L31–L36** 加载失败换默认图（`dataset.fallbacked` 防默认图也失败时死循环）；
- L49–L58 图片容器 `aspect-ratio:1/1` + `object-fit:cover`：1:1 方图，不变形；
- L7 + L65–L74 标题两行截断（`-webkit-line-clamp:2`，固定高 36px 保证卡片等高）；
- **L8–L11** 新品/热卖标签：`v-if="goods.isNew || goods.isHot"` —— 导购场景恒不显示（§8-1）；
- **L12–L15** 价格：红色现价 `¥{{retailPrice}}`；
  **L14** 划线价仅在 `counterPrice > retailPrice` 时显示（防「划线价比现价低」的倒挂）；
- L102–L113 样式：现价品牌色 16px 加粗 + `tabular-nums` 数字等宽；划线价灰色 11px line-through。

### 6.3 点击闭环
`index.vue` `goDetail()` **L437–L452**：
1. L439–L444 有 `recommendationId` 才上报 `agentClick({recommendationId})`，失败不影响跳转；
2. L448–L449 先收起面板（fixed 全屏 z-index 2200 会盖住详情页）；
3. L451 `$router.push({name:'detail', params:{itemId:String(goods.goodsId)}})`。

后端 `WxAgentController.click()` L502–L514 → `LeomallAgentRecommendationService.markClicked()` **L69–L82**：
- L73–L75 按主键查记录，**校验 `userId` 归属 + 未删除**，不满足返回 0（防越权改写他人记录）；
- L77–L81 patch 只更新 `clicked=true` + updateTime。
管理端用 `countClicked()/countAll()`（L84–L94）算推荐点击率。

---

## 7. 历史卡片：同一张卡的「第二次生命」

刷新页面/切会话时走 `GET /agent/history`：
`WxAgentController.history()` L439–L479 → 每条助手消息 L472 `cardsByMessageId(m.getId())` →
**L522–L543** 从快照表还原卡片：
- `queryByMessageId`（Service L45–L50）按 `sort_rank asc, id asc` 排序，位次与当初一致；
- 字段差异（快照表没存的列）：**`brief=""`、`counterPrice=null`**（L532/L535，注释明确「置 null 由前端兜底」）
  → 历史卡片**没有划线价**；额外多了 `clicked/addTime`；
- 前端 `restoreHistory()` L261–L283 同样 slice(0,4)（老数据可能多于 4 条）。

这就是「快照」的意义：主库商品后来改名/改价/下架，历史对话里仍展示**推荐当时**的样子；
而实时卡片永远展示主库**当前**值。两种口径是有意为之。

---

## 8. 问题清单（只记录，不改代码）

1. **新品/热卖标签在导购场景永远不显示**：`goods-card` L8–L11 依赖 `isNew/isHot`，
   但 Java card（WxAgentController L382–L392）不透传这两个字段，`recItem()` 也不映射。
   Agent 的 hit 里明明有（product.py L99–L100）。属于共用组件与导购数据结构的字段缺口，
   若要显示需 Java card + recItem 两处补字段。
2. **历史卡片无划线价、无简介**：快照表未存 `counter_price/brief`（§7）。前端已兜底不算 bug，
   但产品若要求历史卡片与实时一致，需加列并回填。
3. **语义缓存命中的轮次没有商品卡**：orchestrator.py L189–L194 命中即返回，不跑工具 →
   final.recommendations 为空。用户问相似问题第二次只看到文字。若要带卡，需把 recommendations
   一并存入语义缓存（当前 SemanticCache 只存 reply 文本）。
4. **队列模式推荐丢失**（上轮已记录）：server.py L466–L475 队列路径响应不含 recommendations。
5. **score/rank 前端未展示**：Java 透传了 score/rank，前端 recItem 丢弃——当前仅用于排序与后台分析，
   符合设计，但若要做「推荐理由」透出，数据已就位。

## 9. 五道钳制与信任边界速查

| 道 | 位置 | 动作 |
|---|---|---|
| 1 | product_search_tool.py L75 | top_k 钳到 [1,4] |
| 2 | server.py L199 | 去重排序后 ordered[:4] |
| 3 | AgentGateway.java L253 | parseRecommendations 截 4 |
| 4 | WxAgentController.java L351 | 主库校验循环 rank≥4 break |
| 5 | index.vue L356 / L271 | slice(0,4)（实时 + 历史） |

信任边界：**Agent 的一切输出都是「候选」**。
goods_id 要回主库验明正身（L360–L364），名称/图片/价格一律用主库值覆盖（L373–L375），
埋点主键 recommendationId 由 Java 生成（L383）——模型能影响的只有「推荐哪几件、排第几、分多高」。