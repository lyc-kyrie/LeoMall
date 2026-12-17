# -*- coding: utf-8 -*-
"""从本轮事件流中提取商品卡候选。

契约：
    - recommend_products_tool 的 `selected` 是最终商品卡，优先级最高；
    - 没有调用 recommend_products_tool 时，才降级使用 product_search_tool 的原始 hits
      （兼容旧模型/旧轨迹，避免商品卡完全消失）。
"""
from __future__ import annotations

from typing import Any, Iterable


def extract_hits_from_events(events: Iterable[Any]) -> tuple[list[dict], list[dict]]:
    """返回 (selected_hits, raw_hits)。支持事件对象或 dict（payload 取 .payload）。"""
    selected: list[dict] = []
    raw: list[dict] = []
    for event in events:
        if isinstance(event, dict):
            etype = event.get("type", "")
            payload = event.get("payload")
        else:
            etype = getattr(event, "type", "")
            payload = getattr(event, "payload", None)
        if etype != "tool.result" or not isinstance(payload, dict):
            continue
        tool = payload.get("tool")
        if tool == "recommend_products_tool":
            cards = payload.get("selected")
            if isinstance(cards, list) and cards:
                # 多次提交时以最后一次为准（模型可能在纠错后重提）
                selected = [card for card in cards if isinstance(card, dict)]
        elif tool == "product_search_tool":
            hits = payload.get("hits")
            if isinstance(hits, list):
                raw.extend(hit for hit in hits if isinstance(hit, dict))
    return selected, raw


def choose_card_hits(events: Iterable[Any]) -> list[dict]:
    selected, raw = extract_hits_from_events(events)
    return selected if selected else raw