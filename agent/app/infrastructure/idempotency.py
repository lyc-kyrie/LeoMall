# -*- coding: utf-8 -*-
"""意图幂等键的统一计算（API 入队与 worker 失败清理共用同一口径）。"""
from __future__ import annotations

import hashlib

IDEMPOTENCY_TTL_SECONDS = 600


def intent_fingerprint(session_id: str, raw_query: str) -> str:
    """幂等指纹：会话 + 原句的 sha256 前 32 位。同一句重复问才算重复，换句话不算。"""
    return hashlib.sha256(f"{session_id}\n{raw_query}".encode()).hexdigest()[:32]


def idempotency_key(fingerprint: str) -> str:
    return f"idem:{fingerprint}"


def idempotency_key_for_intent(session_id: str, raw_query: str) -> str:
    return idempotency_key(intent_fingerprint(session_id, raw_query))