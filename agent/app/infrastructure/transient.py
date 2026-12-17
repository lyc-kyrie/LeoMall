# -*- coding: utf-8 -*-
"""transient

上游瞬时故障判定。模型层与编排层共用同一份判据，避免两处标记表各自漂移。

判据优先级：
    1. 异常类型（TimeoutError / ConnectionError）
    2. 结构化 HTTP status_code（408/425/429/5xx 可重试；其他 4xx 明确不重试）
    3. 保守的文案兜底（兼容 OpenAI 兼容网关把限流写在错误文案 / SSE 中的情况）
"""
from __future__ import annotations

import asyncio
import re

# 可重试的 HTTP 状态码：超时请求 / 限流 / 网关与服务端临时故障
_TRANSIENT_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})

# 明确的瞬时故障短语；429 用词边界匹配，避免误命中包含 429 的业务 ID/价格文本
_TRANSIENT_MESSAGE_RE = re.compile(
    r"(?:\b429\b|too many concurrent|rate[ -]?limit(?:ed)?|request rate|"
    r"too many requests|throttl(?:ing|ed)|read timeout|connect timeout|"
    r"timeout exceeded|timed out|temporarily unavailable|service unavailable|"
    r"internal server error|bad gateway|connection reset|connection error|"
    r"server disconnected|remote protocol error)",
    re.IGNORECASE,
)


def _status_code_of(error: BaseException):
    """尽量从异常对象上取 HTTP status_code（不绑定具体 SDK）。"""
    for attr in ("status_code", "status"):
        value = getattr(error, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(error, "response", None)
    value = getattr(response, "status_code", None)
    if isinstance(value, int):
        return value
    return None


def is_transient_error(error: BaseException) -> bool:
    """判断异常是否属于可重试的上游瞬时故障。"""
    if isinstance(error, (TimeoutError, asyncio.TimeoutError, ConnectionError)):
        return True
    status = _status_code_of(error)
    if status is not None:
        return status in _TRANSIENT_STATUS_CODES
    try:
        import httpx

        if isinstance(error, httpx.TimeoutException):
            return True
        if isinstance(error, httpx.TransportError):
            return True
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code in _TRANSIENT_STATUS_CODES
    except Exception:  # noqa: BLE001 —— httpx 是可选依赖
        pass
    return bool(_TRANSIENT_MESSAGE_RE.search(str(error) or ""))