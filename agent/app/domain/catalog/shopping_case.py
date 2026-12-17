# -*- coding: utf-8 -*-
"""ShoppingCase —— 多轮购物约束状态（对标 KamaAgenticRAG s4 的 Case / Revision）

解决的问题：
    此前预算 / 类目 / 属性等检索约束只靠提示词"只对提出它的那一轮生效，换话题不自动沿用"，
    多轮累积（第一轮说预算 200、第二轮说"要纯棉的"）全靠模型记上下文；
    用户改口（"说错了，预算 300"）也只能指望模型自觉。

这里把约束变成会话级结构化状态：
    - `ShoppingCase` 保存已确认的预算 / 类目 / 属性 / 新品热卖标记；
    - `apply(found)` 合并本轮抽取到的约束并返回 `CaseRevision(added / changed / dropped)`，
      同字段换值即"改口"；换话题/重来词触发 reset，旧约束作废；
    - 状态本身不直接给模型看，由应用层渲染成 briefing 注入（见 constraint_extractor）。

为什么放在 domain：纯值对象、零 IO，可独立单测。
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class BudgetRange:
    """预算区间（人民币元）。max/min 至少一个非空。"""
    min: Optional[float] = None
    max: Optional[float] = None

    @property
    def is_empty(self) -> bool:
        return self.min is None and self.max is None

    def describe(self) -> str:
        def _num(v: float) -> str:
            rounded = round(float(v), 2)
            return str(int(rounded)) if abs(rounded - round(rounded)) < 1e-9 else f"{rounded:.2f}"

        if self.min is not None and self.max is not None:
            return f"{_num(self.min)}–{_num(self.max)} 元"
        if self.max is not None:
            return f"{_num(self.max)} 元以内"
        if self.min is not None:
            return f"{_num(self.min)} 元以上"
        return "不限"


@dataclass(frozen=True)
class ExtractedConstraints:
    """本轮从用户原话中规则抽取到的约束（无 IO）。"""
    budget: Optional[BudgetRange] = None
    category_id: Optional[int] = None
    category_name: Optional[str] = None
    attributes: tuple[str, ...] = ()
    is_new: Optional[bool] = None
    is_hot: Optional[bool] = None
    drop_budget: bool = False   # "不限预算 / 取消预算"
    reset: bool = False         # "重新来 / 算了 / 换个话题"

    @property
    def is_empty(self) -> bool:
        return not (
            (self.budget is not None and not self.budget.is_empty)
            or self.category_id is not None
            or self.category_name
            or self.attributes
            or self.is_new
            or self.is_hot
            or self.drop_budget
            or self.reset
        )


@dataclass(frozen=True)
class CaseRevision:
    """一次 apply 带来的变化（字段中文标签）。"""
    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()

    @property
    def changed_any(self) -> bool:
        return bool(self.added or self.changed or self.dropped)


_LABEL_BUDGET = "预算"
_LABEL_CATEGORY = "类目"
_LABEL_ATTRIBUTES = "属性"
_LABEL_NEW = "新品"
_LABEL_HOT = "热卖"


@dataclass
class ShoppingCase:
    """会话级已确认购物约束（可变：每轮 apply 合并）。"""
    budget: Optional[BudgetRange] = None
    category_id: Optional[int] = None
    category_name: Optional[str] = None
    attributes: tuple[str, ...] = ()
    is_new: Optional[bool] = None
    is_hot: Optional[bool] = None
    # 已经追问过一次的缺项（防止连续两轮重复索要同一字段）
    asked_fields: tuple[str, ...] = field(default=())

    # ---- 查询 ----

    @property
    def is_empty(self) -> bool:
        return not (
            (self.budget is not None and not self.budget.is_empty)
            or self.category_name
            or self.category_id is not None
            or self.attributes
            or self.is_new
            or self.is_hot
        )

    def known_lines(self) -> list[tuple[str, str]]:
        """渲染 briefing 用的 (标签, 值) 列表；未设置的字段不出现。"""
        items: list[tuple[str, str]] = []
        if self.budget is not None and not self.budget.is_empty:
            items.append((_LABEL_BUDGET, self.budget.describe()))
        if self.category_name or self.category_id is not None:
            if self.category_name and self.category_id is not None:
                items.append((_LABEL_CATEGORY, f"{self.category_name}（category_id={self.category_id}）"))
            elif self.category_name:
                items.append((_LABEL_CATEGORY, self.category_name))
            else:
                items.append((_LABEL_CATEGORY, f"category_id={self.category_id}"))
        if self.attributes:
            items.append((_LABEL_ATTRIBUTES, "、".join(self.attributes)))
        if self.is_new:
            items.append((_LABEL_NEW, "只要新品"))
        if self.is_hot:
            items.append((_LABEL_HOT, "只要热卖/人气商品"))
        return items

    # ---- 合并 ----

    def apply(self, found: ExtractedConstraints) -> CaseRevision:
        """把本轮抽取到的约束合并进会话状态，返回变化摘要（同字段换值即改口）。"""
        added: list[str] = []
        changed: list[str] = []
        dropped: list[str] = []

        def _add(bucket: list[str], label: str) -> None:
            if label not in bucket:
                bucket.append(label)

        if found.reset:
            if self.budget is not None and not self.budget.is_empty:
                _add(dropped, _LABEL_BUDGET)
            if self.category_name or self.category_id is not None:
                _add(dropped, _LABEL_CATEGORY)
            if self.attributes:
                _add(dropped, _LABEL_ATTRIBUTES)
            if self.is_new:
                _add(dropped, _LABEL_NEW)
            if self.is_hot:
                _add(dropped, _LABEL_HOT)
            self.budget = None
            self.category_id = None
            self.category_name = None
            self.attributes = ()
            self.is_new = None
            self.is_hot = None

        # 预算
        if found.drop_budget and self.budget is not None:
            self.budget = None
            _add(dropped, _LABEL_BUDGET)
        if found.budget is not None and not found.budget.is_empty:
            if self.budget != found.budget:
                _add(changed if self.budget is not None else added, _LABEL_BUDGET)
                self.budget = found.budget

        # 类目（按名称/ID 任一变即认为改口）
        if found.category_name or found.category_id is not None:
            new_name = found.category_name or self.category_name
            new_id = found.category_id if found.category_id is not None else self.category_id
            if (new_name, new_id) != (self.category_name, self.category_id):
                had = bool(self.category_name or self.category_id is not None)
                _add(changed if had else added, _LABEL_CATEGORY)
                # 名称与 ID 可能来自不同类目：名称优先时清掉旧 ID，避免错配
                if found.category_name and found.category_id is None:
                    new_id = None
                if new_name and new_name != self.category_name:
                    # 新名称未带 ID：旧 ID 属于旧类目，必须清掉
                    if found.category_id is None:
                        new_id = None
                self.category_name = new_name
                self.category_id = new_id

        # 属性：并集累积
        if found.attributes:
            current = list(self.attributes)
            new_items = [a for a in found.attributes if a not in current]
            if new_items:
                self.attributes = tuple(current + new_items)
                _add(added, _LABEL_ATTRIBUTES)

        # 新品/热卖标记（只置 True，买家不主动说就不改）
        if found.is_new and not self.is_new:
            self.is_new = True
            _add(added, _LABEL_NEW)
        if found.is_hot and not self.is_hot:
            self.is_hot = True
            _add(added, _LABEL_HOT)

        # reset 后重新指定的字段：从 dropped 挪到 added/changed，避免同一标签两处出现
        for label in list(dropped):
            if label in added or label in changed:
                dropped.remove(label)
                _add(changed, label)
        return CaseRevision(added=tuple(added), changed=tuple(changed), dropped=tuple(dropped))


class ShoppingCaseStore:
    """按 shopping_session_id 保存 ShoppingCase（进程内，淘汰由装配层挂 hook）。

    重启丢失可接受：下一轮可从用户原话重新抽取，属于可重建的派生状态。
    """

    def __init__(self, max_sessions: int = 500) -> None:
        self._max_sessions = max(1, int(max_sessions))
        self._cases: "OrderedDict[str, ShoppingCase]" = OrderedDict()

    @property
    def active_session_count(self) -> int:
        return len(self._cases)

    def _touch(self, session_id: str, case: ShoppingCase) -> None:
        self._cases[session_id] = case
        self._cases.move_to_end(session_id)

    def get(self, session_id: str) -> Optional[ShoppingCase]:
        case = self._cases.get(session_id)
        if case is not None:
            self._cases.move_to_end(session_id)
        return case

    def set(self, session_id: str, case: ShoppingCase) -> None:
        self._touch(session_id, case)
        while len(self._cases) > self._max_sessions:
            self._cases.popitem(last=False)

    def pop(self, session_id: str) -> None:
        self._cases.pop(session_id, None)

    def reset(self, session_id: str) -> None:
        self._cases.pop(session_id, None)