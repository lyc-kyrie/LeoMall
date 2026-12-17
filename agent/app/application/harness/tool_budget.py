# -*- coding: utf-8 -*-
"""tool_budget —— 每轮工具调用预算 + 参数级去重（对标 KamaAgenticRAG `Budget` / `claim()`）

为什么需要它：
    - `ReActConfig(max_iters=15)` 只是硬上限，模型在一个工具上换着说法反复搜，
      token 会一路烧到上限；
    - 现有 LoopDetector 只在"同一工具连续 3 次"时给软提示，拦不住第 2 次
      完全相同的调用；
    - 本模块把"别重复搜 / 别无限查"从提示词祈使句变成机制：重复按参数 key 直接拒，
      预算耗尽返回可纠正的观察文本（不 raise、不打断 Agent 循环）。

口径：
    - 所有业务工具共用一份每轮预算（默认 6 次，见 Settings.tool_budget_per_turn）；
    - 子 Agent 内的工具调用也记在同一个 shopping_session_id 账上（防止 task_dispatch
      成为预算漏洞）；
    - Task 计划四件套（TaskCreate/Update/List/Get）不计费；
    - 相同工具 + 归一化参数 = 重复：直接拒绝且不扣预算；新调用扣 1；扣满后拒绝；
    - 会话淘汰时由装配层调用 reset()，防止进程内状态无限增长。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# 内置 Task 计划工具：只是组织思路，不占检索预算
_EXEMPT_TOOLS = frozenset({"TaskCreate", "TaskUpdate", "TaskList", "TaskGet"})

DUPLICATE_MESSAGE = (
    "[error] 这个查询本轮已经执行过，请使用已有结果或换一个条件；"
    "不要用相同参数重复调用同一个工具。"
)
EXHAUSTED_MESSAGE = (
    "[error] 本轮工具调用预算已耗尽，请根据已知信息直接回答买家，"
    "并说明哪些信息尚未确认；不要继续调用工具。"
)


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    reason: str = ""     # duplicate / exhausted
    message: str = ""

    @property
    def rejected(self) -> bool:
        return not self.allowed


@dataclass
class _TurnState:
    calls: int = 0
    done: set[str] = field(default_factory=set)


def _normalize_value(value):
    if isinstance(value, bool):
        return True  # False 只是"不限制"默认值，归一化时被调用方丢弃
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    if isinstance(value, str):
        text = re.sub(r"\s+", " ", value.strip())
        # 模型常把数字参数写成字符串（"300" vs 300.0）：纯数字串按数值归一，
        # 否则同一查询换个入参类型就会绕过重复检测、白扣一次预算。
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
            return round(float(text), 2)
        return text.casefold()
    if isinstance(value, (list, tuple)):
        return sorted(_normalize_value(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def normalize_call_key(tool_name: str, input_kwargs: dict | None) -> str:
    """把一次调用归一化成稳定 key（供预算去重与 LoopDetector 参数级检测共用）。

    去噪规则：None / "" / False 视作缺省；数字保留两位；字符串去空白转小写；
    列表/元组排序（goods_ids 顺序不影响语义）；键按字典序。
    """
    items = []
    for key in sorted((input_kwargs or {}).keys()):
        value = input_kwargs[key]
        if value is None:
            continue
        if value is False:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        items.append([key, _normalize_value(value)])
    return f"{tool_name}:{json.dumps(items, ensure_ascii=False, sort_keys=True)}"


class ToolBudgetTracker:
    """按会话统计本轮工具调用次数与已执行调用 key。"""

    def __init__(self, max_calls_per_turn: int = 6, max_sessions: int = 500) -> None:
        self._max_calls = max(0, int(max_calls_per_turn))
        self._max_sessions = max(1, int(max_sessions))
        self._turns: dict[str, _TurnState] = {}

    @property
    def max_calls(self) -> int:
        return self._max_calls

    def _bucket(self, session_id: str) -> _TurnState:
        if session_id not in self._turns and len(self._turns) >= self._max_sessions:
            oldest = next(iter(self._turns))
            self._turns.pop(oldest, None)
        return self._turns.setdefault(session_id, _TurnState())

    def begin_turn(self, session_id: str) -> None:
        """一轮意图开始：清空该会话的次数与去重集合。"""
        if session_id not in self._turns and len(self._turns) >= self._max_sessions:
            oldest = next(iter(self._turns))
            self._turns.pop(oldest, None)
        self._turns[session_id] = _TurnState()

    def claim(self, session_id: str, tool_name: str, input_kwargs: dict | None) -> BudgetDecision:
        """申请一次工具调用：允许 / 重复拒绝 / 预算耗尽拒绝。"""
        if tool_name in _EXEMPT_TOOLS:
            return BudgetDecision(True)
        state = self._bucket(session_id)
        if self._max_calls <= 0:
            return BudgetDecision(False, "exhausted", EXHAUSTED_MESSAGE)
        key = normalize_call_key(tool_name, input_kwargs)
        if key in state.done:
            return BudgetDecision(False, "duplicate", DUPLICATE_MESSAGE)
        if state.calls >= self._max_calls:
            return BudgetDecision(False, "exhausted", EXHAUSTED_MESSAGE)
        state.calls += 1
        state.done.add(key)
        return BudgetDecision(True)

    def used(self, session_id: str) -> int:
        state = self._turns.get(session_id)
        return state.calls if state else 0

    def remaining(self, session_id: str) -> int:
        return max(0, self._max_calls - self.used(session_id))

    def reset(self, session_id: str) -> None:
        """会话淘汰/清理时调用，防止进程内状态无限增长。"""
        self._turns.pop(session_id, None)