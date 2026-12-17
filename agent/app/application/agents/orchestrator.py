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

from app.application.agents.card_events import extract_hits_from_events
from app.application.agents.main_agent import SessionRegistry
from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.agents.session_locks import SessionLockRegistry
from app.application.harness.drift_detector import DriftDetector
from app.application.harness.fact_guard import (
    FactGuardResult,
    build_seen_facts,
    check_reply,
    strip_unsupported_sentences,
)
from app.application.harness.loop_detector import LoopDetector
from app.application.harness.tool_budget import ToolBudgetTracker
from app.application.memory.constraint_extractor import (
    CLARIFY_HINT_TEXT,
    ConstraintExtractor,
    needs_clarify_hint,
    render_case_briefing,
)
from app.application.memory.preference_selector import (
    PreferenceSelector,
    render_preference_hint,
    render_preference_lines,
)
from app.domain.buyer.preference import BuyerPreference, PreferenceStore, dislike_keywords
from app.domain.catalog.shopping_case import ShoppingCase, ShoppingCaseStore
from app.domain.session.ports.conversation_store import (
    ConversationEventRecord,
    ConversationStore,
    ConversationTurn,
)
from app.domain.session.ports.session_store import SessionStore  # noqa: F401 —— 保留类型引用
from app.infrastructure.budget import BudgetExhausted, FALLBACK_NOTICE, get_budget
from app.infrastructure.cache.semantic_cache import SemanticCache, SemanticHit
from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.budget import init_budget
from app.infrastructure.metrics import metrics
from app.infrastructure.security.output_guard import audit_output
from app.infrastructure.transient import is_transient_error

logger = logging.getLogger(__name__)

