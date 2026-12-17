# -*- coding: utf-8 -*-
"""本轮商品候选登记表（推荐卡选择契约的服务端事实源）。

product_search_tool 每次检索后把真实商品卡登记到当前会话；
模型最终选定商品后调用 recommend_products_tool(goods_ids=[...])，
服务端只按登记表中的原始商品卡生成最终推荐，避免模型伪造价格或
把未选中的探索性候选推给买家。

进程内存储即可：工具与编排器在同一个进程（worker 或 API）执行；
跨进程时由 worker 的工具写入、事件总线把选中结果带回 API。
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Iterable

# 单会话最多保留的候选数，防止异常长的会话累积过多商品卡
_MAX_CANDIDATES_PER_SESSION = 80


class RecommendationRegistry:
    """按 shopping_session_id 保存本轮召回到的商品卡（goods_id -> hit）。"""

    def __init__(self) -> None:
        self._by_session: dict[str, "OrderedDict[int, dict]"] = {}

    def record(self, session_id: str, hits: Iterable[dict]) -> None:
        bucket = self._by_session.setdefault(session_id, OrderedDict())
        for hit in hits:
            try:
                goods_id = int(hit["goods_id"])
            except (KeyError, TypeError, ValueError):
                continue
            # 同一商品多次命中：保留最新一次卡片（价格/描述以最新快照为准）
            if goods_id in bucket:
                bucket.pop(goods_id)
            bucket[goods_id] = dict(hit)
        while len(bucket) > _MAX_CANDIDATES_PER_SESSION:
            bucket.popitem(last=False)

    def select(self, session_id: str, goods_ids: Iterable[int]) -> list[dict]:
        """按模型给出的顺序返回登记过的商品卡；未登记/非法 ID 直接忽略。"""
        bucket = self._by_session.get(session_id, {})
        selected: list[dict] = []
        seen: set[int] = set()
        for raw_id in goods_ids:
            try:
                goods_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            if goods_id in seen or goods_id not in bucket:
                continue
            seen.add(goods_id)
            selected.append(dict(bucket[goods_id]))
        return selected

    def clear(self, session_id: str) -> None:
        self._by_session.pop(session_id, None)

    def candidate_ids(self, session_id: str) -> list[int]:
        return list(self._by_session.get(session_id, {}).keys())