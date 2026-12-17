# -*- coding: utf-8 -*-
"""worker：意图任务消费进程

用法：
    uv run python -m app.worker

与 API 进程共用同一个装配容器（app/composition.py），差别只在于：
API 进程负责收请求、入队、等结果；worker 进程负责把队列里的意图真正跑完。

削峰的实质是「worker 并发度」限制了同时在跑的 Agent 轮次，
与接口是不是同步无关。

优雅退出：收到 SIGTERM/SIGINT 后停止领新消息，等在途任务跑完再退；
未 ack 的消息由 Redis Stream 的 pending 机制重投，不会丢。
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import uuid

from app.application.agents.orchestrator import SubmitIntentInput
from app.composition import build_container
from app.domain.queue.ports.task_queue import IntentTask, TaskStatus
from app.infrastructure.idempotency import idempotency_key_for_intent

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("app.worker")


async def main() -> None:
    container = await build_container()
    if container.task_queue is None:
        raise RuntimeError("未启用队列（需配置 REDIS_URL 且 QUEUE_ENABLED 不为 0），worker 无事可做")

    consumer_name = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:4]}"
    stopping = asyncio.Event()
    in_flight = 0

    def request_stop(*_args) -> None:
        if not stopping.is_set():
            logger.info("收到退出信号，停止领取新任务（在途 %d 个跑完后退出）", in_flight)
            stopping.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError, ValueError):
            # Windows Proactor 事件循环不支持 add_signal_handler，回退 signal.signal
            # （必须在主线程注册；SIGTERM 在 Windows 上仅支持终止语义）
            signal.signal(sig, lambda _signum, _frame: request_stop())

    async def _release_idempotency(task: IntentTask) -> None:
        """任务失败时释放幂等键，允许用户用同一句话重新提交（原 M4：失败结果锁 10 分钟）。"""
        if not container.cache.enabled:
            return
        try:
            await container.cache.delete(
                idempotency_key_for_intent(task.shopping_session_id, task.raw_query),
            )
        except Exception as err:  # noqa: BLE001 —— 清理失败不能掩盖原始错误
            logger.warning("释放幂等键失败：%s（%s）", task.task_id, err)

    async def handle(task: IntentTask) -> None:
        nonlocal in_flight
        in_flight += 1
        await container.task_queue.set_status(TaskStatus(task_id=task.task_id, state="running"))
        container.bus.publish(task.shopping_session_id, "task.started", {"task_id": task.task_id})
        public_error_code = "internal_error"
        try:
            result = await container.orchestrator.handle_intent(
                SubmitIntentInput(
                    shopping_session_id=task.shopping_session_id,
                    buyer_id=task.buyer_id,
                    locale=task.locale,
                    currency=task.currency,
                    raw_query=task.raw_query,
                ),
            )
            if not result.ok:
                # 编排层显式返回失败：标记 failed、清理幂等键，并抛出交给队列重投/死信
                public_error_code = result.error_code or "internal_error"
                raise RuntimeError(public_error_code)
            await container.task_queue.set_status(
                TaskStatus(
                    task_id=task.task_id,
                    state="done",
                    final_text=result.final_text,
                    hits=tuple(result.hits),
                    explicit_cards=result.explicit_cards,
                    evidence=tuple(result.evidence),
                    stop_reason=result.stop_reason,
                ),
            )
        except Exception:  # noqa: BLE001 —— 标记失败后抛出，交给队列决定重投或死信
            # 异常原文只进日志，任务状态对外只暴露稳定错误码（防 DSN/SQL 泄露）
            logger.exception("意图任务执行失败：task=%s", task.task_id)
            await container.task_queue.set_status(
                TaskStatus(
                    task_id=task.task_id,
                    state="failed",
                    error=public_error_code,
                ),
            )
            await _release_idempotency(task)
            raise
        finally:
            in_flight -= 1

    logger.info(
        "worker 启动：%s（并发度 %d）", consumer_name, container.settings.worker_concurrency,
    )
    await container.startup()
    refresher: asyncio.Task | None = None
    if container.settings.catalog_refresh_seconds > 0:
        async def _refresh_catalog() -> None:
            while True:
                await asyncio.sleep(container.settings.catalog_refresh_seconds)
                try:
                    before = container.product_repo.version
                    count = container.product_repo.reload()
                    if container.product_repo.version != before and container.index_sync is not None:
                        await container.index_sync.sync()
                    logger.info("worker 商品快照热加载完成：%d 件", count)
                except Exception as err:  # noqa: BLE001 —— 热加载失败不退出循环
                    logger.warning("worker 商品快照热加载失败：%s", err)

        refresher = asyncio.create_task(_refresh_catalog())
    try:
        await container.task_queue.consume(
            consumer_name=consumer_name,
            handler=handle,
            should_stop=stopping.is_set,
            concurrency=container.settings.worker_concurrency,
        )
    finally:
        if refresher is not None:
            refresher.cancel()
            try:
                await refresher
            except asyncio.CancelledError:
                pass
        logger.info("worker 退出：%s", consumer_name)
        await container.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
