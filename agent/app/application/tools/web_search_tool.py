# -*- coding: utf-8 -*-
"""web_search_tool

Web 实时资料兜底工具（Tavily HTTP API）：商品评测、品牌口碑、通用生活知识等
模型知识覆盖不到的问题走这里（只做国内商城导购相关的外部资料补充）。

TAVILY_API_KEY 未配置时组装根不注册本工具（Agent 看不到它）。

注意：本模块不能用 `from __future__ import annotations`（AgentScope schema 生成依赖运行时注解）。
"""
import json

import httpx
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.settings import Settings

_TAVILY_ENDPOINT = "https://api.tavily.com/search"


def build_web_search_tool(settings: Settings, bus: TradeEventBus):
    api_key = settings.tavily_api_key
    client: httpx.AsyncClient | None = None

    async def web_search_tool(query: str, max_results: int = 5) -> ToolChunk:
        """联网搜索外部实时资料（商品评测、品牌口碑、通用生活知识）。

        Args:
            query (`str`):
                搜索关键词，如 "露营灯 选购 评测"。
            max_results (`int`):
                返回结果条数，默认 5，最多 10。
        """
        nonlocal client
        session_id = ShoppingContext.current_session_id()
        bus.publish(session_id, "tool.invoke", {"tool": "web_search_tool", "args": {"query": query}})
        try:
            count = max(1, min(int(max_results), 10))
        except (TypeError, ValueError):
            count = 5
        try:
            if client is None:
                client = httpx.AsyncClient(timeout=15)
            response = await client.post(
                _TAVILY_ENDPOINT,
                json={
                    "api_key": api_key,
                    "query": query,
                    "max_results": count,
                    "search_depth": "basic",
                },
            )
            response.raise_for_status()
            body = response.json()
            results = [
                {"title": item.get("title", ""), "url": item.get("url", ""), "content": item.get("content", "")[:500]}
                for item in body.get("results", [])
            ]
        except (httpx.HTTPError, ValueError) as err:
            bus.publish(session_id, "tool.result", {"tool": "web_search_tool", "error": str(err)})
            return ToolChunk(
                content=[TextBlock(type="text", text=f"[error] web 搜索失败：{err}")],
                state=ToolResultState.ERROR,
            )
        bus.publish(session_id, "tool.result", {"tool": "web_search_tool", "hit_count": len(results)})
        return ToolChunk(
            content=[TextBlock(type="text", text=json.dumps({"results": results}, ensure_ascii=False))],
            state=ToolResultState.SUCCESS,
        )

    return web_search_tool
