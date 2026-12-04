# -*- coding: utf-8 -*-
"""product_search_tool（leomall 版）

商品检索工具：结构化检索入参 → CatalogSearchUseCase → leomall 商品卡 JSON。
MainAgent 单干与 SearchAgent 派发两条路径共用同一工具实例。

注意：本模块不能用 `from __future__ import annotations`——
AgentScope 用 pydantic 从函数签名动态生成 JSON schema，字符串化注解会解析失败。

【在全链路里的关键作用】
    本工具除了给模型返回文本，还会把命中结果发布成 `tool.result` 事件：
        server.py 的 SSE 端点正是从这个事件里捞 hits，组装成商品卡。
    也就是说 —— 商品卡是「旁路拿到」的，不是让模型在回复里吐 JSON。
"""
import json
from typing import Optional

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus


def build_product_search_tool(usecase: CatalogSearchUseCase, bus: TradeEventBus):
    """闭包工厂：把 usecase 与事件总线绑进工具函数，返回可注册进 Toolkit 的函数。"""

    async def product_search_tool(
        normalized_query: str,
        category: Optional[str] = None,
        category_id: Optional[int] = None,
        top_k: int | str = 4,
        price_max_major: float | str | None = None,
        price_min_major: float | str | None = None,
        is_new: bool = False,
        is_hot: bool = False,
    ) -> ToolChunk:
        """检索商城在售商品（embedding + rerank 二阶段召回），返回 Top-K 真实商品卡 JSON。
        商品卡含 goods_id（对应 leomall_goods.id）、name、brief、pic_url、retail_price（元）、
        counter_price、category_name、brand_name；价格口径恒为人民币元，不涉及运费与关税。
        BFF 会用 goods_id 去 leomall 校验上架状态后才展示给用户。

        Args:
            normalized_query (`str`):
                标准化检索词，保留品类词与关键属性词（如"纯棉 四件套 送礼 200元内"）。
            category (`str | None`):
                类目名称槽位，可选，如"床上用品"、"居家日用"，用于加权召回。
            category_id (`int | None`):
                leomall 类目 ID，可选；传入后作为硬约束，只返回该类目商品。
            top_k (`int`):
                返回候选数量，默认 4，上限 4（超出会被截断）。
            price_max_major (`float | None`):
                价格上限（人民币元）。买家有预算硬约束时必传，由检索链路结构化过滤。
            price_min_major (`float | None`):
                价格下限（人民币元），可选。
            is_new (`bool`):
                只要新品，默认 False。
            is_hot (`bool`):
                只要人气推荐商品，默认 False。
        """
        # ---------- 1) 参数强转与钳制 ----------
        # 模型有时会把数字参数当字符串传，这里统一强转后再进检索链路。
        if isinstance(top_k, str):
            try:
                top_k = int(top_k)
            except ValueError:
                # 参数非法时不要抛异常（会打断 Agent 循环），返回 ERROR ToolChunk 让模型自己纠正
                return ToolChunk(
                    content=[TextBlock(type="text", text=f"[error] top_k 非法：{top_k}")],
                    state=ToolResultState.ERROR,
                )
        # 产品决策 2026-11-25：推荐上限 4，模型传更大值也截断（第 1 道钳制）
        top_k = max(1, min(int(top_k), 4))
        if isinstance(price_max_major, str):
            try:
                price_max_major = float(price_max_major)
            except ValueError:
                return ToolChunk(
                    content=[TextBlock(type="text", text=f"[error] price_max_major 非法：{price_max_major}")],
                    state=ToolResultState.ERROR,
                )
        if isinstance(price_min_major, str):
            try:
                price_min_major = float(price_min_major)
            except ValueError:
                return ToolChunk(
                    content=[TextBlock(type="text", text=f"[error] price_min_major 非法：{price_min_major}")],
                    state=ToolResultState.ERROR,
                )
        if isinstance(category_id, str):
            try:
                category_id = int(category_id)
            except ValueError:
                # 类目 ID 只是加权/过滤用，非法就当没传，不必报错
                category_id = None

        # 会话号从 ContextVar 取（orchestrator 在 handle_intent 开头 set 过），工具无需入参
        session_id = ShoppingContext.current_session_id()
        args = {
            "normalized_query": normalized_query,
            "category": category,
            "category_id": category_id,
            "top_k": top_k,
            "price_max_major": price_max_major,
            "price_min_major": price_min_major,
            "is_new": is_new,
            "is_hot": is_hot,
        }
        # ---------- 2) 广播「工具开始调用」 ----------
        # 前端/后台可用它展示过程（“正在检索商品…”），也便于 trace 回放
        bus.publish(session_id, "tool.invoke", {"tool": "product_search_tool", "args": args})
        try:
            # ---------- 3) 调用检索用例 ----------
            # is_new/is_hot 用 `or None`：False 语义是「不限制」，而不是「只要非新品」
            spec = ProductSearchSpec(
                normalized_query=normalized_query,
                category=category,
                category_id=category_id,
                top_k=top_k,
                price_max_major=price_max_major,
                price_min_major=price_min_major,
                is_new=is_new or None,
                is_hot=is_hot or None,
            )
            result = await usecase.execute(spec)
        except ValueError as err:
            # 检索参数非法（如 query 为空）：也发一条 tool.result（带 error），保证订阅方不会漏等
            bus.publish(session_id, "tool.result", {"tool": "product_search_tool", "error": str(err)})
            return ToolChunk(
                content=[TextBlock(type="text", text=f"[error] {err}")],
                state=ToolResultState.ERROR,
            )
        # ---------- 4) 广播「工具结果」——商品卡的唯一来源 ----------
        # payload 里的 hits 会被 server.py 的 SSE 循环收集，去重排序后放进 final.recommendations
        bus.publish(
            session_id,
            "tool.result",
            {
                "tool": "product_search_tool",
                "hit_count": len(result["hits"]),
                "recall_strategy": result["recall_strategy"],
                "hits": result["hits"],
            },
        )
        # ---------- 5) 给模型看结果 ----------
        # 模型只读这段 JSON 文本（用来组织话术），不负责拼商品卡结构
        return ToolChunk(
            content=[TextBlock(type="text", text=json.dumps(result, ensure_ascii=False))],
            state=ToolResultState.SUCCESS,
        )

    return product_search_tool
