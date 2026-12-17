# -*- coding: utf-8 -*-
"""按 shopping_session_id 串行化同会话请求的进程内锁表。

同一会话的两条并发行（前端连点、双开页、SSE+同步混用）会同时驱动同一个
MainAgent 实例，造成上下文交错与 AgentState 覆盖丢失。这里提供一个轻量
引用计数锁表：用完自动清理，避免长生命周期进程里锁字典无限增长。
跨进程场景仍需数据库乐观锁（SessionRegistry）兜底。
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import AsyncIterator


class SessionLockRegistry:
    def __init__(self, max_entries: int = 1024) -> None:
        # key -> [lock, 持有者+等待者引用数]
        self._entries: "OrderedDict[str, list]" = OrderedDict()
        self._max_entries = max_entries

    @asynccontextmanager
    async def acquire(self, session_id: str) -> AsyncIterator[None]:
        entry = self._entries.get(session_id)
        if entry is None:
            # 超过上限时清理已无人使用的旧条目
            if len(self._entries) >= self._max_entries:
                for key in list(self._entries.keys()):
                    lock, refs = self._entries[key]
                    if refs == 0 and not lock.locked():
                        self._entries.pop(key, None)
                    if len(self._entries) < self._max_entries:
                        break
            entry = [asyncio.Lock(), 0]
            self._entries[session_id] = entry
        self._entries.move_to_end(session_id)
        entry[1] += 1
        acquired = False
        try:
            await entry[0].acquire()
            acquired = True
            yield
        finally:
            lock: asyncio.Lock = entry[0]
            if acquired:
                lock.release()
            entry[1] -= 1
            if entry[1] <= 0:
                # 只有当前条目仍是同一个（未被淘汰替换）才删除
                current = self._entries.get(session_id)
                if current is entry and not lock.locked():
                    self._entries.pop(session_id, None)

    def active_count(self) -> int:
        return len(self._entries)