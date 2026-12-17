# -*- coding: utf-8 -*-
"""ToolBudgetMiddleware

工具边界上的预算与去重中间件（对标 KamaAgenticRAG 各阶段 claim()）：

    外→内顺序：ToolBudgetMiddleware → HarnessToolMiddleware → ToolResilienceMiddleware

    - 预算/去重在准入最前：被拒调用不占 Harness 的顺序记录、不触发 Loop 计数、
      也不消耗一次熔断名额；
    - 拒绝时返回 ERROR ToolChunk（工具本体不执行），文本是"可纠正的观察"，
      模型下一轮可基于已有信息收敛；
    - 发生拒绝时发一条 tool.result 事件（harness=tool_budget），便于 trace 与评测统计。
"""
from __future__ import annotations

import logging
from typing import Any, AsyncGenerator, Callable, Optional

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolBase, ToolChunk, ToolMiddlewareBase

from app.application.harness.tool_budget import ToolBudgetTracker
from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus

logger = logging.getLogger(__name__)


class ToolBudgetMiddleware(ToolMiddlewareBase):
    """每轮工具调用预算 + 参数级去重。"""

    def __init__(
        self,
        tracker: ToolBudgetTracker,
        bus: Optional[TradeEventBus] = None,
    ) -> None:
        self._tracker = tracker
        self._bus = bus

    async def on_tool_call(
        self,
        tool: ToolBase,
        input_kwargs: dict[str, Any],
        next_handler: Callable[..., AsyncGenerator[ToolChunk, None]],
    ) -> AsyncGenerator[ToolChunk, None]:
        session_id = ShoppingContext.current_session_id()
        decision = self._tracker.claim(session_id, tool.name, input_kwargs)
        if decision.rejected:
            logger.info(
                "ToolBudget 拒绝工具调用：%s（%s，已用 %d/%d）",
                tool.name,
                decision.reason,
                self._tracker.used(session_id),
                self._tracker.max_calls,
            )
            if self._bus is not None:
                self._bus.publish(
                    session_id,
                    "tool.result",
                    {
                        "tool": tool.name,
                        "harness": "tool_budget",
                        "reason": decision.reason,
                        "budget_used": self._tracker.used(session_id),
                        "budget_limit": self._tracker.max_calls,
                    },
                )
            yield ToolChunk(
                content=[TextBlock(type="text", text=decision.message)],
                state=ToolResultState.ERROR,
            )
            return
        async for chunk in next_handler(**input_kwargs):
            yield chunk