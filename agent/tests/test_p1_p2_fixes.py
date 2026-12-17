# -*- coding: utf-8 -*-
"""2026-12-17 P1/P2 修复回归测试。"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from types import SimpleNamespace
from typing import get_args

import pytest
from agentscope.credential import OpenAICredential
from agentscope.state import AgentState
from pydantic import ValidationError

from app.application.agents.main_agent import SessionRegistry
from app.application.agents.orchestrator import (
    MainAgentOrchestrator,
    SubmitIntentInput,
)
from app.application.harness.drift_detector import DriftDetector
from app.application.tools.task_dispatch_tool import build_task_dispatch_tool
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.buyer.preference import BuyerPreference
from app.domain.catalog.money import Money
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.domain.catalog.ports.retrieval_ports import VectorHit
from app.domain.queue.ports.task_queue import IntentTask
from app.infrastructure.budget import BudgetExhausted, init_budget
from app.infrastructure.cache.semantic_cache import SemanticCache
from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.llm import ThrottledChatModel
from app.infrastructure.metrics import Metrics
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.queue.redis_stream_queue import RedisStreamTaskQueue
from app.infrastructure.rerank.http_reranker import HttpReranker
from app.infrastructure.settings import Settings
from app.infrastructure.throttle import GatewayThrottle, RedisGatewayThrottle
from app.infrastructure.transient import is_transient_error
from app.infrastructure.vector.index_bootstrap import ProductIndexSynchronizer
from app.presentation.connection import ConnectionManager
from app.presentation.dto import SubmitIntentRequest
from tests.catalog_fixtures import demo_products

def _msg_text(msg) -> str:
    getter = getattr(msg, "get_text_content", None)
    if callable(getter):
        return getter() or ""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    return "".join(str(getattr(item, "text", item)) for item in content)


_CREDENTIAL = OpenAICredential(api_key="test-key", base_url="http://127.0.0.1:9/v1")


# ---------------- P1-1 Token budget fallback ----------------
class _LiteModel:
    def __init__(self, model: str = "lite-model") -> None:
        self.model = model
        self.calls = 0
        self.messages = None

    async def __call__(self, messages, tools=None, tool_choice=None, **kwargs):
        self.calls += 1
        self.messages = messages
        return "lite-reply"


class TestP1_1BudgetFallback:
    async def test_lite_tier_routes_to_lite_model_and_fallback_tier_raises(self):
        lite = _LiteModel()
        model = ThrottledChatModel(
            credential=_CREDENTIAL,
            model="main-model",
            throttle=GatewayThrottle(1, 0.0),
            lite=lite,
            max_transient_retries=0,
            retry_base_seconds=0.0,
        )
        init_budget(1000)
        try:
            from app.infrastructure.budget import get_budget

            get_budget().charge("think", 600)  # 剩余 40% → lite 档
            assert await model([]) == "lite-reply"
            assert lite.calls == 1

            get_budget().charge("think", 380)  # 剩余 2% → fallback 档
            with pytest.raises(BudgetExhausted):
                await model([])
        finally:
            init_budget(0)

    async def test_orchestrator_returns_deterministic_reply_when_budget_exhausted(self, monkeypatch):
        bus = TradeEventBus()
        queue = bus.subscribe("s-budget")
        agent = SimpleNamespace(state=SimpleNamespace(context=[], summary=""))

        class _Sessions:
            async def get_or_create(self, sid):
                return agent

            async def persist(self, sid):
                return None

        class _Prefs:
            async def list_by_buyer(self, buyer_id):
                return []

        orch = MainAgentOrchestrator(
            _Sessions(), bus, _Prefs(), conversation_store=None, semantic_cache=None,
        )

        async def _exhausted(*args, **kwargs):
            raise BudgetExhausted("budget exhausted")

        monkeypatch.setattr(orch, "_reply_with_retry", _exhausted)
        result = await orch.handle_intent(
            SubmitIntentInput("s-budget", "b1", "zh-CN", "CNY", "200元内的露营灯"),
        )
        assert result.ok is True and result.degraded is True
        assert "预算" in result.final_text
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        final = [e for e in events if e.type == "final.result"][-1]
        assert final.payload["degraded"] is True
        bus.unsubscribe("s-budget", queue)


# ---------------- P1-2 preference retraction / compression ----------------
class _DynamicPrefs:
    def __init__(self, preferences):
        self.preferences = list(preferences)

    async def list_by_buyer(self, buyer_id):
        return list(self.preferences)


class TestP1_2PreferenceUpdate:
    async def test_retraction_and_update_are_injected_and_compression_clears_cache(self):
        prefs = _DynamicPrefs([
            BuyerPreference(buyer_id="b1", kind="like", statement="喜欢纯棉"),
        ])
        agent = SimpleNamespace(state=SimpleNamespace(context=[], summary=""))
        bus = TradeEventBus()

        class _Sessions:
            async def get_or_create(self, sid):
                return agent

            async def persist(self, sid):
                return None

        orch = MainAgentOrchestrator(_Sessions(), bus, prefs, conversation_store=None)
        intent = SubmitIntentInput("s1", "b1", "zh-CN", "CNY", "推荐床品")

        first = await orch._build_inputs(intent, "s1")
        assert len(first) == 2 and "喜欢纯棉" in _msg_text(first[0])

        prefs.preferences = []
        second = await orch._build_inputs(intent, "s1")
        assert len(second) == 2
        assert "已全部撤回" in _msg_text(second[0]) or "不再作为约束" in _msg_text(second[0])

        prefs.preferences = [
            BuyerPreference(buyer_id="b1", kind="dislike", statement="不要塑料"),
        ]
        third = await orch._build_inputs(intent, "s1")
        assert len(third) == 2 and "不要塑料" in _msg_text(third[0])

        # 模拟上下文压缩：清空已注入偏好快照，下一轮必须重注入
        orch._injected_preferences["s1"] = "stale"
        agent.state.summary = "压缩后的摘要"
        orch._publish_compression("s1", agent, "旧摘要")
        assert "s1" not in orch._injected_preferences
        fourth = await orch._build_inputs(intent, "s1")
        assert len(fourth) == 2 and "不要塑料" in _msg_text(fourth[0])


# ---------------- P1-3 pending reclaim / backpressure / reset retry ----------------
class _LoggingQueueBackend:
    def __init__(self) -> None:
        self.entries = {
            "leomall:intents": {"1-0": {"payload": json.dumps(IntentTask(task_id="t1", shopping_session_id="s1", buyer_id="b1", locale="zh-CN", currency="CNY", raw_query="a").to_dict(), ensure_ascii=False)}},
            "leomall:intents:large": {"2-0": {"payload": json.dumps(IntentTask(task_id="t2", shopping_session_id="s2", buyer_id="b2", locale="zh-CN", currency="CNY", raw_query="b", priority=1).to_dict(), ensure_ascii=False)}},
        }

    async def xautoclaim(self, stream, group, consumer, min_idle_time=0, count=10):
        entries = [(mid.encode(), fields) for mid, fields in self.entries[stream].items()]
        return ["0-0", entries, []]


class TestP1_3QueueAndEvents:
    async def test_claim_pending_scans_both_streams(self):
        q = RedisStreamTaskQueue(_LoggingQueueBackend())
        tasks = await q.claim_stale("worker-1")
        assert {task.task_id for task in tasks} == {"t1", "t2"}

    def test_event_queue_bounded_drops_oldest(self):
        bus = TradeEventBus()
        q = bus.subscribe("s1")
        for i in range(520):
            bus.publish("s1", "token.delta", {"token": str(i)})
        assert q.qsize() == 512
        first = q.get_nowait()
        assert first.payload["token"] == "8"
        # 新事件类型白名单包含 stream.reset
        bus.publish("s1", "stream.reset", {"attempt": 1})

    async def test_retry_publishes_stream_reset_and_blocks_retry_after_mutation(self, monkeypatch):
        import app.application.agents.orchestrator as orch_mod

        monkeypatch.setattr(orch_mod, "_RETRY_BASE_SECONDS", 0.0)
        bus = TradeEventBus()
        queue = bus.subscribe("s-retry")
        orch = MainAgentOrchestrator(
            SimpleNamespace(), bus, _DynamicPrefs([]), conversation_store=None,
        )
        attempts = {"n": 0}

        async def _flaky(session_id, agent, inputs):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("429 rate limit")
            return "ok"

        monkeypatch.setattr(orch, "_consume_reply", _flaky)
        text = await orch._reply_with_retry("s-retry", SimpleNamespace(), [])
        assert text == "ok"
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        assert any(e.type == "stream.reset" for e in events)

        orch._mutating_tool_seen = True
        attempts["n"] = 0
        with pytest.raises(RuntimeError):
            await orch._reply_with_retry("s-retry", SimpleNamespace(), [])
        assert attempts["n"] == 1, "写工具执行后不允许整轮重试"
        bus.unsubscribe("s-retry", queue)


# ---------------- P1-4 retrieval fallback / dynamic recall ----------------
class _FixedEmbedder:
    async def embed(self, text):
        return [1.0, 0.0]

    async def embed_batch(self, texts):
        return [[1.0, 0.0] for _ in texts]


class _RecordingVectorIndex:
    def __init__(self, hits):
        self.hits = hits
        self.top_n = []

    async def ensure_ready(self, vector_dim):
        return None

    async def upsert_products(self, products, embeddings):
        return None

    async def search(self, embedding, top_n):
        self.top_n.append(top_n)
        return list(self.hits)


class TestP1_4Retrieval:
    async def test_keyword_fallback_fills_when_vector_candidates_filtered_out(self):
        repo = InMemoryProductRepository(demo_products())
        index = _RecordingVectorIndex([VectorHit("1002", 0.9)])
        usecase = CatalogSearchUseCase(repo, _FixedEmbedder(), index)
        result = await usecase.execute(
            ProductSearchSpec(
                normalized_query="露营灯", top_k=2, price_max_major=500.0,
            ),
        )
        assert [hit["goods_id"] for hit in result["hits"]] == [1001]
        assert any(item["goods_id"] == 1002 and item["reason"] == "over_price_cap"
                   for item in result["filtered_out"])

        await usecase.execute(ProductSearchSpec(normalized_query="露营灯", top_k=10))
        assert index.top_n[-1] == 50

    def test_expand_query_keeps_spec_numbers(self):
        from app.presentation.server import _expand_query

        expanded = _expand_query("5件套 预算300元")
        assert "5件套" in expanded and "预算300" not in expanded
        expanded2 = _expand_query("300根 纯棉 200元以内")
        assert "300根" in expanded2 and "200元" not in expanded2


# ---------------- P1-5 catalog index synchronizer ----------------
class _MutableRepo:
    def __init__(self, products):
        self.products = list(products)

    async def list_all(self):
        return list(self.products)


class _CountingEmbedder:
    def __init__(self):
        self.batch_sizes = []

    async def embed(self, text):
        return [0.1]

    async def embed_batch(self, texts):
        self.batch_sizes.append(len(texts))
        return [[0.1] for _ in texts]


class _SyncVectorIndex:
    def __init__(self):
        self.ids = set()
        self.deleted = []

    async def ensure_ready(self, vector_dim):
        return None

    async def upsert_products(self, products, embeddings):
        self.ids = {p.product_id for p in products}

    async def search(self, embedding, top_n):
        return []

    async def delete_products(self, product_ids):
        self.deleted.extend(product_ids)
        self.ids.difference_update(product_ids)


class TestP1_5IndexSync:
    async def test_incremental_sync_only_embeds_changed_and_deletes_stale(self):
        products = demo_products()
        repo = _MutableRepo(products)
        embedder = _CountingEmbedder()
        index = _SyncVectorIndex()
        sync = ProductIndexSynchronizer(repo, embedder, index)
        assert await sync.sync() is True
        assert embedder.batch_sizes == [3]
        assert index.ids == {"1001", "1002", "1003"}

        changed = dataclasses.replace(products[0], name="便携露营灯 升级版")
        new_product = dataclasses.replace(products[0], product_id="1004", name="户外折叠椅")
        repo.products = [changed, products[2], new_product]
        assert await sync.sync() is True
        # 仅变化商品(1001)与新增商品(1004)重新 embed；未变化的 1003 复用缓存向量
        assert embedder.batch_sizes == [3, 2]
        assert index.deleted == ["1002"]
        assert index.ids == {"1001", "1003", "1004"}


# ---------------- P1-7 drift detector blacklist ----------------
class TestP1_7Drift:
    def test_blacklist_hits_scans_recent_actions(self):
        detector = DriftDetector()
        detector.start_turn("s1", "买露营灯")
        detector.observe_action("s1", "product_search_tool 便携露营灯 塑料外壳")
        assert detector.find_blacklist_hits("s1", ["塑料", "金属"]) == ["塑料"]


# ---------------- P1-8 session eviction ----------------
class TestP1_8SessionEviction:
    async def test_lru_eviction_persists_and_runs_hooks(self):
        from types import SimpleNamespace as NS

        class _Store:
            async def load_with_version(self, sid):
                return None, 0

            async def save(self, sid, raw, expected_version=None):
                return True

        class _Factory:
            def build(self, restored_state=None):
                return NS(state=AgentState())

        registry = SessionRegistry(_Factory(), _Store(), max_sessions=2, idle_ttl_seconds=0)
        evicted = []
        registry.add_evict_hook(evicted.append)
        await registry.get_or_create("s1")
        await registry.get_or_create("s2")
        await registry.get_or_create("s3")
        assert set(registry._agents) == {"s2", "s3"}
        assert evicted == ["s1"]


# ---------------- P1-9 Redis distributed throttle ----------------
class _ZSetCache:
    def __init__(self):
        self.sets = {}

    async def zadd_and_count(self, key, member, now, window_seconds):
        bucket = self.sets.setdefault(key, {})
        for old in [m for m, ts in bucket.items() if ts <= now - window_seconds]:
            bucket.pop(old, None)
        bucket[member] = now
        return len(bucket)

    async def zrem(self, key, member):
        self.sets.get(key, {}).pop(member, None)


class TestP1_9RedisThrottle:
    async def test_distributed_throttle_limits_concurrency_across_tasks(self):
        cache = _ZSetCache()
        throttle = RedisGatewayThrottle(
            cache, max_concurrency=1, min_interval_seconds=0, poll_seconds=0.01,
        )
        active = 0
        peak = 0

        async def worker():
            nonlocal active, peak
            async with throttle.slot():
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.03)
                active -= 1

        await asyncio.gather(worker(), worker())
        assert peak == 1
        assert not cache.sets.get(throttle._lease_key)


# ---------------- P2 tests ----------------
class TestP2Fixes:
    def test_task_dispatch_hides_trade_agent_when_disabled(self):
        bus = TradeEventBus()
        tool_fn = build_task_dispatch_tool(
            SimpleNamespace(), SimpleNamespace(), bus, allow_trade=False,
        )
        assert get_args(tool_fn.__annotations__["subagent_type"]) == ("search_agent",)
        tool_fn2 = build_task_dispatch_tool(
            SimpleNamespace(), SimpleNamespace(), bus, allow_trade=True,
        )
        assert set(get_args(tool_fn2.__annotations__["subagent_type"])) == {
            "search_agent", "trade_agent",
        }

    def test_transient_error_respects_status_code(self):
        class StatusErr(Exception):
            def __init__(self, status_code, message="timeout 429 rate limit"):
                super().__init__(message)
                self.status_code = status_code

        assert is_transient_error(StatusErr(429)) is True
        assert is_transient_error(StatusErr(503)) is True
        assert is_transient_error(StatusErr(400)) is False
        assert is_transient_error(RuntimeError("429 Too Many Requests")) is True
        assert is_transient_error(RuntimeError("order id 1429 timeout words")) is False

    def test_dto_rejects_oversized_input(self):
        with pytest.raises(ValidationError):
            SubmitIntentRequest(buyer_id="b1", raw_query="x" * 2001)
        with pytest.raises(ValidationError):
            SubmitIntentRequest(buyer_id="", raw_query="hi")

    async def test_ws_first_packet_timeout_closes(self):
        class _WS:
            def __init__(self):
                self.closed = []

            async def accept(self):
                return None

            async def receive_json(self):
                raise asyncio.TimeoutError()

            async def close(self, code, reason=""):
                self.closed.append((code, reason))

        ws = _WS()
        manager = ConnectionManager(TradeEventBus())
        await manager.serve(ws)
        assert ws.closed and ws.closed[0][0] == 4008

    async def test_local_recommend_applies_dislike_preferences(self):
        from app.presentation.server import _local_recommend

        repo = InMemoryProductRepository(demo_products())
        prefs = _DynamicPrefs([
            BuyerPreference(buyer_id="b1", kind="dislike", statement="不要纯棉"),
        ])
        container = SimpleNamespace(
            catalog_search=CatalogSearchUseCase(repo),
            product_repo=repo,
            preference_store=prefs,
        )
        text, hits, _ = await _local_recommend(container, "毛巾", buyer_id="b1")
        assert all(hit["goods_id"] != 1003 for hit in hits)

    def test_metrics_render_counter_and_gauge(self):
        m = Metrics()
        m.inc("leomall_agent_test_total", 2, tool="product_search_tool")
        m.set_gauge("leomall_agent_test_gauge", 3)
        text = "\n".join(m.render())
        assert 'leomall_agent_test_total{tool="product_search_tool"} 2' in text
        assert "leomall_agent_test_gauge 3" in text