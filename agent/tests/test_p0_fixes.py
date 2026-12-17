# -*- coding: utf-8 -*-
"""2026-12-17 P0 修复回归测试：

P0-1 业务工具接入 Harness 护栏
P0-2 同会话锁 / SQL 乐观锁 / 对话批量写入
P0-3 编排失败脱敏与 ok=False 语义
P0-4 recommend_products_tool 商品卡选择契约 + dislike 硬过滤
P0-5 队列 TaskStatus 带 hits（流式/商品卡链路）
P0-6 失败不缓存（sync idem 释放语义）
P0-7 语义缓存带 hits 且随商品目录版本失效
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.application.agents.card_events import choose_card_hits, extract_hits_from_events
from app.application.agents.orchestrator import (
    PUBLIC_ERROR_TEXT,
    MainAgentOrchestrator,
    SubmitIntentInput,
    SubmitIntentOutput,
)
from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.agents.search_agent import SearchAgentFactory
from app.application.agents.session_locks import SessionLockRegistry
from app.application.agents.trade_agent import TradeAgentFactory
from app.application.tools.product_search_tool import build_product_search_tool
from app.application.tools.recommend_products_tool import build_recommend_products_tool
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.buyer.preference import BuyerPreference
from app.domain.queue.ports.task_queue import TaskStatus
from app.domain.session.ports.conversation_store import ConversationTurn
from app.infrastructure.cache.semantic_cache import SemanticCache
from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.persistence.sql.repositories import (
    SqlConversationStore,
    SqlSessionStore,
    bootstrap_schema,
)
from app.infrastructure.queue.redis_stream_queue import RedisStreamTaskQueue
from app.infrastructure.resilience import CircuitBreakerRegistry
from app.infrastructure.settings import Settings
from app.infrastructure.throttle import GatewayThrottle
from tests.catalog_fixtures import demo_products
from tests.test_phase4_cache import InMemoryCache


class _SettingsMixin:
    @staticmethod
    def make_settings(tmp_path) -> Settings:
        return Settings(
            llm_base_url="", llm_api_key="", llm_model="", port=8000, log_level="info",
            embedding_base_url="", embedding_api_key="", embedding_model="", embedding_dim=10,
            qdrant_url="", qdrant_collection="test_products",
            reranker_base_url="", reranker_model="", tavily_api_key="",
            otlp_endpoint="", data_dir=tmp_path,
            category_kb_collection="test_category_kb",
            context_size=128000, tool_result_limit=20000, reply_token_budget=0,
            tool_failure_threshold=3, tool_circuit_reset_seconds=60.0,
            cors_origins=["http://localhost:5173"],
        )


def _middleware_names(tool) -> list[str]:
    return [type(mw).__name__ for mw in getattr(tool, "_middlewares", [])]


class TestP0_1HarnessWiring:
    def test_search_and_trade_business_tools_have_harness_outer(self, tmp_path):
        settings = _SettingsMixin.make_settings(tmp_path)
        repo = InMemoryProductRepository(demo_products())
        bus = TradeEventBus()
        search_factory = SearchAgentFactory(
            settings,
            CatalogSearchUseCase(repo),
            bus,
            knowledge_base=None,
            circuit_registry=CircuitBreakerRegistry(),
            throttle=GatewayThrottle(2, 0.0),
        )
        trade_factory = TradeAgentFactory(
            settings, None, None, None, bus,
            CircuitBreakerRegistry(), GatewayThrottle(2, 0.0),
        )
        tools = [*search_factory.build_tools(), *trade_factory.build_tools()]
        assert tools
        for tool in tools:
            names = _middleware_names(tool)
            assert names, f"{tool.name} 没有任何中间件"
            assert names[0] == "HarnessToolMiddleware", f"{tool.name}: {names}"
            assert "ToolResilienceMiddleware" in names, f"{tool.name}: {names}"


class TestP0_2ConcurrencyAndOptimisticLock:
    async def test_same_session_lock_serializes(self):
        locks = SessionLockRegistry()
        active = 0
        max_active = 0
        order: list[str] = []

        async def worker(tag: str) -> None:
            nonlocal active, max_active
            async with locks.acquire("same-session"):
                active += 1
                max_active = max(max_active, active)
                order.append(f"{tag}-enter")
                await asyncio.sleep(0.02)
                order.append(f"{tag}-leave")
                active -= 1

        await asyncio.gather(worker("a"), worker("b"))
        assert max_active == 1
        assert order[:2] in (["a-enter", "a-leave"], ["b-enter", "b-leave"])
        assert locks.active_count() == 0

    async def test_sql_session_versioned_save(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            await bootstrap_schema(engine)
            store = SqlSessionStore(engine)
            assert await store.save("s1", '{"v":1}', expected_version=0) is True
            raw, version = await store.load_with_version("s1")
            assert raw == '{"v":1}' and version == 1
            # 旧版本号写入必须被拒绝，不能静默覆盖
            assert await store.save("s1", '{"v":"stale"}', expected_version=0) is False
            assert await store.load("s1") == '{"v":1}'
            assert await store.save("s1", '{"v":2}', expected_version=1) is True
            assert await store.load("s1") == '{"v":2}'
        finally:
            await engine.dispose()

    async def test_sql_append_turns_single_transaction(self):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            await bootstrap_schema(engine)
            store = SqlConversationStore(engine)
            await store.touch_session("s1", "b1", "zh-CN", "CNY")
            await store.append_turns(
                [
                    ConversationTurn(session_id="s1", buyer_id="b1", role="buyer", content="问"),
                    ConversationTurn(session_id="s1", buyer_id="b1", role="agent", content="答"),
                ],
            )
            turns = await store.list_turns("s1")
            assert [t.content for t in turns] == ["问", "答"]
        finally:
            await engine.dispose()


class _VersionedStore:
    def __init__(self) -> None:
        from agentscope.state import AgentState

        self.rows = {
            "s1": {"raw": AgentState(summary="v1").model_dump_json(), "version": 1},
        }

    async def load_with_version(self, session_id):
        row = self.rows.get(session_id)
        return (row["raw"], row["version"]) if row else (None, 0)

    async def save(self, session_id, state_json, expected_version=None):
        row = self.rows.get(session_id)
        if row is None:
            self.rows[session_id] = {"raw": state_json, "version": 1}
            return True
        if expected_version is not None and expected_version != row["version"]:
            return False
        row["raw"] = state_json
        row["version"] += 1
        return True


class _FakeFactory:
    def __init__(self) -> None:
        self.built_summaries: list[str] = []

    def build(self, restored_state=None):
        from types import SimpleNamespace
        from agentscope.state import AgentState

        state = restored_state or AgentState(summary="new")
        self.built_summaries.append(state.summary)
        return SimpleNamespace(state=state)


class TestP0_2ConflictReload:
    async def test_persist_conflict_reloads_latest_instead_of_overwriting(self):
        from agentscope.state import AgentState

        from app.application.agents.main_agent import SessionRegistry

        store = _VersionedStore()
        factory = _FakeFactory()
        registry = SessionRegistry(factory, store)
        agent = await registry.get_or_create("s1")
        assert agent.state.summary == "v1"
        assert registry._versions["s1"] == 1

        # 模拟另一个进程先写入 version=2 的新快照
        store.rows["s1"] = {
            "raw": AgentState(summary="v2-remote").model_dump_json(),
            "version": 2,
        }
        await registry.persist("s1")
        assert registry._versions["s1"] == 2
        assert store.rows["s1"]["version"] == 2
        assert "v2-remote" in store.rows["s1"]["raw"]
        # 本地实例已按库里的最新快照重建，后续轮次不会把 v1 上下文再覆盖回去
        assert registry._agents["s1"].state.summary == "v2-remote"


class _FailingSessions:
    async def get_or_create(self, session_id):
        raise RuntimeError("postgresql://user:secret-password@10.0.0.1/leomall timeout")

    async def persist(self, session_id):
        return None


class _EmptyPreferenceStore:
    async def list_by_buyer(self, buyer_id):
        return []


class _PreferenceStore:
    def __init__(self, preferences):
        self._preferences = preferences

    async def list_by_buyer(self, buyer_id):
        return list(self._preferences)


class TestP0_3ErrorSemantics:
    async def test_orchestrator_failure_is_sanitized_and_marked_not_ok(self):
        bus = TradeEventBus()
        queue = bus.subscribe("s-err")
        orch = MainAgentOrchestrator(
            _FailingSessions(),
            bus,
            _EmptyPreferenceStore(),
            conversation_store=None,
            semantic_cache=None,
        )
        result = await orch.handle_intent(
            SubmitIntentInput("s-err", "b1", "zh-CN", "CNY", "你好"),
        )
        assert result.ok is False
        assert result.error_code == "internal_error"
        assert result.final_text == PUBLIC_ERROR_TEXT
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        payloads = [event.payload for event in events]
        assert any(event.type == "error" for event in events)
        assert "secret-password" not in repr(payloads)
        assert "10.0.0.1" not in repr(payloads)
        assert ShoppingContext.current() is None


class TestP0_4CardSelectionAndDislike:
    async def test_recommend_tool_only_accepts_registered_goods(self):
        repo = InMemoryProductRepository(demo_products())
        bus = TradeEventBus()
        registry = RecommendationRegistry()
        search_tool = build_product_search_tool(
            CatalogSearchUseCase(repo), bus, registry=registry,
        )
        recommend_tool = build_recommend_products_tool(registry, bus)
        queue = bus.subscribe("s-card")
        token = ShoppingContext.set(
            ShoppingContextSnapshot("s-card", "b1", "zh-CN", "CNY"),
        )
        try:
            await search_tool(normalized_query="露营灯")
            chunk = await recommend_tool(goods_ids=[1001, 999])
            assert str(chunk.state).lower().endswith("success") or "success" in str(chunk.state).lower()
            events = []
            while not queue.empty():
                events.append(queue.get_nowait())
            selected, raw = extract_hits_from_events(events)
            assert [card["goods_id"] for card in selected] == [1001]
            assert all(card["goods_id"] != 999 for card in selected)
            assert selected[0]["retail_price"] == 199.0
            assert raw and raw[0]["goods_id"] == 1001
            assert choose_card_hits(events) == selected

            bad_chunk = await recommend_tool(goods_ids=[999])
            assert "error" in str(bad_chunk.state).lower()
        finally:
            ShoppingContext.reset(token)
            bus.unsubscribe("s-card", queue)

    async def test_product_search_hard_filters_dislike_preferences(self):
        repo = InMemoryProductRepository(demo_products())
        bus = TradeEventBus()
        registry = RecommendationRegistry()
        prefs = _PreferenceStore(
            [BuyerPreference(buyer_id="b1", kind="dislike", statement="不要纯棉材质")],
        )
        tool = build_product_search_tool(
            CatalogSearchUseCase(repo), bus, preference_store=prefs, registry=registry,
        )
        token = ShoppingContext.set(
            ShoppingContextSnapshot("s-pref", "b1", "zh-CN", "CNY"),
        )
        try:
            chunk = await tool(normalized_query="毛巾")
            text = chunk.content[0].text
            data = json.loads(text)
            assert all(hit["goods_id"] != 1003 for hit in data["hits"])
            rejected = {item["goods_id"]: item for item in data.get("filtered_out", [])}
            assert rejected.get(1003, {}).get("reason") == "preference_dislike"
        finally:
            ShoppingContext.reset(token)

    async def test_collect_hits_prefers_explicit_result_and_preserves_order(self):
        from app.presentation import server as srv

        bus = TradeEventBus()

        async def run():
            bus.publish(
                "s1",
                "tool.result",
                {
                    "tool": "product_search_tool",
                    "hits": [
                        {"goods_id": 1001, "name": "A", "score": 0.9},
                        {"goods_id": 1002, "name": "B", "score": 0.1},
                    ],
                },
            )
            bus.publish(
                "s1",
                "tool.result",
                {
                    "tool": "recommend_products_tool",
                    "selected": [
                        {"goods_id": 1002, "name": "B", "score": 0.1},
                        {"goods_id": 1001, "name": "A", "score": 0.9},
                    ],
                },
            )
            return SubmitIntentOutput(
                "s1",
                "ok",
                hits=(
                    {"goods_id": 1002, "name": "B", "score": 0.1},
                    {"goods_id": 1001, "name": "A", "score": 0.9},
                ),
                explicit_cards=True,
            )

        final_text, hits, ok, error_code, explicit = await srv._collect_hits(
            SimpleNamespace(bus=bus), "s1", run(),
        )
        assert (final_text, ok, error_code, explicit) == ("ok", True, "", True)
        recs = srv._to_recommendations(hits, preserve_order=True)
        assert [rec.goods_id for rec in recs] == [1002, 1001]


class _StatusBackend:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}

    async def set(self, key, value, ex=None, nx=False):
        self.kv[key] = value
        return True

    async def get(self, key):
        return self.kv.get(key)


class TestP0_5QueueStatusHits:
    async def test_status_roundtrip_carries_hits_and_explicit_flag(self):
        queue = RedisStreamTaskQueue(_StatusBackend())
        await queue.set_status(
            TaskStatus(
                task_id="task-1",
                state="done",
                final_text="推荐",
                hits=({"goods_id": 1001, "name": "露营灯"},),
                explicit_cards=True,
            ),
        )
        status = await queue.get_status("task-1")
        assert status is not None
        assert status.hits == ({"goods_id": 1001, "name": "露营灯"},)
        assert status.explicit_cards is True


class TestP0_7SemanticCache:
    async def test_cache_hit_returns_hits_and_invalidates_on_catalog_version(self):
        cache = InMemoryCache()
        embedder = _FixedEmbedder([1.0, 0.0])
        version = {"v": "catalog-v1"}
        sem = SemanticCache(
            cache,
            embedder,
            threshold=0.9,
            enabled=True,
            namespace="test-model:v1",
            catalog_version_provider=lambda: version["v"],
        )
        hits = [{"goods_id": 1001, "name": "露营灯"}]
        await sem.remember("b1", "露营灯推荐", "推荐露营灯", False, hits=hits)
        hit = await sem.lookup("b1", "露营灯推荐", False)
        assert hit is not None
        assert hit.reply == "推荐露营灯"
        assert hit.hits == tuple(hits)

        version["v"] = "catalog-v2"
        assert await sem.lookup("b1", "露营灯推荐", False) is None


class _FixedEmbedder:
    def __init__(self, vector):
        self._vector = vector

    async def embed(self, text: str):
        return list(self._vector)

    async def embed_batch(self, texts):
        return [list(self._vector) for _ in texts]