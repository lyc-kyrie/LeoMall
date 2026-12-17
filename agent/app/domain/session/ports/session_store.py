# -*- coding: utf-8 -*-
"""SessionStore 端口

AgentState 快照的存取抽象。四期之前 SessionRegistry 直接依赖了具体的
JsonFileSessionStore，破坏了洋葱架构的依赖方向，这里补上端口。

接口是 async 的：文件实现同步即可完成，但数据库/Redis 实现必须异步，
端口按更严格的一方定义，避免换实现时改调用方。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional


class SessionStore(ABC):
    @abstractmethod
    async def save(
        self,
        session_id: str,
        state_json: str,
        expected_version: Optional[int] = None,
    ) -> bool:
        """保存 AgentState 全量快照（JSON 字符串）。

        expected_version 非空时做乐观锁校验：版本不一致返回 False 且不覆盖。
        """

    @abstractmethod
    async def load(self, session_id: str) -> Optional[str]:
        """读取快照；不存在返回 None。"""

    async def load_with_version(self, session_id: str) -> tuple[Optional[str], int]:
        """读取快照与其版本号（不支持版本的存储默认版本 0）。"""
        return await self.load(session_id), 0
