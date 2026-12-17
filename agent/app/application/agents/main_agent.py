# -*- coding: utf-8 -*-
"""MainAgent（CommerceConcierge）

基于 AgentScope 2.0 Agent，工具集分四层：
    1. 全部业务工具（product_search / create_order / query_order / cancel_order / [web_search]）
       ——与子 Agent 持有同一批工具，简单任务主 Agent 直接单干；
    2. 内置 Task 计划四件套（TaskCreate / TaskUpdate / TaskList / TaskGet）
       ——2.0 官方计划管理，挂在 AgentState.tasks_context 上；
    3. task_dispatch——满足"可并行 / 上下文隔离 / 链深"任一条件时派发专家子 Agent；
    4. remember_preference_tool——长期记忆写路径（读路径由 orchestrator 注入 hint）。

每个 shopping_session_id 对应一个 MainAgent 实例，由 SessionRegistry 缓存；
AgentState 每轮落盘 DATA_DIR/sessions/，服务重启后恢复多轮对话；
子 Agent 则每次调度新建（上下文隔离）。

【在全链路里的位置】
    orchestrator._consume_reply → agent.reply_stream（就是本文件 build 出来的 Agent）
    本文件决定「模型能做什么」：有哪些工具、最多迭代几轮、上下文超了怎么办。
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from agentscope.agent import Agent, ReActConfig
from agentscope.state import AgentState
from agentscope.tool import (
    FunctionTool,
    TaskCreate,
    TaskGet,
    TaskList,
    TaskUpdate,
    Toolkit,
)

from app.application.agents.context_policy import build_context_config
from app.application.agents.permissions import allow_business_tools
from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.agents.search_agent import SearchAgentFactory
from app.application.agents.trade_agent import TradeAgentFactory
from app.application.harness.assertions import SequencingTracker
from app.application.harness.loop_detector import LoopDetector
from app.application.harness.tool_budget import ToolBudgetTracker
from app.application.memory.preference_selector import PreferenceSelector
from app.application.prompts.loader import load_prompts
from app.application.tools.forget_preference_tool import build_forget_preference_tool
from app.application.tools.recommend_products_tool import build_recommend_products_tool
from app.application.tools.remember_preference_tool import build_remember_preference_tool
from app.application.tools.task_dispatch_tool import build_task_dispatch_tool
from app.domain.buyer.preference import PreferenceStore
from app.domain.catalog.shopping_case import ShoppingCaseStore
from app.domain.session.ports.session_store import SessionStore
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.harness_middleware import HarnessToolMiddleware
from app.infrastructure.llm import create_chat_model
from app.infrastructure.throttle import GatewayThrottle
from app.infrastructure.resilience import (
    CircuitBreakerRegistry,
    ToolResilienceMiddleware,
)
from app.infrastructure.settings import Settings
from app.infrastructure.tool_budget_middleware import ToolBudgetMiddleware
from app.infrastructure.tracing import build_agent_middlewares

logger = logging.getLogger(__name__)


class MainAgentFactory:
    """工厂：按配置装配一个完整的 MainAgent（工具 + 中间件 + 上下文策略 + ReAct 配置）。"""

    def __init__(
        self,
        settings: Settings,
        search_factory: SearchAgentFactory,
        trade_factory: TradeAgentFactory,
        bus: TradeEventBus,
        preference_store: PreferenceStore,
        circuit_registry: CircuitBreakerRegistry,
        throttle: GatewayThrottle,
        sequencing: Optional[SequencingTracker] = None,
        loop_detector: Optional[LoopDetector] = None,
        preference_selector: Optional[PreferenceSelector] = None,
        recommendation_registry: Optional[RecommendationRegistry] = None,
        tool_budget: Optional[ToolBudgetTracker] = None,
        case_store: Optional[ShoppingCaseStore] = None,
    ) -> None:
        self._settings = settings
        self._tool_budget = tool_budget
        self._case_store = case_store
        self._search_factory = search_factory     # 检索类工具工厂（含 product_search_tool）
        self._trade_factory = trade_factory       # 交易类工具工厂（默认不启用）
        self._bus = bus                           # 工具内部要用它发 tool.invoke / tool.result
        self._preference_store = preference_store
        self._circuit_registry = circuit_registry # 工具级熔断器（按工具名分桶）
        self._throttle = throttle                 # 网关配额/限速
        # 与 orchestrator 共用同一个 selector，保证主/子 Agent 的偏好选取口径一致
        self._preference_selector = preference_selector or PreferenceSelector()
        # 本轮召回候选登记表：product_search 写入、recommend_products 读取
        self._recommendation_registry = recommendation_registry or RecommendationRegistry()
        # 护栏判定器按会话累积状态，须跨 Agent 实例共享（与熔断注册表同理）
        self._sequencing = sequencing or SequencingTracker()
        self._loop_detector = loop_detector or LoopDetector(
            repeat_threshold=settings.loop_repeat_threshold,
        )

    def _resilience(self) -> list:
        """工具中间件链。

        洋葱顺序：Harness 在外、Resilience 在内——先做准入判定（顺序/循环），
        再进超时与熔断保护；这样被硬拒的调用不会白白占用一次熔断名额。
        """
        chain: list = []
        # 最外层：每轮工具预算 + 参数级去重（子 Agent 内调用记在同一会话账上）
        if self._tool_budget is not None and self._settings.tool_budget_enabled:
            chain.append(ToolBudgetMiddleware(self._tool_budget, self._bus))
        if self._settings.harness_enabled:
            # 外：顺序断言 / 循环检测 / schema 校验 / L3 注入过滤
            chain.append(
                HarnessToolMiddleware(
                    sequencing=self._sequencing,
                    loop_detector=self._loop_detector,
                    bus=self._bus,
                ),
            )
        # 内：超时 + 熔断（走到这里说明调用已被准入）
        chain.append(ToolResilienceMiddleware(self._circuit_registry, self._bus))
        return chain

    def build(self, restored_state: Optional[AgentState] = None) -> Agent:
        """装配 MainAgent。restored_state 非空时即「恢复历史会话」，否则是全新会话。"""
        prompts = load_prompts()["main_agent"]  # prompts/leomall.yml 里的 main_agent 段

        # leomall 集成：订单类工具默认关闭。Agent 只在自己的 SQLite 里造"影子订单"，
        # 与商城主库不一致；下单统一引导用户走 leomall 原生购物车/结算流程。
        trade_tools = (
            self._trade_factory.build_tools()
            if self._settings.enable_trade_tools
            else []
        )

        tools = [
            # 1. 业务工具：与子 Agent 同一批，主 Agent 可单干
            *self._search_factory.build_tools(),
            *trade_tools,
            # 2. 内置 Task 计划工具（is_state_injected，挂 AgentState.tasks_context）
            TaskCreate(),
            TaskUpdate(),
            TaskList(),
            TaskGet(),
            # 3. SubAgent as Tool 调度（is_concurrency_safe 默认为 True，
            #    主 Agent 同一轮发起的多个派发会被 2.0 并发批执行）
            FunctionTool(
                build_task_dispatch_tool(
                    self._search_factory,
                    self._trade_factory,
                    self._bus,
                    preference_store=self._preference_store,
                    preference_selector=self._preference_selector,
                    preference_top_k=self._settings.preference_top_k,
                    subagent_inject=self._settings.preference_subagent_inject,
                    allow_trade=self._settings.enable_trade_tools,
                ),
                is_concurrency_safe=True,
                middlewares=self._resilience(),
            ),
            # 4. 长期记忆写路径（“我不喜欢塑料” → 写入 PreferenceStore）
            FunctionTool(
                build_remember_preference_tool(self._preference_store, self._bus),
                middlewares=self._resilience(),
            ),
            # 5. 长期记忆撤回路径（买家说“以后不用避开塑料了”）
            FunctionTool(
                build_forget_preference_tool(self._preference_store, self._bus),
                middlewares=self._resilience(),
            ),
            # 6. 最终推荐商品卡提交（服务端只认这里选定的 goods_ids，保证卡片与文案一致）
            FunctionTool(
                build_recommend_products_tool(self._recommendation_registry, self._bus),
                is_read_only=True,
                middlewares=self._resilience(),
            ),
        ]

        # allow_business_tools：按白名单裁剪权限（只放行业务相关工具，杜绝误调内部工具）
        return allow_business_tools(
            Agent(
                name=prompts["name"],
                system_prompt=prompts["system_prompt"],  # 人设 + 工具规范 + 回复约定
                # 模型：这里负责网关配额与备用模型回退（见 llm.create_chat_model）
                model=create_chat_model(self._settings, throttle=self._throttle, bus=self._bus),
                toolkit=Toolkit(tools=tools),
                middlewares=build_agent_middlewares(self._settings),  # 追踪/日志等 Agent 级中间件
                # 上下文策略：窗口超 75% 触发压缩，压缩后保留 15%
                context_config=build_context_config(
                    self._settings.context_size,
                    self._settings.tool_result_limit,
                ),
                state=restored_state,  # 非空 = 从磁盘快照恢复多轮上下文
                react_config=ReActConfig(max_iters=15),  # 一轮最多 15 次「想→调工具→看结果」
            ),
        )


class SessionRegistry:
    """按 shopping_session_id 缓存 MainAgent 实例，支撑多轮对话；
    AgentState 经 SessionStore 端口落盘（SQLite 或文件），服务重启后恢复。"""

    def __init__(
        self,
        main_factory: MainAgentFactory,
        session_store: SessionStore,
        max_sessions: int = 200,
        idle_ttl_seconds: float = 1800.0,
    ) -> None:
        self._main_factory = main_factory
        self._session_store = session_store
        self._agents: dict[str, Agent] = {}  # 进程内缓存：同一会话复用同一 Agent（含上下文）
        # 每个会话当前已落盘的快照版本，用于乐观锁写回（多进程同会话并发保护）
        self._versions: dict[str, int] = {}
        self._max_sessions = max(1, max_sessions)
        self._idle_ttl_seconds = max(0.0, idle_ttl_seconds)
        self._last_access: dict[str, float] = {}
        self._evict_hooks: list[Callable[[str], None]] = []

    def add_evict_hook(self, hook: Callable[[str], None]) -> None:
        self._evict_hooks.append(hook)

    @property
    def active_session_count(self) -> int:
        return len(self._agents)

    def _touch(self, shopping_session_id: str) -> None:
        now = time.monotonic()
        self._last_access[shopping_session_id] = now
        if shopping_session_id in self._agents:
            # dict 保序：pop+重新插入相当于 LRU move_to_end
            agent = self._agents.pop(shopping_session_id)
            self._agents[shopping_session_id] = agent

    def _drop_session(self, shopping_session_id: str) -> None:
        self._agents.pop(shopping_session_id, None)
        self._versions.pop(shopping_session_id, None)
        self._last_access.pop(shopping_session_id, None)
        for hook in self._evict_hooks:
            try:
                hook(shopping_session_id)
            except Exception as err:  # noqa: BLE001 —— 清理 hook 失败不影响主链路
                logger.warning("会话淘汰清理回调失败：%s（%s）", shopping_session_id, err)

    async def _evict_if_needed(self, protected_session_id: str) -> None:
        """按空闲 TTL 与容量 LRU 淘汰会话：先落盘再删内存与关联状态，防内存泄漏。"""
        now = time.monotonic()
        expired = [
            sid for sid, last in self._last_access.items()
            if sid != protected_session_id
            and self._idle_ttl_seconds > 0
            and now - last > self._idle_ttl_seconds
        ]
        for sid in expired:
            await self.persist(sid)
            self._drop_session(sid)
        while len(self._agents) >= self._max_sessions:
            oldest = next(
                (sid for sid in self._agents if sid != protected_session_id),
                None,
            )
            if oldest is None:
                break
            await self.persist(oldest)
            self._drop_session(oldest)

    async def get_or_create(self, shopping_session_id: str) -> Agent:
        """取会话 Agent：缓存命中直接返回；否则先尝试恢复磁盘状态，再新建并缓存。"""
        if shopping_session_id in self._agents:
            now = time.monotonic()
            last = self._last_access.get(shopping_session_id, now)
            if self._idle_ttl_seconds > 0 and now - last > self._idle_ttl_seconds:
                # 空闲过久：内存实例淘汰，从持久化快照重建最新上下文
                self._drop_session(shopping_session_id)
        await self._evict_if_needed(shopping_session_id)
        if shopping_session_id not in self._agents:
            restored_state, version = await self._try_restore_with_version(shopping_session_id)
            self._versions[shopping_session_id] = version
            self._agents[shopping_session_id] = self._main_factory.build(restored_state)
        self._touch(shopping_session_id)
        return self._agents[shopping_session_id]

    async def persist(self, shopping_session_id: str) -> None:
        """每轮对话结束后落盘 AgentState 快照；失败仅告警不影响主链路。"""
        agent = self._agents.get(shopping_session_id)
        if agent is None:
            return
        self._touch(shopping_session_id)
        version = self._versions.get(shopping_session_id, 0)
        try:
            # model_dump_json：把整个 AgentState（context/summary/tasks_context…）序列化
            ok = await self._session_store.save(
                shopping_session_id,
                agent.state.model_dump_json(),
                expected_version=version,
            )
            if ok is False:
                # 乐观锁冲突：另一个进程已写入更新版本。不强行覆盖，改为用库里的
                # 最新快照重建本地 Agent，下一轮基于最新版本继续（避免下一轮拿着
                # 已刷新的 version 把陈旧本地上下文再次覆盖到先写者之上）。
                raw, latest_version = await self._session_store.load_with_version(shopping_session_id)
                self._versions[shopping_session_id] = latest_version
                logger.warning(
                    "会话状态落盘版本冲突，已跳过本次覆盖并重载最新快照：%s（expected=%s, latest=%s）",
                    shopping_session_id,
                    version,
                    latest_version,
                )
                if raw:
                    try:
                        state = AgentState.model_validate_json(raw)
                        self._agents[shopping_session_id] = self._main_factory.build(state)
                    except Exception as reload_err:  # noqa: BLE001 —— 重载失败保留本地实例
                        logger.warning(
                            "冲突后重载会话快照失败，保留本地实例：%s（%s）",
                            shopping_session_id,
                            reload_err,
                        )
            else:
                self._versions[shopping_session_id] = version + 1
        except Exception as err:  # noqa: BLE001
            logger.warning("会话状态落盘失败：%s（%s）", shopping_session_id, err)

    async def _try_restore(self, shopping_session_id: str) -> Optional[AgentState]:
        state, _ = await self._try_restore_with_version(shopping_session_id)
        return state

    async def _try_restore_with_version(
        self, shopping_session_id: str,
    ) -> tuple[Optional[AgentState], int]:
        """三级容错：读失败 → 新会话；无快照 → 新会话；快照损坏 → 新会话。绝不阻断对话。"""
        try:
            raw, version = await self._session_store.load_with_version(shopping_session_id)
        except Exception as err:  # noqa: BLE001 —— 存储不可用时按新会话继续，不阻断对话
            logger.warning("会话状态读取失败，按新会话处理：%s（%s）", shopping_session_id, err)
            return None, 0
        if raw is None:
            return None, version
        try:
            state = AgentState.model_validate_json(raw)
            logger.info("会话状态已恢复：%s（%d 条上下文）", shopping_session_id, len(state.context))
            return state, version
        except Exception as err:  # noqa: BLE001 —— 快照损坏按新会话处理
            logger.warning("会话状态恢复失败，按新会话处理：%s（%s）", shopping_session_id, err)
            return None, version
