# -*- coding: utf-8 -*-
"""fact_guard —— 最终回复的事实核对（纯文本、确定性、零模型调用）

对应对标 KamaAgenticRAG `core/agent/turn.py::disputed()` 的思路，按导购场景改写：

    - 核对对象：回复里出现的价格金额、引号里的商品名、goods_id 数字；
    - "已见事实"只能来自本轮工具返回的商品卡（hits），assistant 历史回答与
      模型自己的话都不算（防止自证）；
    - 命中不一致不 raise，返回结构化结果 + 可回传给模型的改写要求；
    - 没有任何商品卡（纯品类知识/闲聊）时整段跳过，避免把知识里的价格区间误判为编造。

设计取舍（宁可漏判、不可误杀）：
    1. 含"预算/以内/左右/不超过/合计/共…"等预算或汇总语境的金额直接跳过
       （它们不是商品单价断言）；
    2. 商品名只检查带引号且以品类后缀结尾的片段，并允许与已见名称共享二元词
       （"纯棉四件套" vs "轻奢纯棉刺绣水洗四件套"不算编造）；
    3. 价格按数值容差 0.01 比对，写法 199 / 199.0 / 199.00 等价。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

_PRICE_RE = re.compile(r"(?:¥|￥|RMB|人民币)?\s*(\d+(?:\.\d{1,2})?)\s*(?:元|块钱?|人民币)")
_YUAN_RE = re.compile(r"[¥￥]\s*(\d+(?:\.\d{1,2})?)")
_GOODS_ID_RE = re.compile(r"goods_id\s*[=:：]?\s*(\d+)", re.I)

# 预算/汇总语境：命中即跳过该金额，不当作商品单价断言
_BUDGET_WINDOW_RE = re.compile(r"预算|以内|以下|左右|不超过|封顶|起步|以上|之内|价位|价格区间|大概|大约")
_SUM_SENTENCE_RE = re.compile(r"合计|一共|总共|加起来|共\s*\d|两件|三件|四件|总价")

_QUOTED_RE = re.compile(r"[“\"「『]([^”\"」』]{2,30})[”\"」』]")
_NAME_SUFFIX_RE = re.compile(r"(套|款|装|机|灯|床|杯|箱|包|椅|巾|枕|被|服|鞋|帽|茶|器|桌|柜|架)$")

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")


def _to_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN 过滤


def fmt_amount(value: float) -> str:
    """199.0 → '199'；199.5 → '199.5'。"""
    rounded = round(float(value), 2)
    if abs(rounded - round(rounded)) < 1e-9:
        return str(int(round(rounded)))
    return f"{rounded:.2f}".rstrip("0").rstrip(".")


@dataclass(frozen=True)
class SeenFacts:
    """本轮已见事实：只应由工具返回的商品卡构建。"""
    prices: tuple[float, ...] = ()
    names: tuple[str, ...] = ()
    goods_ids: tuple[int, ...] = ()


def build_seen_facts(hits: Iterable[dict]) -> SeenFacts:
    prices: list[float] = []
    names: list[str] = []
    goods_ids: list[int] = []
    for hit in hits or ():
        if not isinstance(hit, dict):
            continue
        for key in ("retail_price", "counter_price"):
            value = _to_float(hit.get(key))
            if value is not None and value > 0:
                prices.append(value)
        name = str(hit.get("name") or "").strip()
        if name:
            names.append(name)
        try:
            goods_ids.append(int(hit.get("goods_id")))
        except (TypeError, ValueError):
            continue
    return SeenFacts(
        prices=tuple(tuple(dict.fromkeys(prices))),
        names=tuple(dict.fromkeys(names)),
        goods_ids=tuple(dict.fromkeys(goods_ids)),
    )


@dataclass(frozen=True)
class FactGuardResult:
    """核对结论。violated=False 表示未发现无依据断言。"""
    violated: bool = False
    bad_prices: tuple[str, ...] = ()
    bad_names: tuple[str, ...] = ()
    bad_ids: tuple[str, ...] = ()
    bad_tokens: tuple[str, ...] = ()   # 原文片段，降级清洗时按片段删句
    message: str = ""


def _bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"\s+", "", text)
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _name_matches(quoted: str, seen_names: tuple[str, ...]) -> bool:
    q = quoted.strip()
    if not q:
        return True
    q_grams = _bigrams(q)
    for name in seen_names:
        if q in name or name in q:
            return True
        if q_grams & _bigrams(name):
            return True
    return False


def check_reply(text: str, seen: SeenFacts) -> FactGuardResult:
    """核对一段最终回复：价格 / 引号商品名 / goods_id 是否都有本轮依据。"""
    if not text:
        return FactGuardResult()
    # 没有商品卡时不做价格与商品名核对（知识口径里的价格区间不是商品断言）
    has_cards = bool(seen.prices or seen.names or seen.goods_ids)

    bad_prices: list[str] = []
    bad_names: list[str] = []
    bad_ids: list[str] = []
    bad_tokens: list[str] = []

    if has_cards:
        sentences = [s for s in _SENTENCE_SPLIT_RE.split(text) if s]
        for sentence in sentences:
            if _SUM_SENTENCE_RE.search(sentence):
                continue  # 汇总句里的金额不做单价断言
            for match in _PRICE_RE.finditer(sentence):
                window = sentence[max(0, match.start() - 8) : min(len(sentence), match.end() + 4)]
                if _BUDGET_WINDOW_RE.search(window):
                    continue
                number = _to_float(match.group(1))
                if number is None:
                    continue
                if any(abs(number - price) <= 0.011 for price in seen.prices):
                    continue
                token = match.group(0).strip()
                if token not in bad_tokens:
                    bad_tokens.append(token)
                label = fmt_amount(number)
                if label not in bad_prices:
                    bad_prices.append(label)
            if not seen.prices:
                # 有商品卡但卡片没有正价（异常数据）：¥ 数字仍按无依据处理
                pass
            for match in _YUAN_RE.finditer(sentence):
                number = _to_float(match.group(1))
                if number is None or any(abs(number - price) <= 0.011 for price in seen.prices):
                    continue
                token = match.group(0).strip()
                if token not in bad_tokens:
                    bad_tokens.append(token)
                label = fmt_amount(number)
                if label not in bad_prices:
                    bad_prices.append(label)

        # 引号里的商品名：仅当带品类后缀、且与已见名称没有任何二元词重合时才判疑似编造
        for match in _QUOTED_RE.finditer(text):
            quoted = match.group(1).strip()
            if not _NAME_SUFFIX_RE.search(quoted):
                continue
            if _name_matches(quoted, seen.names):
                continue
            if quoted not in bad_names:
                bad_names.append(quoted)
            token = match.group(0).strip()
            if token not in bad_tokens:
                bad_tokens.append(token)

        for match in _GOODS_ID_RE.finditer(text):
            try:
                gid = int(match.group(1))
            except ValueError:
                continue
            if gid in seen.goods_ids:
                continue
            label = str(gid)
            if label not in bad_ids:
                bad_ids.append(label)
            token = match.group(0).strip()
            if token not in bad_tokens:
                bad_tokens.append(token)

    violated = bool(bad_prices or bad_names or bad_ids)
    if not violated:
        return FactGuardResult()

    parts: list[str] = []
    if bad_prices:
        known = "、".join(fmt_amount(p) for p in seen.prices[:6])
        parts.append(f"价格 {'、'.join(bad_prices)} 元（本轮商品卡里的价格只有：{known}）")
    if bad_names:
        parts.append(f"商品名 {'、'.join('「' + n + '」' for n in bad_names)}")
    if bad_ids:
        known_ids = "、".join(str(g) for g in seen.goods_ids[:8])
        parts.append(f"goods_id {'、'.join(bad_ids)}（本轮工具返回过的 goods_id 只有：{known_ids or '无'}）")
    message = (
        "你的回复里有本轮工具结果中找不到依据的信息：" + "；".join(parts) + "。"
        "请改写回复：只使用本轮工具返回过的价格、商品名与 goods_id，"
        "无法确认的内容改成未确认表述或删去，不要编造。"
    )
    return FactGuardResult(
        violated=True,
        bad_prices=tuple(bad_prices),
        bad_names=tuple(bad_names),
        bad_ids=tuple(bad_ids),
        bad_tokens=tuple(bad_tokens),
        message=message,
    )


def strip_unsupported_sentences(text: str, result: FactGuardResult) -> str:
    """降级清洗：删掉包含无依据片段的整句，保留其余内容。"""
    if not result.violated or not result.bad_tokens or not text:
        return text
    kept: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(text):
        if not sentence:
            continue
        if any(token in sentence for token in result.bad_tokens):
            continue
        kept.append(sentence)
    cleaned = "".join(kept).strip()
    return cleaned