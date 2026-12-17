# -*- coding: utf-8 -*-
"""BuyerPreference 值对象 + PreferenceStore 端口

买家长期偏好（"上次说不要塑料"）跨会话持久化的领域建模：
    - kind=like     正向偏好（如"喜欢小众设计"）
    - kind=dislike  负向偏好 / 黑名单（如"不要塑料材质"）
Infrastructure 提供 JSON 文件实现，生产可换 OpenSearch / PG。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
import re

VALID_KINDS = ("like", "dislike")

_DISLIKE_PREFIX_RE = re.compile(
    r"^(?:不要|不喜欢|不想要|不接受|不能|避免|避开|忌口|别买|别用|别|不买|不用|带)\s*",
)
_DISLIKE_SUFFIX_RE = re.compile(r"(?:的)?(?:材质|材料|商品|产品|东西|类型|类)\s*$")


def dislike_keywords(statement: str) -> tuple[str, ...]:
    """把一条 dislike 陈述压缩成可做子串匹配的关键词。

    “不要塑料材质” → “塑料”；“不喜欢红色” → “红色”。
    只用于检索后的候选粗过滤，拿不到关键词时回退为原句，宁可不命中也不误杀。
    """
    text = statement.strip()
    core = _DISLIKE_PREFIX_RE.sub("", text).strip()
    core = _DISLIKE_SUFFIX_RE.sub("", core).strip()
    if not core:
        return ()
    keywords = {core}
    # 去掉常见修饰词后再补一个更短的核心词，如“塑料包装”也应命中“塑料”商品
    for suffix in ("包装", "颜色", "款式"):
        if core.endswith(suffix) and len(core) > len(suffix):
            keywords.add(core[: -len(suffix)].strip())
    return tuple(k for k in keywords if k)


@dataclass(frozen=True)
class BuyerPreference:
    buyer_id: str
    kind: str  # like / dislike
    statement: str  # 一句话偏好陈述，如"不要塑料材质"
    created_at: str = ""

    def __post_init__(self) -> None:
        if self.kind not in VALID_KINDS:
            raise ValueError(f"BuyerPreference.kind 必须是 {VALID_KINDS}：{self.kind}")
        if not self.statement or not self.statement.strip():
            raise ValueError("BuyerPreference.statement required")
        if not self.created_at:
            object.__setattr__(self, "created_at", datetime.now(timezone.utc).isoformat())


class PreferenceStore(ABC):
    @abstractmethod
    async def append(self, preference: BuyerPreference) -> None:
        """追加偏好；同 buyer 同 statement 幂等去重。"""

    @abstractmethod
    async def list_by_buyer(self, buyer_id: str) -> list[BuyerPreference]:
        ...

    @abstractmethod
    async def delete(self, buyer_id: str, statement: str) -> bool:
        """按 statement **精确匹配**删除；命中返回 True，未命中返回 False。

        刻意不做模糊/向量匹配：删偏好是不可逆写操作，而“不要塑料”与
        “不要塑料包装”这类语句相似度极高，模糊匹配会误删。调用方在未命中时
        应把现存偏好列表回给模型，让它用原文重试。

        不按 kind 区分：同 statement 的 like 与 dislike 条目会一并清除。
        """
