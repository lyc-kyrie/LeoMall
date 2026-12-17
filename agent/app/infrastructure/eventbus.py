# -*- coding: utf-8 -*-
"""TradeEventBus

把 Agent 流式事件、工具调用事件统一汇聚到一个异步发布订阅总线，
Presentation 层按 shopping_session_id 订阅后推送给前端 WebSocket。

事件类型与事件语义一一对应：
    agent.dispatch      子 Agent 被调度
    tool.invoke         工具开始执行
    tool.result         工具执行完成
    token.delta         流式 token 增量
    plan.update         Task 计划变更
    context.compressed  上下文压缩发生（三期：Context 工程）
    model.fallback      主模型限流重试用尽，已回退到备用模型（四期）
    cache.hit           语义缓存命中，本轮未调模型（四期）
    task.queued         意图已入队，等待 worker 领取（四期）
    task.started        worker 已开始处理（四期）
    final.result        最终回复
    error               异常

【在全链路里的位置】
    这是「token 到前端」的旁路通道：
      orchestrator 发 token.delta  →  bus 分发  →  server.py 的 SSE 生成器收 → 前端逐字渲染
    以及「商品卡到前端」的旁路通道：
      product_search_tool 发 tool.result → server.py 收集 hits → final.recommendations
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

TradeEventType = str

# 单订阅者事件队列上限：足够容纳一轮流式 token，同时防止慢消费者无限堆积
_EVENT_QUEUE_MAXSIZE = 512

# 白名单：拼错事件名会立刻 ValueError，避免「事件发了但没人接」这类静默 bug
EVENT_TYPES = (
    "agent.dispatch",
    "tool.invoke",
    "tool.result",
    "token.delta",
    "stream.reset",
    "plan.update",
    "context.compressed",
    "model.fallback",
    "cache.hit",
    "task.queued",
    "task.started",
    "fact_guard.violated",
    "final.result",
    "error",
)


@dataclass(frozen=True)
class TradeEvent:
    """一条事件（不可变，可安全地分发给多个订阅者）。"""
    shopping_session_id: str
    type: TradeEventType
    payload: Any
    occurred_at: str  # UTC ISO 时间，跨进程/跨机器可比较

    def to_dict(self) -> dict:
        """序列化：跨进程背板（Redis）用得到。"""
        return {
            "shopping_session_id": self.shopping_session_id,
            "type": self.type,
            "payload": self.payload,
            "occurred_at": self.occurred_at,
        }

    @staticmethod
    def from_dict(raw: dict) -> "TradeEvent":
        """反序列化：从背板收到远端事件时用。"""
        return TradeEvent(
            shopping_session_id=raw["shopping_session_id"],
            type=raw["type"],
            payload=raw.get("payload"),
            occurred_at=raw.get("occurred_at", ""),
        )


@dataclass
class TradeEventBus:
    """asyncio 版发布订阅：每个订阅者一个独立 Queue，互不阻塞。

    四期加了跨进程背板（backplane）：worker 拆成独立进程后，它产生的
    token.delta / tool.* 事件本来推不到 API 进程的 WS 连接（前端会一片空白）。
    接上背板后：publish 除了派给本进程订阅者，还会广播到 Redis；
    API 进程订阅后转发给本地 WS。

    publish 保持同步签名（十几处调用方不必改），广播用 fire-and-forget 任务发出。
    """

    _subscribers: dict[str, list[asyncio.Queue]] = field(default_factory=dict)
    _backplane: Any = None  # EventBackplane | None，避免 infrastructure 内循环导入
    _pending: set = field(default_factory=set)  # 持有后台任务强引用，防 GC

    def attach_backplane(self, backplane: Any) -> None:
        """容器装配时挂上跨进程背板；None 表示单进程模式。"""
        self._backplane = backplane

    def subscribe(self, shopping_session_id: str) -> asyncio.Queue:
        """订阅某个会话的事件。**每个订阅者拿一个独立队列**，所以互不影响：
        例如 orchestrator 的 trace 队列与 server.py 的 SSE 队列可以同时存在。
        """
        queue: asyncio.Queue = asyncio.Queue(maxsize=_EVENT_QUEUE_MAXSIZE)
        self._subscribers.setdefault(shopping_session_id, []).append(queue)
        return queue

    def unsubscribe(self, shopping_session_id: str, queue: asyncio.Queue) -> None:
        """退订：必须在 finally 里调用，否则队列会一直挂在内存里。"""
        queues = self._subscribers.get(shopping_session_id, [])
        if queue in queues:
            queues.remove(queue)
        if not queues:
            # 该会话已无订阅者，顺手清掉空列表，避免字典无限增长
            self._subscribers.pop(shopping_session_id, None)

    def deliver_local(self, event: TradeEvent) -> None:
        """只投递给本进程订阅者（背板收到远端事件后走这里，避免回环广播）。"""
        for queue in self._subscribers.get(event.shopping_session_id, []):
            # 有界队列背压：消费者卡死时丢最旧事件（通常是过期 token.delta），
            # 保留最新状态/最终结果，避免慢消费者把进程内存吃爆。
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    pass

    def publish(self, shopping_session_id: str, event_type: TradeEventType, payload: Any) -> None:
        """发布事件：先本地投递，再（可选）跨进程广播。

        同步方法 —— 调用方遍布工具/编排层，不想让它们都变成 async。
        """
        if event_type not in EVENT_TYPES:
            raise ValueError(f"未知事件类型：{event_type}")
        event = TradeEvent(
            shopping_session_id=shopping_session_id,
            type=event_type,
            payload=payload,
            occurred_at=datetime.now(timezone.utc).isoformat(),
        )
        self.deliver_local(event)
        self._broadcast(event)

    def _broadcast(self, event: TradeEvent) -> None:
        """fire-and-forget 广播：不 await，失败不影响本地投递。"""
        if self._backplane is None:
            return
        try:
            # 强引用挂在集合里，否则任务可能在完成前被 GC 回收
            task = asyncio.create_task(self._backplane.publish(event))
            self._pending.add(task)
            task.add_done_callback(self._pending.discard)  # 完成后自动移除引用
        except RuntimeError:
            # 没有运行中的事件循环（例如同步测试里直接调 publish）：跳过广播，本地投递已完成
            pass
