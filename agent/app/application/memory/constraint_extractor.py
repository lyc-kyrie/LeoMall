# -*- coding: utf-8 -*-
"""constraint_extractor —— 从买家原话中规则抽取购物约束 + 渲染 Case briefing

对标 KamaAgenticRAG `workflows/s4.py::conditions_in / briefing`：

    - 规则抽取（正则 + 类目别名表 + 有限属性词表），**不调用模型**；
    - 同一字段在一句话里出现多个不同取值（分不清）→ 不取值，交给模型去澄清；
    - 抽不出来不是错误：模型仍可按原逻辑自行理解问句；
    - briefing 把已知约束逐条列全 + 改口/取消单独说明（模型只看消息，不看 Case 对象）。

设计取舍：
    - 预算只认元/块（商城价格口径恒为 CNY），带"千/万"的做简单换算；
    - 类目只认目录快照里的类目名（最长匹配），避免把"四件套 / 被套"这类属性词当类目；
    - 属性词表刻意保持小：宁可少抽，不可把普通形容词误当硬约束；
    - reset 词表刻意收窄：只认明确的"重新来 / 算了 / 换个话题"，"换个"不算
      （买家说"换个纯棉的"通常只是换商品，不是清空预算）。
"""
from __future__ import annotations

import re
from typing import Iterable, Mapping, Optional

from app.domain.catalog.shopping_case import (
    BudgetRange,
    CaseRevision,
    ExtractedConstraints,
    ShoppingCase,
)

_MAX_BUDGET = 1_000_000.0

# "预算300元 / 300元以内 / 不超过500" —— 上限候选
_BUDGET_MAX_PATTERNS = (
    re.compile(r"预算\s*(?:是|为|在|约|大概|有|给)?\s*(\d+(?:\.\d+)?)\s*(?:元|块)?"),
    re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|块)?\s*(?:以内|之内|内|以下|封顶|左右|上下)"),
    re.compile(r"(?:不超过|最多|别超过|不要超过|封顶)\s*(\d+(?:\.\d+)?)\s*(?:元|块)?"),
)
# "100到200元 / 100-200元"
_BUDGET_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:元|块)?\s*(?:[-~至到])\s*(\d+(?:\.\d+)?)\s*(?:元|块)",
)
# "200元以上 / 200起"
_BUDGET_MIN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|块)?\s*(?:以上|起步|起)")

_DROP_BUDGET_RE = re.compile(r"(?:不限|没有|取消|去掉|不需要)\s*(?:预算|价格|价位)")
_RESET_RE = re.compile(r"重新来|重来|重新推荐|重新开始|重新帮我|算了|不买了|换个话题|清空条件|取消之前的条件")

# 有限属性词表（选购关注点）：只抽这些明确带商品属性的词
_ATTRIBUTE_LEXICON = (
    "纯棉", "有机", "防水", "便携", "轻便", "静音", "可折叠", "折叠",
    "大容量", "加厚", "透气", "防滑", "保温", "加热", "送礼", "夏季", "冬季", "简约",
)
_NEW_RE = re.compile(r"新品|新款|新上市")
_HOT_RE = re.compile(r"热卖|人气|爆款|热销")

# 缺关键条件时的追问提示
_CLARIFY_HINT = (
    "如果检索缺少必要条件（例如买家只说\"便宜点的/推荐一下\"，没有预算口径或品类），"
    "先用一句话向买家确认预算或品类后再检索；若买家已给出其中一项，直接按已有条件检索。"
)
_VAGUE_QUERY_RE = re.compile(r"便宜|实惠|性价比|推荐|好一点|划算|看看")


def _valid_amount(value: float) -> bool:
    return 0 < value <= _MAX_BUDGET


def _to_amount(text: str) -> Optional[float]:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    if "万" in text:
        value *= 10000
    elif "千" in text:
        value *= 1000
    return value if _valid_amount(value) else None


