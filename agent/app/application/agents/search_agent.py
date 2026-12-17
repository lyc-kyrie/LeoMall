# -*- coding: utf-8 -*-
"""SearchAgent

跨境商品检索专家。基于 AgentScope 2.0 Agent：
    工具集：product_search_tool（embedding+rerank 二阶段召回）
          category_insight_tool（品类洞察 RAG，选购常识）
          web_search_tool（可选，跨境政策兜底）

对外通过 task_dispatch 工具被 MainAgent 调度（SubAgent as Tool 模式）。
每次调度新建独立实例：2.0 的对话上下文内建于 AgentState，独立实例天然上下文隔离。
`build_tools()` 同时供 MainAgent 复用——主 Agent 持有同一批业务工具，可以不派发自己单干。
"""
from __future__ import annotations

from typing import Optional

from agentscope.agent import Agent, ReActConfig
from agentscope.rag import KnowledgeBase
from agentscope.tool import FunctionTool, Toolkit

from app.application.agents.context_policy import build_context_config
from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.harness.assertions import SequencingTracker
from app.application.harness.loop_detector import LoopDetector
from app.application.harness.tool_budget import ToolBudgetTracker
from app.application.prompts.loader import load_prompts
from app.application.tools.category_insight_tool import build_category_insight_tool
from app.application.tools.product_search_tool import build_product_search_tool
from app.application.tools.web_search_tool import build_web_search_tool
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.buyer.preference import PreferenceStore
from app.domain.catalog.shopping_case import ShoppingCaseStore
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


class SearchAgentFactory:
    def __init__(
        self,
        settings: Settings,
        catalog_search: CatalogSearchUseCase,
        bus: TradeEventBus,
        knowledge_base: KnowledgeBase,
        circuit_registry: CircuitBreakerRegistry,
        throttle: GatewayThrottle,
        preference_store: PreferenceStore = None,
        registry: RecommendationRegistry = None,
        sequencing: SequencingTracker = None,
        loop_detector: LoopDetector = None,
        tool_budget: Optional[ToolBudgetTracker] = None,
        case_store: Optional[ShoppingCaseStore] = None,
    ) -> None:
        self._settings = settings
        self._catalog_search = catalog_search
        self._bus = bus
        self._knowledge_base = knowledge_base
        self._circuit_registry = circuit_registry
        self._tool_budget = tool_budget
        self._case_store = case_store
        # 闸门由组装根下发，三个工厂必须共用同一个，否则各限一份等于没限
        self._throttle = throttle
        self._preference_store = preference_store
        self._registry = registry
        # 护栏判定器与主 Agent 共用同一个实例，保证会话级顺序/循环状态一致
        self._sequencing = sequencing or SequencingTracker()
        self._loop_detector = loop_detector or LoopDetector(
            repeat_threshold=settings.loop_repeat_threshold,
        )

    def _resilience(self) -> list:
        """工具中间件链：外 Harness（准入/注入过滤/Schema）、内 Resilience（超时/熔断）。

        此前这里只挂了韧性层，导致检索/网页工具完全绕过了 L3 注入过滤、
        Schema 断言、顺序校验与循环检测。现在与主 Agent 保持同一条链。
        """
        chain: list = []
        # 最外层：每轮工具预算 + 参数级去重（被拒调用不占熔断名额、不进顺序记录）
        if self._tool_budget is not None and self._settings.tool_budget_enabled:
            chain.append(ToolBudgetMiddleware(self._tool_budget, self._bus))
        if self._settings.harness_enabled:
            chain.append(
                HarnessToolMiddleware(
                    sequencing=self._sequencing,
                    loop_detector=self._loop_detector,
                    bus=self._bus,
                ),
            )
        chain.append(ToolResilienceMiddleware(self._circuit_registry, self._bus))
        return chain

    def build_tools(self) -> list[FunctionTool]:
        """SearchAgent 的业务工具集，MainAgent 单干时持有同一批（均带完整护栏）。"""
        tools = [
            FunctionTool(
                build_product_search_tool(
                    self._catalog_search,
                    self._bus,
                    preference_store=self._preference_store,
                    registry=self._registry,
                    case_store=self._case_store,
                ),
                is_read_only=True,
                middlewares=self._resilience(),
            ),
            FunctionTool(
                build_category_insight_tool(self._knowledge_base, self._bus),
                is_read_only=True,
                middlewares=self._resilience(),
            ),
        ]
        if self._settings.tavily_api_key:
            tools.append(
                FunctionTool(
                    build_web_search_tool(self._settings, self._bus),
                    is_read_only=True,
                    middlewares=self._resilience(),
                ),
            )
        return tools

    def build(self) -> Agent:
        prompts = load_prompts()["sub_agents"]["search"]
        return Agent(
            name=prompts["name"],
            system_prompt=prompts["system_prompt"],
            model=create_chat_model(self._settings, throttle=self._throttle, bus=self._bus),
            toolkit=Toolkit(tools=list(self.build_tools())),
            middlewares=build_agent_middlewares(self._settings),
            context_config=build_context_config(
                self._settings.context_size,
                self._settings.tool_result_limit,
            ),
            react_config=ReActConfig(max_iters=6),
        )