# 对外统一的失败文案：详细异常只写日志与内部轨迹，绝不下发给买家
PUBLIC_ERROR_TEXT = "抱歉，智能助手暂时不可用，请稍后重试。"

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
    """编排层返回给 HTTP 层的最小结果（reply 文本 + 会话号 + 本轮商品卡）。"""
    shopping_session_id: str
    final_text: str
    ok: bool = True
    error_code: str = ""
    hits: tuple[dict, ...] = ()
    degraded: bool = False
    # True 表示 hits 是模型显式提交/缓存保存的有序清单，前端应保留该顺序
    explicit_cards: bool = False
    # 本轮品类知识证据（可展开引用），来自 category_insight_tool 的 tool.result
    evidence: tuple[dict, ...] = ()
    # answered / budget_exhausted / cache_hit / error —— 供评测区分"模型自认够了"与"被兜底收尾"
    stop_reason: str = "answered"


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
        recommendation_registry: Optional[RecommendationRegistry] = None,
        session_locks: Optional[SessionLockRegistry] = None,
        fact_guard_enabled: bool = True,
        tool_budget: Optional[ToolBudgetTracker] = None,
        case_store: Optional[ShoppingCaseStore] = None,
        constraint_extractor: Optional[ConstraintExtractor] = None,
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
        # 上一轮已注入的偏好条目，用于识别撤回/变更并注入显式更新提示
        self._injected_preference_items: dict[str, list[tuple[str, str]]] = {}
        # 本轮商品候选登记表（与工具共享同一实例）与同会话串行锁
        self._recommendation_registry = recommendation_registry
        self._session_locks = session_locks or SessionLockRegistry()
        # 漂移检测的成本信号：按会话记录上一次观测时的预算已用 token
        self._drift_last_tokens: dict[str, int] = {}
        # 本轮是否已执行过非幂等写工具；写操作后遇瞬时故障不再整轮重试
        self._mutating_tool_seen = False
        # 提交前事实核对（纯文本零成本；默认开）
        self._fact_guard_enabled = fact_guard_enabled
        # 每轮工具调用预算 + 参数级去重（与工具中间件共用同一实例）
        self._tool_budget = tool_budget
        # 会话级购物约束状态（与 product_search_tool 共用同一实例）
        self._case_store = case_store
        self._constraint_extractor = constraint_extractor or ConstraintExtractor({})
        if hasattr(sessions, "add_evict_hook"):
            sessions.add_evict_hook(self.forget_session_state)

    @property
    def active_session_count(self) -> int:
        return int(getattr(self._sessions, "active_session_count", 0))

    def forget_session_state(self, session_id: str) -> None:
        """会话被淘汰/清理时同步删除编排层的会话级状态，防止内存泄漏。"""
        self._injected_preferences.pop(session_id, None)
        self._injected_preference_items.pop(session_id, None)
        self._drift_last_tokens.pop(session_id, None)
        if self._recommendation_registry is not None:
            self._recommendation_registry.clear(session_id)
        if self._tool_budget is not None:
            self._tool_budget.reset(session_id)
        if self._case_store is not None:
            self._case_store.pop(session_id)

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
        """一轮对话的入口：设置会话上下文，并按 shopping_session_id 串行执行。

        同会话两条并发请求（连点/双开/SSE+同步）必须在锁内依次执行，否则会
        同时驱动同一个 Agent 实例，导致上下文交错与快照覆盖。
        """
        session_id = intent.shopping_session_id
        snapshot = ShoppingContextSnapshot(
            shopping_session_id=session_id,
            buyer_id=intent.buyer_id,
            locale=intent.locale,
            currency=intent.currency,
        )
        token = ShoppingContext.set(snapshot)
        try:
            async with self._session_locks.acquire(session_id):
                return await self._handle_intent_locked(intent)
        finally:
            # 重置 ContextVar：不 reset 会把上一会话的快照泄漏给下一个请求
            ShoppingContext.reset(token)

    async def _handle_intent_locked(self, intent: SubmitIntentInput) -> SubmitIntentOutput:
        """持锁执行的一轮完整对话（显式成功/失败结果，不再把异常伪装成正常文本）。"""
        session_id = intent.shopping_session_id
        started_at = time.monotonic()
        self._mutating_tool_seen = False
        init_budget(self._token_budget_total)
        # 每轮工具预算清零（与 ToolBudgetMiddleware 共用同一 tracker）
        if self._tool_budget is not None:
            self._tool_budget.begin_turn(session_id)
        if self._drift_detector is not None:
            self._drift_detector.start_turn(session_id, intent.raw_query)
        # 本轮候选登记表清空，确保 recommend_products_tool 只能选到本轮检索结果
        if self._recommendation_registry is not None:
            self._recommendation_registry.clear(session_id)
        # 录事件轨迹（仅配了 conversation_store 时）；另起一个队列收集本轮商品卡/知识证据
        trace = self._bus.subscribe(session_id) if self._conversation_store else None
        card_queue = self._bus.subscribe(session_id)
        card_state: dict[str, Any] = {"selected": [], "raw": [], "evidence": []}
        final_text = ""
        hits: list[dict] = []
        evidence: list[dict] = []
        ok = True
        error_code = ""
        degraded = False
        stop_reason = "answered"
        try:
            # 2) 取（或新建）本会话的 Agent 实例；历史上下文都在它身上
            agent = await self._sessions.get_or_create(session_id)
            summary_before = agent.state.summary  # 用于轮末判断是否发生了压缩
            # 语义缓存：仅首轮（无历史上下文）且非写操作意图时尝试命中
            has_history = bool(agent.state.context)
            cached = await self._lookup_cache(intent, has_history)
            if cached is not None:
                # 命中即直接返回：文本与商品卡都来自缓存，前端只收到 final
                final_text = self._guard_final_text(session_id, cached.reply)
                hits = [dict(hit) for hit in cached.hits]
                self._bus.publish(
                    session_id,
                    "final.result",
                    {
                        "text": final_text,
                        "hits": hits,
                        "explicit_cards": True,
                        "evidence": [],
                        "stop_reason": "cache_hit",
                    },
                )
                return SubmitIntentOutput(
                    shopping_session_id=session_id,
                    final_text=final_text,
                    hits=tuple(hits),
                    explicit_cards=True,
                    stop_reason="cache_hit",
                )

            # 3) 组装本轮输入（可能带偏好 hint 与购物约束 briefing）
            inputs = await self._build_inputs(intent, session_id)

            # 4) 跑 Agent（含瞬时错误重试）；预算耗尽时走确定性收尾，不伪装成异常
            budget_fallback = False
            try:
                final_text = await self._reply_with_retry(session_id, agent, inputs)
            except BudgetExhausted:
                budget_fallback = True
                degraded = True
                stop_reason = "budget_exhausted"
                logger.warning("Token 预算耗尽，改用确定性收尾：session=%s", session_id)

            # 5) 先排空本轮已产生的事件，拿到商品卡证据供事实核对
            self._drain_card_events(card_queue, card_state)
            hits = card_state["selected"] or card_state["raw"]

            if not budget_fallback:
                # 5a) 提交前事实核对：价格/商品名/goods_id 必须来自本轮工具结果
                if self._fact_guard_enabled and hits:
                    final_text = await self._apply_fact_guard(
                        session_id, agent, final_text, hits,
                    )
                    # 改写轮可能又产生工具事件，再排空一次
                    self._drain_card_events(card_queue, card_state)
                # 5b) L4 输出审核（只脱敏不阻断）
                final_text = self._guard_final_text(session_id, final_text)
                await self._check_drift(session_id, intent.buyer_id)

            # 6) 汇总本轮商品卡与知识证据：优先 recommend_products_tool 的 selected，
            #    没有显式提交时才降级用原始检索 hits（兼容旧模型）
            explicit_cards = bool(card_state["selected"])
            hits = card_state["selected"] or card_state["raw"]
            evidence = self._dedupe_evidence(card_state["evidence"])
            if budget_fallback:
                final_text = self._guard_final_text(
                    session_id, self._build_budget_fallback_reply(hits),
                )
                await self._check_drift(session_id, intent.buyer_id)

            # 7) 压缩检测 + 收尾事件 + 写缓存（hits 一并缓存，命中时仍有商品卡）
            self._publish_compression(session_id, agent, summary_before)
            self._bus.publish(
                session_id,
                "final.result",
                {
                    "text": final_text,
                    "hits": hits,
                    "explicit_cards": explicit_cards,
                    "degraded": degraded,
                    "evidence": evidence,
                    "stop_reason": stop_reason,
                },
            )
            if not budget_fallback:
                await self._remember_cache(intent, final_text, has_history, hits)
            return SubmitIntentOutput(
                shopping_session_id=session_id,
                final_text=final_text,
                hits=tuple(hits),
                degraded=degraded,
                explicit_cards=explicit_cards,
                evidence=tuple(evidence),
                stop_reason=stop_reason,
            )
        except Exception as err:  # noqa: BLE001 —— 记录完整异常，但对买家只返回统一文案
            logger.exception("MainAgent 异常：session=%s", session_id)
            ok = False
            error_code = "internal_error"
            stop_reason = "error"
            final_text = PUBLIC_ERROR_TEXT
            # 对外事件不带异常原文，避免泄露内部 URL / DSN / SQL 细节
            self._bus.publish(
                session_id,
                "error",
                {"message": PUBLIC_ERROR_TEXT, "error_code": error_code},
            )
            return SubmitIntentOutput(
                shopping_session_id=session_id,
                final_text=final_text,
                ok=ok,
                error_code=error_code,
                stop_reason=stop_reason,
            )
        finally:
            # 无论成功失败都落盘会话状态（失败内部仅告警）
            await self._sessions.persist(session_id)
            await self._record_conversation(
                intent, final_text, int((time.monotonic() - started_at) * 1000), trace,
            )
            self._bus.unsubscribe(session_id, card_queue)
            # 循环检测是"本轮内是不是在打转"的判定，轮末必须清零；
            # 阶段无关的顺序记录（SequencingTracker）则按会话保留，
            # 否则第 1 轮检索、第 3 轮下单会被误判为"未检索就下单"。
            if self._loop_detector is not None:
                self._loop_detector.reset(session_id)
            if self._drift_detector is not None:
                self._drift_detector.reset(session_id)
            self._drift_last_tokens.pop(session_id, None)

    @staticmethod
    def _drain_card_events(queue: asyncio.Queue, state: dict) -> None:
        """排空队列，累积商品卡候选与品类知识证据（可多次调用）。"""
        events: list = []
        while True:
            try:
                events.append(queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if not events:
            return
        selected, raw = extract_hits_from_events(events)
        if selected:
            state["selected"] = selected
        if raw:
            state["raw"].extend(raw)
        for event in events:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                continue
            if payload.get("tool") != "category_insight_tool":
                continue
            items = payload.get("evidence")
            if isinstance(items, list):
                state["evidence"].extend(item for item in items if isinstance(item, dict))

    @staticmethod
    def _dedupe_evidence(items: list[dict]) -> list[dict]:
        seen: set[str] = set()
        ordered: list[dict] = []
        for item in items:
            key = str(item.get("id") or item.get("source") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            ordered.append(item)
        return ordered

    async def _apply_fact_guard(
        self, session_id: str, agent: Agent, final_text: str, hits: list[dict],
    ) -> str:
        """提交前事实核对（对标 KamaAgenticRAG disputed）：

        - 纯文本比对，零额外成本；命中则把不一致清单回传模型改写一次（不重跑工具）；
        - 改写后仍不符 → 确定性删句降级；清洗后为空则退回确定性收尾文案。
        """
        seen = build_seen_facts(hits)
        result: FactGuardResult = check_reply(final_text, seen)
        if not result.violated:
            return final_text
        logger.warning("事实核对命中未确认信息（会话 %s）：%s", session_id, result.message[:160])
        self._bus.publish(
            session_id,
            "fact_guard.violated",
            {
                "stage": "pre_publish",
                "bad_prices": list(result.bad_prices),
                "bad_names": list(result.bad_names),
                "bad_ids": list(result.bad_ids),
            },
        )
        try:
            corrected = await self._reply_with_retry(
                session_id, agent, [UserMsg("fact_guard", result.message)],
            )
        except Exception as err:  # noqa: BLE001 —— 改写轮失败走确定性清洗
            logger.warning("事实核对改写轮失败，降级删句：%s", err)
            cleaned = strip_unsupported_sentences(final_text, result)
            return cleaned or self._build_budget_fallback_reply(hits)
        recheck = check_reply(corrected, seen)
        if not recheck.violated:
            logger.info("事实核对改写成功（会话 %s）", session_id)
            return corrected
        logger.warning("事实核对改写后仍不符，降级删句：%s", recheck.message[:160])
        cleaned = strip_unsupported_sentences(corrected, recheck)
        return cleaned or strip_unsupported_sentences(final_text, result) or self._build_budget_fallback_reply(hits)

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

    async def _lookup_cache(
        self, intent: SubmitIntentInput, has_history: bool,
    ) -> Optional[SemanticHit]:
        """语义缓存查询；命中时发 cache.hit 事件让过程可见（不静默复用）。"""
        if self._semantic_cache is None:
            return None
        metrics.inc("leomall_agent_semantic_cache_requests_total")
        hit = await self._semantic_cache.lookup(
            intent.buyer_id,
            intent.raw_query,
            has_history,                                    # 有历史时不查缓存（上下文变了答案会变）
            scope=await self._preference_scope(intent.buyer_id),  # 偏好指纹作为分桶
        )
        if hit is None:
            return None
        logger.info("语义缓存命中（%.4f）：%s", hit.similarity, intent.raw_query)
        metrics.inc("leomall_agent_semantic_cache_hits_total")
        self._bus.publish(
            intent.shopping_session_id,
            "cache.hit",
            {"similarity": hit.similarity, "matched_query": hit.matched_query},
        )
        return hit

    async def _remember_cache(
        self,
        intent: SubmitIntentInput,
        final_text: str,
        has_history: bool,
        hits: Optional[list[dict]] = None,
    ) -> None:
        """把本轮问题→答案（连同商品卡）写入语义缓存（只对首轮开放）。"""
        if self._semantic_cache is None:
            return
        await self._semantic_cache.remember(
            intent.buyer_id,
            intent.raw_query,
            final_text,
            has_history,
            scope=await self._preference_scope(intent.buyer_id),
            hits=hits,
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
            # 顺序：先确保会话存在 → 单事务写入买家轮+Agent 轮 → 批量写事件
            await self._conversation_store.touch_session(
                session_id, intent.buyer_id, intent.locale, intent.currency,
            )
            await self._conversation_store.append_turns(
                [
                    ConversationTurn(
                        session_id=session_id,
                        buyer_id=intent.buyer_id,
                        role="buyer",
                        content=intent.raw_query,
                    ),
                    ConversationTurn(
                        session_id=session_id,
                        buyer_id=intent.buyer_id,
                        role="agent",
                        content=final_text,
                        latency_ms=latency_ms,
                    ),
                ],
            )
            await self._conversation_store.append_events(events)
        except Exception as err:  # noqa: BLE001
            logger.warning("对话记录写入失败：%s（%s）", session_id, err)

    @staticmethod
    def _build_budget_fallback_reply(hits: list[dict]) -> str:
        """预算耗尽时的确定性收尾文案：只陈述已拿到的真实商品，不再调模型。"""
        lines = [FALLBACK_NOTICE]
        if hits:
            names = "、".join(str(hit.get("name") or "") for hit in hits[:4] if hit.get("name"))
            if names:
                lines.append(f"根据目前检索到的在售商品，可以优先看看：{names}。")
            lines.append("下方商品卡已按当前筛选结果展示，点开可查看详情。")
        else:
            lines.append("暂时还没有拿到可推荐的商品，可以补充品类、预算或换个说法再试一次。")
        return "\n".join(lines)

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
                if self._mutating_tool_seen:
                    # 本轮已经调用过下单/取消等非幂等写工具：整轮重跑可能重复执行，禁止重试
                    logger.warning("写工具已执行后遇瞬时故障，禁止整轮重试：%s", err)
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
                # 重试前通知前端清空已累积的流式文本，避免两次尝试的片段拼在一起
                self._bus.publish(
                    session_id,
                    "stream.reset",
                    {"attempt": attempt + 1, "reason": "transient_retry"},
                )
                # 重试提示以 error 事件发出（带 retrying=True）；不带异常原文，避免泄露内部信息
                self._bus.publish(
                    session_id,
                    "error",
                    {"message": "上游瞬时故障，正在重试", "retrying": True},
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
                if event.tool_call_name in ("create_order_tool", "cancel_order_tool"):
                    self._mutating_tool_seen = True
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
        budget = get_budget()
        used = budget.used if budget is not None else 0
        previous = self._drift_last_tokens.get(session_id, 0)
        tokens = max(0, used - previous)
        self._drift_last_tokens[session_id] = used
        self._drift_detector.observe_action(
            session_id,
            f"{tool_name} {text[:200]}",
            result_empty=result_empty,
            tokens=tokens,
        )

    async def _check_drift(self, session_id: str, buyer_id: str) -> None:
        """轮末漂移判定：命中只发事件 + 记日志。

        不在这里改写回复——本轮已结束，注入纠正提示已经来不及了；
        漂移信号的价值在于**被看见**（进事件流与 trace，供 bad case 回收）。
        """
        if self._drift_detector is None:
            return
        try:
            blacklist_hits: list[str] = []
            try:
                preferences = await self._preference_store.list_by_buyer(buyer_id)
                terms = [
                    keyword
                    for preference in preferences
                    if preference.kind == "dislike"
                    for keyword in dislike_keywords(preference.statement)
                ]
                if terms and hasattr(self._drift_detector, "find_blacklist_hits"):
                    blacklist_hits = self._drift_detector.find_blacklist_hits(session_id, terms)
            except Exception as err:  # noqa: BLE001
                logger.warning("漂移检测读取偏好失败，跳过黑名单信号：%s", err)
            report = await self._drift_detector.check(session_id, blacklist_hits=blacklist_hits)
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
        # 压缩后旧偏好 hint 可能已被摘要丢弃：清空注入记录，下一轮强制重注入最新偏好
        self._injected_preferences.pop(session_id, None)
        self._injected_preference_items.pop(session_id, None)
        self._bus.publish(
            session_id,
            "context.compressed",
            {
                "summary_length": len(summary_after),
                "context_messages": len(agent.state.context),
                "preferences_reinject_next_turn": True,
            },
        )

    async def _build_inputs(self, intent: SubmitIntentInput, session_id: str) -> list[Msg]:
        """组装本轮输入：偏好 hint + 购物约束 briefing + 买家原话。

        返回形如：
            [user_msg]
            [memory_hint?, shopping_case?, user_msg]
        """
        user_msg = UserMsg(intent.buyer_id, intent.raw_query)
        prefix: list[Msg] = []
        prefix.extend(await self._preference_hint_messages(intent, session_id))
        prefix.extend(self._shopping_case_messages(intent, session_id))
        return [*prefix, user_msg]

    async def _preference_hint_messages(
        self, intent: SubmitIntentInput, session_id: str,
    ) -> list[Msg]:
        """长期记忆读路径：偏好有变化时注入 memory_hint。"""
        try:
            preferences = await self._preference_store.list_by_buyer(intent.buyer_id)
        except Exception as err:  # noqa: BLE001 —— 记忆读取失败不阻断对话
            # 读取失败不等于偏好被撤回：保持上一轮注入状态，不误发撤回提示
            logger.warning("读取买家偏好失败：%s", err)
            return []
        if not preferences:
            previous_items = self._injected_preference_items.pop(session_id, [])
            self._injected_preferences.pop(session_id, None)
            if previous_items:
                withdrawn = "\n".join(
                    render_preference_lines([BuyerPreference(**{"buyer_id": intent.buyer_id, "kind": kind, "statement": statement})])
                    for kind, statement in previous_items
                )
                note = (
                    "此前 <buyer-preferences> 中的偏好已全部撤回，不再作为约束：\n"
                    f"{withdrawn}"
                )
                return [UserMsg("memory_hint", note)]
            return []

        # 按与本轮 query 的相关性挑选：偏好越攒越多时，全量铺进去会把真正相关的那几条稀释。
        # dislike 不参与截断（见 PreferenceSelector 文档字符串）。
        selected = await self._preference_selector.select(
            preferences, query=intent.raw_query, top_k=self._preference_top_k,
        )
        if not selected:
            # 已有偏好但本轮相关性筛选为空：不能把“未注入”当成“没偏好”，
            # 若此前注入过则显式告知已撤回/失效，避免旧 hint 留在上下文里被继续遵守。
            previous_items = self._injected_preference_items.pop(session_id, [])
            self._injected_preferences.pop(session_id, None)
            if previous_items:
                return [
                    UserMsg(
                        "memory_hint",
                        "此前 <buyer-preferences> 中的偏好本轮不再适用，请勿再作为约束。",
                    ),
                ]
            return []

        rendered = render_preference_lines(selected)
        current_items = [(pref.kind, pref.statement) for pref in selected]
        previous_rendered = self._injected_preferences.get(session_id)
        previous_items = self._injected_preference_items.get(session_id, [])
        # 与上次注入完全一致就跳过：否则每轮都会重复占上下文
        if previous_rendered == rendered and previous_items == current_items:
            return []

        self._injected_preferences[session_id] = rendered
        self._injected_preference_items[session_id] = current_items
        hint_body = render_preference_hint(selected)
        if previous_rendered is not None and previous_items != current_items:
            removed = [item for item in previous_items if item not in current_items]
            update_note = "以下为最新偏好，此前 <buyer-preferences> 已失效，请以本条为准。"
            if removed:
                removed_lines = "\n".join(
                    render_preference_lines(
                        [BuyerPreference(buyer_id=intent.buyer_id, kind=kind, statement=statement)],
                    )
                    for kind, statement in removed
                )
                update_note += f"\n已撤回以下偏好，不再作为约束：\n{removed_lines}"
            hint_body = f"{update_note}\n{hint_body}"
        # hint 用独立 role（memory_hint），让模型能区分「系统注入的记忆」与「买家的原话」
        return [UserMsg("memory_hint", hint_body)]

    def _shopping_case_messages(
        self, intent: SubmitIntentInput, session_id: str,
    ) -> list[Msg]:
        """会话约束状态机（对标 KamaAgenticRAG s4）：

        - 本轮原话规则抽取 → 合并进 ShoppingCase → 有变化时作废旧候选；
        - 已知约束逐条渲染成 shopping_case briefing 注入（模型只看消息，不看 Case）；
        - 只有模糊诉求且尚无任何约束时，提示模型先确认预算/品类（同会话仅提示一次）。
        """
        if self._case_store is None:
            return []
        found = self._constraint_extractor.extract(intent.raw_query)
        case = self._case_store.get(session_id)
        if case is None:
            case = ShoppingCase()
        revision = case.apply(found) if not found.is_empty else None
        if (
            revision is not None
            and revision.changed_any
            and self._recommendation_registry is not None
        ):
            # 改口/换话题：旧的候选不能继续被 recommend_products_tool 选中
            self._recommendation_registry.clear(session_id)
        self._case_store.set(session_id, case)
        briefing = render_case_briefing(case, revision)
        if needs_clarify_hint(case, intent.raw_query):
            briefing = f"{briefing}\n{CLARIFY_HINT_TEXT}" if briefing else CLARIFY_HINT_TEXT
        if not briefing:
            return []
        return [UserMsg("shopping_case", briefing)]