class ConstraintExtractor:
    """规则版约束抽取器。categories: {category_id: category_name}（来自商品快照）。"""

    def __init__(self, categories: Optional[Mapping[int, str]] = None) -> None:
        self._categories: dict[int, str] = dict(categories or {})
        # 最长匹配优先：'户外照明' 优先于更短的别名
        self._sorted_categories: list[tuple[str, int]] = sorted(
            ((name, cid) for cid, name in self._categories.items() if name),
            key=lambda pair: len(pair[0]),
            reverse=True,
        )

    def extract(self, text: str) -> ExtractedConstraints:
        raw = (text or "").strip()
        if not raw:
            return ExtractedConstraints()

        reset = bool(_RESET_RE.search(raw))
        drop_budget = bool(_DROP_BUDGET_RE.search(raw))
        budget = self._extract_budget(raw)
        category_id, category_name = self._extract_category(raw)
        attributes = tuple(attr for attr in _ATTRIBUTE_LEXICON if attr in raw)
        is_new = True if _NEW_RE.search(raw) else None
        is_hot = True if _HOT_RE.search(raw) else None

        return ExtractedConstraints(
            budget=budget,
            category_id=category_id,
            category_name=category_name,
            attributes=attributes,
            is_new=is_new,
            is_hot=is_hot,
            drop_budget=drop_budget,
            reset=reset,
        )

    # ---- 预算 ----

    def _extract_budget(self, text: str) -> Optional[BudgetRange]:
        range_match = _BUDGET_RANGE_RE.search(text)
        if range_match:
            low = _to_amount(range_match.group(1))
            high = _to_amount(range_match.group(2))
            if low is not None and high is not None:
                if low > high:
                    low, high = high, low
                # 区间句里可能同时被"XX元以内"规则捕到同一上限：一致视为同一条件
                max_candidates = self._collect_amounts(_BUDGET_MAX_PATTERNS, text)
                if max_candidates and max_candidates != {high}:
                    return None  # 冲突（如"100-200元，预算300元"），不取值交给模型澄清
                return BudgetRange(min=low, max=high)

        max_candidates = self._collect_amounts(_BUDGET_MAX_PATTERNS, text)
        if len(max_candidates) > 1:
            return None  # 同一句出现多个不同预算上限：分不清，不取值
        min_candidates = self._collect_amounts((_BUDGET_MIN_RE,), text)
        if len(min_candidates) > 1:
            return None
        if max_candidates and min_candidates:
            return None  # 同时出现上下限表述：交给模型澄清

        budget_max = next(iter(max_candidates), None)
        budget_min = next(iter(min_candidates), None)

        # 区间句里只匹配到上限（如 "200-300元以内" 语义模糊）时也走这里：只拿到一个→取上限
        if budget_max is None and budget_min is None:
            return None
        if budget_max is not None and budget_min is not None and budget_min > budget_max:
            return None
        return BudgetRange(min=budget_min, max=budget_max)

    @staticmethod
    def _collect_amounts(patterns: Iterable[re.Pattern], text: str) -> set[float]:
        found: set[float] = set()
        for pattern in patterns:
            for match in pattern.finditer(text):
                value = _to_amount(match.group(1))
                if value is not None:
                    found.add(value)
        return found

    # ---- 类目 ----

    def _extract_category(self, text: str) -> tuple[Optional[int], Optional[str]]:
        for name, cid in self._sorted_categories:
            if name and name in text:
                return cid, name
        return None, None


def render_case_briefing(case: ShoppingCase, revision: Optional[CaseRevision] = None) -> str:
    """把会话级购物约束渲染成注入模型的消息体；无已知约束且无变化时返回空串。"""
    known = case.known_lines()
    if not known and not (revision is not None and revision.changed_any):
        return ""
    lines: list[str] = []
    if known:
        lines.append("【本轮已确认的购物约束】")
        lines.extend(f"- {label}：{value}" for label, value in known)
    if revision is not None and revision.changed_any:
        parts: list[str] = []
        if revision.changed:
            parts.append("变更：" + "、".join(revision.changed))
        if revision.added:
            parts.append("新增：" + "、".join(revision.added))
        if revision.dropped:
            parts.append("取消：" + "、".join(revision.dropped))
        if parts:
            lines.append(
                "约束更新说明：" + "；".join(parts)
                + "。基于旧约束查到的商品与推荐结果不再适用，请按最新约束重新检索与推荐。",
            )
    return "\n".join(lines)


def needs_clarify_hint(case: ShoppingCase, raw_query: str) -> bool:
    """句子里只有模糊诉求、且 case 尚无任何已知约束时，提示模型先确认关键条件。

    同一会话只提示一次（记录在 case.asked_fields），避免连续多轮重复要求追问。
    """
    if not case.is_empty:
        return False
    if "clarify" in case.asked_fields:
        return False
    if not _VAGUE_QUERY_RE.search(raw_query or ""):
        return False
    case.asked_fields = tuple(case.asked_fields) + ("clarify",)
    return True


CLARIFY_HINT_TEXT = _CLARIFY_HINT