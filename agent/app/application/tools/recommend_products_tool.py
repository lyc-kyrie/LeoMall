# -*- coding: utf-8 -*-
"""recommend_products_tool：提交最终推荐商品卡清单。

为什么单独需要这个工具：
    商品卡此前走 tool.result 旁路，server 会把**所有** product_search_tool
    的原始 hits 合并取前 4，导致探索性检索的无关候选、甚至被模型按偏好
    排除的商品也会出现在卡片里。现在由模型明确选定 goods_ids：
      - 服务端只接受本轮 product_search_tool 真实登记过的商品；
      - 价格、图片等字段一律取登记表中的原始卡片，模型无法篡改；
      - server 只认 recommend_products_tool 的 selected，保证卡片与文案一致。

注意：本模块不能用 `from __future__ import annotations`——
AgentScope 用 pydantic 从函数签名动态生成 JSON schema，字符串化注解会解析失败。
"""
import json
from typing import Optional

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

from app.application.agents.recommendation_registry import RecommendationRegistry
from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus


def build_recommend_products_tool(
    registry: RecommendationRegistry,
    bus: TradeEventBus,
):
    """闭包工厂：把候选登记表与事件总线绑进工具函数。"""

    async def recommend_products_tool(
        goods_ids: list[int],
        reason: str = "",
    ) -> ToolChunk:
        """提交最终要展示给买家的商品卡清单（最多 4 件，按推荐顺序排列）。

        在组织最终回复前调用；goods_ids 必须来自本轮 product_search_tool
        或 task_dispatch 返回的真实商品，不要编造，也不要把不打算推荐的商品填进来。

        Args:
            goods_ids (`list[int]`):
                最终推荐商品的 goods_id 列表，按推荐优先级从高到低，最多 4 个。
            reason (`str`):
                可选的推荐理由摘要，仅用于过程记录，不影响商品卡字段。
        """
        session_id = ShoppingContext.current_session_id()
        if not isinstance(goods_ids, (list, tuple)):
            return ToolChunk(
                content=[TextBlock(type="text", text="[error] goods_ids 必须是整数列表")],
                state=ToolResultState.ERROR,
            )
        if not goods_ids:
            return ToolChunk(
                content=[TextBlock(type="text", text="[error] goods_ids 不能为空；没有合适商品时不要调用本工具")],
                state=ToolResultState.ERROR,
            )
        if len(goods_ids) > 4:
            return ToolChunk(
                content=[TextBlock(type="text", text="[error] 最多提交 4 个商品，请只保留最相关的商品")],
                state=ToolResultState.ERROR,
            )

        bus.publish(
            session_id,
            "tool.invoke",
            {"tool": "recommend_products_tool", "args": {"goods_ids": list(goods_ids)}},
        )
        selected = registry.select(session_id, goods_ids)
        if not selected:
            available = registry.candidate_ids(session_id)
            hint = f"本轮可用的 goods_id：{available[:20]}" if available else "本轮尚未检索到任何商品"
            bus.publish(
                session_id,
                "tool.result",
                {
                    "tool": "recommend_products_tool",
                    "selected": [],
                    "error": "goods_ids 均不在本轮检索结果中",
                },
            )
            return ToolChunk(
                content=[
                    TextBlock(
                        type="text",
                        text=f"[error] goods_ids 未命中本轮检索结果，请只使用商品卡里的 goods_id。{hint}",
                    ),
                ],
                state=ToolResultState.ERROR,
            )

        # 只把 selected 交给前端；hits 字段保留同结构便于兼容旧的收集逻辑
        bus.publish(
            session_id,
            "tool.result",
            {
                "tool": "recommend_products_tool",
                "goods_ids": [int(card["goods_id"]) for card in selected],
                "selected": selected,
                "hits": selected,
                "reason": reason,
            },
        )
        summary = [
            {"goods_id": int(card["goods_id"]), "name": card.get("name", "")}
            for card in selected
        ]
        return ToolChunk(
            content=[
                TextBlock(
                    type="text",
                    text=json.dumps(
                        {"submitted_goods_ids": [item["goods_id"] for item in summary]},
                        ensure_ascii=False,
                    ),
                ),
            ],
            state=ToolResultState.SUCCESS,
        )

    return recommend_products_tool