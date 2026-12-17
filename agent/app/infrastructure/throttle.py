# -*- coding: utf-8 -*-
"""GatewayThrottle

大模型网关配额闸门：同时约束「并发数」与「请求起点间隔」。

为什么两个都要治：实测网关既报 "Too many concurrent requests"（同时在飞的请求超限），
也报 "Request rate increased too quickly"（速率爬升过快）。只限并发挡不住一批请求
同时起跑，还要把起跑时刻摊开；只限速率又挡不住长请求堆积。

进程内实现，多实例部署时需换成 Redis 令牌桶（见模块二），端口语义保持一致。
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

logger = logging.getLogger(__name__)


class GatewayThrottle:
    def __init__(self, max_concurrency: int, min_interval_seconds: float) -> None:
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._interval_lock = asyncio.Lock()
        self._min_interval = max(0.0, min_interval_seconds)
        self._last_start = 0.0

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """占用一个请求名额。

        注意调用方：流式请求必须把本上下文持有到流耗尽，否则名额会在数据还没
        读完时就被释放，限流等于没做（见 ThrottledChatModel）。
        """
        async with self._semaphore:
            await self._space_out()
            yield

    async def _space_out(self) -> None:
        if self._min_interval <= 0:
            return
        # 串行化起跑时刻，保证相邻两次请求的间隔不小于 min_interval
        async with self._interval_lock:
            wait = self._min_interval - (time.monotonic() - self._last_start)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_start = time.monotonic()


class RedisGatewayThrottle:
    """跨进程 LLM 网关闸门：基于 Redis 有序集合实现分布式并发租约与起跑间隔。

    - 并发租约：`lease:<name>` 记成员时间戳，超过 max_concurrency 时短暂退避重试；
      成员带 lease_seconds 过期兜底，进程崩溃不会永久占用名额。
    - 起跑间隔：`rate:<name>` 用 min_interval 滑窗，抢到唯一窗口名额才继续。
    - Redis 故障时 zadd_and_count 返回 0，统一按「不限流放行」降级，不阻塞主链路。
    """

    def __init__(
        self,
        cache,
        max_concurrency: int,
        min_interval_seconds: float,
        namespace: str = "leomall:llm:throttle",
        lease_seconds: float = 600.0,
        poll_seconds: float = 0.05,
    ) -> None:
        self._cache = cache
        self._max_concurrency = max(1, int(max_concurrency))
        self._min_interval = max(0.0, float(min_interval_seconds))
        self._namespace = namespace
        self._lease_seconds = max(1.0, float(lease_seconds))
        self._poll_seconds = max(0.01, float(poll_seconds))
        self._rate_key = f"{namespace}:rate"
        self._lease_key = f"{namespace}:leases"

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        member = f"{os.getpid()}-{uuid.uuid4().hex}"
        await self._acquire_interval(member)
        acquired = await self._acquire_lease(member)
        if not acquired:
            # 未抢到并发租约：不持有任何占位
            yield
            return
        try:
            yield
        finally:
            try:
                await self._cache.zrem(self._lease_key, member)
            except Exception as err:  # noqa: BLE001
                logger.debug("Redis 节流租约释放失败（等待过期）。%s", err)

    async def _acquire_interval(self, member: str) -> None:
        if self._min_interval <= 0:
            return
        while True:
            now = time.time()
            count = await self._cache.zadd_and_count(
                self._rate_key, member, now, self._min_interval,
            )
            if count <= 1:
                return
            # 没抢到窗口：移除自己的临时成员，等待下一个间隔再试
            try:
                await self._cache.zrem(self._rate_key, member)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(self._min_interval)

    async def _acquire_lease(self, member: str) -> bool:
        while True:
            now = time.time()
            count = await self._cache.zadd_and_count(
                self._lease_key, member, now, self._lease_seconds,
            )
            if count == 0:
                # Redis 故障降级为放行（zadd_and_count 约定 0 表示不可用/失败）
                return False
            if count <= self._max_concurrency:
                return True
            try:
                await self._cache.zrem(self._lease_key, member)
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(self._poll_seconds)
