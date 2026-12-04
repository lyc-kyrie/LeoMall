# -*- coding: utf-8 -*-
"""MainAgentOrchestrator

应用层编排入口：
    1. 把会话快照写入 ShoppingContext（ContextVar，工具与子 Agent 透明可读）；
    2. 长期记忆读路径：买家偏好经 PreferenceSelector 按本轮 query 相关性挑选后，
       有变化时随本轮输入注入一条 <buyer-preferences> hint 消息（dislike 不参与截断）；
    3. 消费 MainAgent 的 reply_stream 类型化事件流并映射到 TradeEventBus：
       TextBlockDeltaEvent → token.delta
       Task* 工具结果      → plan.update（从 AgentState.tasks_context 快照）
       （业务工具的 tool.invoke / tool.result 与 agent.dispatch 由工具自身发布）
    4. 上下文压缩检测：本轮结束后 AgentState.summary 发生变化即发布 context.compressed；
    5. 上游瞬时错误（限流/并发/5xx）有界重试；
    6. 结束后发布 final.result / error，落盘 AgentState，返回最终文本。

为何重试要放在这一层：2.0 模型层只对"建流阶段"的异常重试，而 OpenAI 兼容网关常把
限流错误写在 SSE 流中间（报 openai.APIError），此时已经走出模型层重试范围，不兜底就会
整轮失败。重试期间前端可能看到重复的流式片段，final.result 到达时会被覆盖。

【在全链路里的位置】server.py 调用 handle_intent；本类再驱动 main_agent 的 ReAct 循环。
链路上两处「约定」都在这里落地：
    - token 怎么到前端：这里把模型的 TextBlockDeltaEvent 转成总线的 token.delta 事件；
    - 商品卡怎么到前端：这里不碰，由 product_search_tool 自己发 tool.result（server.py 收集）。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

from agentscope.agent import Agent
from agentscope.event import (
    TextBlockDeltaEvent,
    ToolCallStartEvent,
    ToolResultEndEvent,
)
from agentscope.message import Msg, UserMsg

from app.application.agents.main_agent import SessionRegistry
from app.application.harness.drift_detector import DriftDetector
from app.application.harness.loop_detector import LoopDetector
from app.application.memory.preference_selector import (
    PreferenceSelector,
    render_preference_hint,
    render_preference_lines,
)
from app.domain.buyer.preference import PreferenceStore
from app.domain.session.ports.conversation_store import (
    ConversationEventRecord,
    ConversationStore,
    ConversationTurn,
)
from app.domain.session.ports.session_store import SessionStore  # noqa: F401 —— 保留类型引用
from app.infrastructure.cache.semantic_cache import SemanticCache
from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.budget import init_budget
from app.infrastructure.security.output_guard import audit_output
from app.infrastructure.transient import is_transient_error

logger = logging.getLogger(__name__)

# 内置 Task 计划工具名，其结果落地后向前端推送 plan.update 快照
_TASK_TOOL_NAMES = {"TaskCreate", "TaskUpdate", "TaskList", "TaskGet"}

# 上游瞬时故障判据与模型层共用同一份（app/infrastructure/transient.py），避免两处标记表漂移。
# 模型层已做一轮退避重试 + 备用模型回退，这里是最外层兜底：覆盖模型层之外
# （工具、子 Agent 调度、事件消费）招致的瞬时失败。
_MAX_TURN_RETRIES = 2        # 最多额外重试 2 次（总共 3 次尝试）
_RETRY_BASE_SECONDS = 6.0    # 退避基数：6s → 18s（乘以 3^attempt）


@dataclass(frozen=True)
class SubmitIntentInput:
    """HTTP 层传进来的意图（与 DTO 解耦：application 层不依赖 FastAPI/pydantic）。"""
    shopping_session_id: str
    buyer_id: str
    locale: str
    currency: str
    raw_query: str


@dataclass(frozen=True)
class SubmitIntentOutput:
    """编排层返回给 HTTP 层的最小结果（reply 文本 + 会话号）。"""
    shopping_session_id: str
    final_text: str


def _tasks_snapshot(agent: Agent) -> dict:
    """从 AgentState 里把 Task 计划拍成快照，供前端画「待办列表」（plan.update 事件的 payload）。"""
    tasks = agent.state.tasks_context.tasks
    return {
        "tasks": [
            {"id": task.id, "subject": task.subject, "state": str(task.state)}
            for task in tasks
        ],
    }


class MainAgentOrchestrator:
    """编排器：一次 handle_intent = 一轮完整对话（可能包含多次工具调用）。"""

    def __init__(
        self,
        sessions: SessionRegistry,
        bus: TradeEventBus,
        preference_store: PreferenceStore,
        conversation_store: Optional[ConversationStore] = None,
        semantic_cache: Optional[SemanticCache] = None,
        output_guard_enabled: bool = True,
        loop_detector: Optional[LoopDetector] = None,
        token_budget_total: int = 0,
        drift_detector: Optional[DriftDetector] = None,
        preference_selector: Optional[PreferenceSelector] = None,
        preference_top_k: int = 5,
    ) -> None:
        self._sessions = sessions                     # 每会话一个 MainAgent 实例的注册表
        self._bus = bus                               # 进程内事件总线（token/工具/结果都走它）
        self._preference_store = preference_store     # 买家长期偏好（SQLite）
        self._conversation_store = conversation_store # 对话流水 + 事件轨迹
        self._semantic_cache = semantic_cache         # 语义缓存（仅首轮、非写操作）
        self._output_guard_enabled = output_guard_enabled  # L4 输出审核开关
        self._loop_detector = loop_detector           # 本轮内工具循环检测
        self._token_budget_total = token_budget_total # 0 表示不启用预算降级
        self._drift_detector = drift_detector         # 目标漂移检测（默认关）
        # 默认 selector 不带 embedder，退化为“按时间倒序取 top_k”，单测与无凭据环境可直接跑
        self._preference_selector = preference_selector or PreferenceSelector()
        self._preference_top_k = preference_top_k
        # 会话内已注入的偏好快照，变化时才重新注入，避免每轮重复填充上下文
        self._injected_preferences: dict[str, str] = {}

    def _guard_final_text(self, session_id: str, text: str) -> str:
        """L4 输出审核：最终回复推给买家前脱敏内部信息。

        命中只脱敏并发一条告警事件，**不阻断回复**：
        一条误判不应让整轮对话失败。
        """
        if not self._output_guard_enabled or not text:
            return text
        safe, cleaned = audit_output(text)  # cleaned 是脱敏后的文本
        if not safe:
            logger.warning("L4 输出审核命中敏感内容，已脱敏（会话 %s）", session_id)
            self._bus.publish(session_id, "error", {"message": "输出审核命中内部信息，已脱敏后下发"})
        return cleaned

    async def handle_intent(self, intent: SubmitIntentInput) -> SubmitIntentOutput:
        """一轮对话的主流程。下面是「顺序 + 为什么」，对照代码逐段看：

            ShoppingContext.set(快照)         ← ContextVar，工具里可随时读会话/买家信息
            init_budget()                     ← 可选 Token 预算四档降级
            drift_detector.start_turn()       ← 默认关
            trace = bus.subscribe(session_id) ← 录本轮事件轨迹（用于事后回放 bad case）
            agent = sessions.get_or_create()  ← 每会话一个 MainAgent 实例
             ├─ 语义缓存 lookup（仅首轮、非写操作）
             ├─ _build_inputs：偏好 hint + UserMsg
             ├─ _reply_with_retry → _consume_reply
             ├─ _guard_final_text：L4 输出审核
             ├─ _check_drift / _publish_compression
             └─ bus.publish("final.result")
            finally: sessions.persist() + _record_conversation()
        """
        session_id = intent.shopping_session_id
        # 1) 会话上下文快照：用 ContextVar 而不是层层传参，工具/子 Agent 可以透明读取
        snapshot = ShoppingContextSnapshot(
            shopping_session_id=session_id,
            buyer_id=intent.buyer_id,
            locale=intent.locale,
            currency=intent.currency,
        )
        token = ShoppingContext.set(snapshot)  # token 用于 finally 里 reset，避免串会话
        started_at = time.monotonic()
        # 本轮 Token 预算（TOKEN_BUDGET_TOTAL=0时为 None，不启用四档降级）
        init_budget(self._token_budget_total)
        if self._drift_detector is not None:
            self._drift_detector.start_turn(session_id, intent.raw_query)
        # 开始录事件轨迹（本轮结束后批量入库）；只有配了 conversation_store 才订阅
        trace = self._bus.subscribe(session_id) if self._conversation_store else None
        final_text = ""
        try:
            # 2) 取（或新建）本会话的 Agent 实例；历史上下文都在它身上
            agent = await self._sessions.get_or_create(session_id)
            summary_before = agent.state.summary  # 用于轮末判断是否发生了压缩
            # 语义缓存：仅首轮（无历史上下文）且非写操作意图时尝试命中，命中则零模型调用
            has_history = bool(agent.state.context)
            cached = await self._lookup_cache(intent, has_history)
            if cached is not None:
                # 命中即直接返回：不发 token.delta，前端会只收到 final（一次性出现）
                final_text = self._guard_final_text(session_id, cached)
                self._bus.publish(session_id, "final.result", {"text": final_text})
                return SubmitIntentOutput(shopping_session_id=session_id, final_text=final_text)

            # 3) 组装本轮输入（可能带一条偏好 hint）
            inputs = await self._build_inputs(intent, session_id)

            # 4) 跑 Agent（含瞬时错误重试），拿到最终文本
            final_text = await self._reply_with_retry(session_id, agent, inputs)
            # 5) L4 输出审核（只脱敏不阻断）
            final_text = self._guard_final_text(session_id, final_text)
            await self._check_drift(session_id)

            # 6) 压缩检测 + 收尾事件 + 写缓存
            self._publish_compression(session_id, agent, summary_before)
            self._bus.publish(session_id, "final.result", {"text": final_text})
            await self._remember_cache(intent, final_text, has_history)
            return SubmitIntentOutput(shopping_session_id=session_id, final_text=final_text)
        except Exception as err:  # noqa: BLE001 —— 兜底转事件，避免长任务静默失败
            # 注意：这里「吞掉」异常并返回 [error] 文本，是为了让 SSE 连接能正常收尾；
            # 上层 server.py 的 event_stream 会把这个最终文本放进 final 事件。
            logger.exception("MainAgent 异常")
            self._bus.publish(session_id, "error", {"message": str(err)})
            final_text = f"[error] {err}"
            return SubmitIntentOutput(shopping_session_id=session_id, final_text=final_text)
        finally:
            # 无论成功失败都落盘会话状态（失败内部仅告警）
            await self._sessions.persist(session_id)
            await self._record_conversation(
                intent, final_text, int((time.monotonic() - started_at) * 1000), trace,
            )
            # 循环检测是"本轮内是不是在打转"的判定，轮末必须清零；
            # 阶段无关的顺序记录（SequencingTracker）则按会话保留，
            # 否则第 1 轮检索、第 3 轮下单会被误判为"未检索就下单"。
            if self._loop_detector is not None:
                self._loop_detector.reset(session_id)
            if self._drift_detector is not None:
                self._drift_detector.reset(session_id)
            # 重置 ContextVar：不 reset 会把上一会话的快照泄漏给下一个请求
            ShoppingContext.reset(token)

    async def _preference_scope(self, buyer_id: str) -> str:
        """买家当前偏好的指纹，作为语义缓存的分桶维度。

        用**全量偏好**而不是本轮选中的子集：选中子集随 query 变，拿它做 key
        会让缓存碎成一盘沙。全量偏好只在真正新增/撤回时变，恰好是正确的失效时机。
        """
        try:
            preferences = await self._preference_store.list_by_buyer(buyer_id)
        except Exception as err:  # noqa: BLE001 —— 读不到就当无偏好，不阻断对话
            logger.warning("读取偏好指纹失败，缓存按无偏好分桶：%s", err)
            return ""
        if not preferences:
            return ""
        # 取 sha256 前 16 位：足够区分不同偏好集合，又不会把 key 拉得很长
        return hashlib.sha256(
            render_preference_lines(preferences).encode(),
        ).hexdigest()[:16]

    async def _lookup_cache(self, intent: SubmitIntentInput, has_history: bool) -> Optional[str]:
        """语义缓存查询；命中时发 cache.hit 事件让过程可见（不静默复用）。"""
        if self._semantic_cache is None:
            return None
        hit = await self._semantic_cache.lookup(
            intent.buyer_id,
            intent.raw_query,
            has_history,                                    # 有历史时不查缓存（上下文变了答案会变）
            scope=await self._preference_scope(intent.buyer_id),  # 偏好指纹作为分桶
        )
        if hit is None:
            return None
        logger.info("语义缓存命中（%.4f）：%s", hit.similarity, intent.raw_query)
        self._bus.publish(
            intent.shopping_session_id,
            "cache.hit",
            {"similarity": hit.similarity, "matched_query": hit.matched_query},
        )
        return hit.reply

    async def _remember_cache(
        self, intent: SubmitIntentInput, final_text: str, has_history: bool,
    ) -> None:
        """把本轮问题→答案写入语义缓存（只对首轮开放，避免把多轮上下文相关的答案固化）。"""
        if self._semantic_cache is None:
            return
        await self._semantic_cache.remember(
            intent.buyer_id,
            intent.raw_query,
            final_text,
            has_history,
            scope=await self._preference_scope(intent.buyer_id),
        )

    async def _record_conversation(
        self,
        intent: SubmitIntentInput,
        final_text: str,
        latency_ms: int,
        trace: Optional[asyncio.Queue],
    ) -> None:
        """对话流水 + 事件轨迹入库。写库失败只告警，不影响已经返回给买家的结果。"""
        if self._conversation_store is None:
            return
        session_id = intent.shopping_session_id
        events: list[ConversationEventRecord] = []
        if trace is not None:
            # 退订并排空队列：之后不会再有新事件进这个队列
            self._bus.unsubscribe(session_id, trace)
            while not trace.empty():
                event = trace.get_nowait()
                # token.delta 量大且已被 final.result 汇总，不入库
                if event.type == "token.delta":
                    continue
                events.append(
                    ConversationEventRecord(
                        session_id=session_id,
                        type=event.type,
                        payload=event.payload if isinstance(event.payload, dict) else {"value": event.payload},
                        occurred_at=event.occurred_at,
                    ),
                )
        try:
            # 顺序：先确保会话存在 → 写买家轮 → 写 Agent 轮 → 批量写事件
            await self._conversation_store.touch_session(
                session_id, intent.buyer_id, intent.locale, intent.currency,
            )
            await self._conversation_store.append_turn(
                ConversationTurn(
                    session_id=session_id,
                    buyer_id=intent.buyer_id,
                    role="buyer",
                    content=intent.raw_query,
                ),
            )
            await self._conversation_store.append_turn(
                ConversationTurn(
                    session_id=session_id,
                    buyer_id=intent.buyer_id,
                    role="agent",
                    content=final_text,
                    latency_ms=latency_ms,
                ),
            )
            await self._conversation_store.append_events(events)
        except Exception as err:  # noqa: BLE001
            logger.warning("对话记录写入失败：%s（%s）", session_id, err)

    async def _reply_with_retry(self, session_id: str, agent: Agent, inputs: list[Msg]) -> str:
        """跑一轮 Agent 并映射事件流；上游瞬时错误按指数退避重试。"""
        last_error: Exception | None = None
        # range(3)：1 次首发 + 2 次重试
        for attempt in range(_MAX_TURN_RETRIES + 1):
            try:
                return await self._consume_reply(session_id, agent, inputs)
            except Exception as err:  # noqa: BLE001
                # 非瞬时错误（如参数非法、工具确定性失败）不重试，直接抛
                if not is_transient_error(err) or attempt >= _MAX_TURN_RETRIES:
                    raise
                last_error = err
                # 指数退避：网关速率类限流对固定间隔重试不敏感
                delay = _RETRY_BASE_SECONDS * (3**attempt)
                logger.warning(
                    "上游瞬时故障，%.0fs 后重试（第 %d/%d 次）：%s",
                    delay,
                    attempt + 1,
                    _MAX_TURN_RETRIES,
                    err,
                )
                # 重试提示以 error 事件发出（带 retrying=True），前端可展示「正在重试」
                self._bus.publish(
                    session_id,
                    "error",
                    {"message": f"上游瞬时故障，正在重试：{err}", "retrying": True},
                )
                # 重试时不再重复送入 inputs，避免上下文里出现两次买家发言
                # （Agent 内部已记录过这轮用户消息）
                inputs = []
                await asyncio.sleep(delay)
        raise last_error if last_error else RuntimeError("reply 重试耗尽")

    async def _consume_reply(self, session_id: str, agent: Agent, inputs: list[Msg]) -> str:
        """消费 reply_stream 的类型化事件，把 token 转成总线事件，返回最终文本。

        这是 token 的真正来源 —— 对应全链路文档里的「模型流式输出」一环。
            Msg                   → 本轮最终消息（整段文本，覆盖式）
            TextBlockDeltaEvent   → 增量片段 → 总线的 token.delta
            ToolCallStartEvent    → 记下 tool_call_id → 工具名
            ToolResultEndEvent    → 若是 Task 工具则推 plan.update，并记入漂移轨迹
        """
        final_text = ""
        # tool_call_id → 工具名，用于把 ToolResultEndEvent 关联回 Task 工具
        call_names: dict[str, str] = {}
        async for event in agent.reply_stream(inputs or None, yield_final_msg=True):
            if isinstance(event, Msg):
                # 最终消息：可能出现在流末尾，也可能在工具调用之间
                final_text = event.get_text_content() or ""
            elif isinstance(event, TextBlockDeltaEvent):
                if event.delta:
                    # 只推非空片段：前端每收到一个就 += 一次，空串会导致无意义重渲染
                    self._bus.publish(
                        session_id,
                        "token.delta",
                        {"name": agent.name, "token": event.delta},
                    )
            elif isinstance(event, ToolCallStartEvent):
                call_names[event.tool_call_id] = event.tool_call_name
            elif isinstance(event, ToolResultEndEvent):
                tool_name = call_names.get(event.tool_call_id)
                if tool_name in _TASK_TOOL_NAMES:
                    # Task 四件套的结果会改变计划，推一份快照给前端
                    self._bus.publish(session_id, "plan.update", _tasks_snapshot(agent))
                self._observe_for_drift(session_id, tool_name, event)
        return final_text

    def _observe_for_drift(self, session_id: str, tool_name: Optional[str], event: Any) -> None:
        """把一次工具结果记进漂移轨迹（开关关时零开销）。"""
        if self._drift_detector is None or not tool_name:
            return
        text = ""
        try:
            # 工具输出是 block 列表（对象或 dict 两种形态都可能），统一抽 text
            blocks = getattr(event, "output", None) or []
            text = "\n".join(
                str(getattr(block, "text", "") or (block.get("text", "") if isinstance(block, dict) else ""))
                for block in blocks
            )
        except Exception:  # noqa: BLE001 —— 观测不能影响主链路
            text = ""
        # “无候选”的判据：检索类工具返回的 hits 为空
        result_empty = bool(text) and ('"hits": []' in text or '"hits":[]' in text)
        self._drift_detector.observe_action(
            session_id, f"{tool_name} {text[:200]}", result_empty=result_empty,
        )

    async def _check_drift(self, session_id: str) -> None:
        """轮末漂移判定：命中只发事件 + 记日志。

        不在这里改写回复——本轮已结束，注入纠正提示已经来不及了；
        漂移信号的价值在于**被看见**（进事件流与 trace，供 bad case 回收）。
        """
        if self._drift_detector is None:
            return
        try:
            report = await self._drift_detector.check(session_id)
        except Exception as err:  # noqa: BLE001
            logger.warning("漂移检测异常，忽略：%s", err)
            return
        if report.drifted:
            logger.warning("检测到静默漂移（会话 %s）：%s", session_id, report.reasons or report.verdict)
            self._bus.publish(
                session_id,
                "error",
                {
                    "message": "检测到可能的目标漂移",
                    "reasons": report.reasons,
                    "verdict": report.verdict,
                },
            )

    def _publish_compression(self, session_id: str, agent: Agent, summary_before: str | None) -> None:
        """上下文压缩发生时，2.0 会把早期消息压成摘要写入 AgentState.summary，
        比对本轮前后的 summary 即可判定并上报。

        为什么用「摘要变化」而不是看消息数量：压缩是框架内部行为，
        摘要字段是唯一稳定的可观测信号。
        """
        summary_after = agent.state.summary
        if not summary_after or summary_after == summary_before:
            return
        self._bus.publish(
            session_id,
            "context.compressed",
            {
                "summary_length": len(summary_after),
                "context_messages": len(agent.state.context),
            },
        )

    async def _build_inputs(self, intent: SubmitIntentInput, session_id: str) -> list[Msg]:
        """长期记忆读路径：偏好有变化时随本轮输入注入 hint 消息。

        返回的消息列表有两种形态：
            [user_msg]
            [hint_msg, user_msg]   ← 偏好渲染结果与上次注入的不同时才加 hint
        """
        user_msg = UserMsg(intent.buyer_id, intent.raw_query)
        try:
            preferences = await self._preference_store.list_by_buyer(intent.buyer_id)
        except Exception as err:  # noqa: BLE001 —— 记忆读取失败不阻断对话
            logger.warning("读取买家偏好失败：%s", err)
            preferences = []
        if not preferences:
            return [user_msg]

        # 按与本轮 query 的相关性挑选：偏好越攒越多时，全量铺进去会把真正相关的那几条稀释。
        # dislike 不参与截断（见 PreferenceSelector 文档字符串）。
        selected = await self._preference_selector.select(
            preferences, query=intent.raw_query, top_k=self._preference_top_k,
        )
        if not selected:
            return [user_msg]

        rendered = render_preference_lines(selected)
        # 与上次注入完全一致就跳过：否则每轮都会重复占上下文
        if self._injected_preferences.get(session_id) == rendered:
            return [user_msg]
        self._injected_preferences[session_id] = rendered
        # hint 用独立 role（memory_hint），让模型能区分「系统注入的记忆」与「买家的原话」
        hint_msg = UserMsg("memory_hint", render_preference_hint(selected))
        return [hint_msg, user_msg]
