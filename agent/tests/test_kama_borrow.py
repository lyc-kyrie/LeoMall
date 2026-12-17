# -*- coding: utf-8 -*-
"""2026-12-17 KamaAgenticRAG 借鉴项回归测试：

A 提交前事实核对 FactGuard
B 工具调用预算 + 参数级去重 ToolBudget / ToolBudgetMiddleware
C 知识库版本指纹 + 品类知识证据链
D ShoppingCase 多轮约束状态机 + product_search_tool 约束继承
E product_search_tool 参数封闭取值校验
G stop_reason / evidence 透传
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from types import SimpleNamespace

import pytest
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import FunctionTool, ToolChunk

from app.application.agents.main_agent import MainAgentFactory
from app.application.agents.orchestrator import MainAgentOrchestrator, SubmitIntentInput
from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.agents.search_agent import SearchAgentFactory
from app.application.agents.trade_agent import TradeAgentFactory
from app.application.harness.assertions import SequencingTracker
from app.application.harness.fact_guard import (
    build_seen_facts,
    check_reply,
    strip_unsupported_sentences,
)
from app.application.harness.loop_detector import LoopDetector
from app.application.harness.tool_budget import (
    DUPLICATE_MESSAGE,
    EXHAUSTED_MESSAGE,
    ToolBudgetTracker,
    normalize_call_key,
)
from app.application.memory.constraint_extractor import (
    ConstraintExtractor,
    needs_clarify_hint,
    render_case_briefing,
)
from app.application.tools.product_search_tool import build_product_search_tool
from app.application.tools.recommend_products_tool import build_recommend_products_tool
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.catalog.shopping_case import (
    BudgetRange,
    ExtractedConstraints,
    ShoppingCase,
    ShoppingCaseStore,
)
from app.infrastructure.cache.semantic_cache import SemanticCache
from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.harness_middleware import HarnessToolMiddleware
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.resilience import CircuitBreakerRegistry, ToolResilienceMiddleware
from app.infrastructure.settings import Settings
from app.infrastructure.throttle import GatewayThrottle
from app.infrastructure.tool_budget_middleware import ToolBudgetMiddleware
from tests.catalog_fixtures import demo_products
from tests.test_p0_fixes import _SettingsMixin
from tests.test_phase4_cache import InMemoryCache

SNAPSHOT = ShoppingContextSnapshot(
    shopping_session_id="s1", buyer_id="b1", locale="zh-CN", currency="CNY",
)


def _msg_text(msg) -> str:
    getter = getattr(msg, "get_text_content", None)
    if callable(getter):
        return getter() or ""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    return "".join(str(getattr(item, "text", item)) for item in content)


def _chunk_text(chunk: ToolChunk) -> str:
    parts = []
    for block in chunk.content or []:
        if isinstance(block, dict):
            parts.append(str(block.get("text", "")))
        else:
            parts.append(str(getattr(block, "text", "")))
    return "\n".join(parts)


async def _call_tool(tool, **kwargs) -> ToolChunk:
    result = await tool(**kwargs)
    if hasattr(result, "__aiter__"):
        chunks = [chunk async for chunk in result]
        return chunks[-1]
    return result


class _FixedEmbedder:
    async def embed(self, text):
        return [1.0, 0.0]

    async def embed_batch(self, texts):
        return [[1.0, 0.0] for _ in texts]


class _EmptyPrefs:
    async def list_by_buyer(self, buyer_id):
        return []


# ============================ A. FactGuard ============================
class TestFactGuard:
    def test_matching_price_and_budget_words_pass(self):
        seen = build_seen_facts([demo_products()[0].to_card()])
        ok_text = (
            "推荐便携露营灯，到手价 199 元（原价 239 元）。"
            "如果预算 500 元以内也可以看看其他款。"
        )
        assert check_reply(ok_text, seen).violated is False

    def test_unknown_price_flagged_with_message(self):
        hits = [demo_products()[0].to_card()]
        seen = build_seen_facts(hits)
        result = check_reply("这款便携露营灯只要 399 元。", seen)
        assert result.violated is True
        assert "399" in result.bad_prices
        assert "199" in result.message and "改写" in result.message

    def test_sum_and_yuan_prefix_handling(self):
        seen = build_seen_facts([demo_products()[0].to_card()])
        # 汇总句跳过
        assert check_reply("两件合计 398 元。", seen).violated is False
        # ¥ 前缀金额没有依据 → 命中
        assert check_reply("这款仅需 ¥399。", seen).violated is True

    def test_fake_quoted_name_flagged_and_partial_name_allowed(self):
        seen = build_seen_facts([demo_products()[2].to_card()])  # 纯棉吸水毛巾
        assert check_reply("推荐「纯棉吸水毛巾」。", seen).violated is False
        assert check_reply("推荐「纯棉毛巾」。", seen).violated is False  # 共享二元词，不误杀
        bad = check_reply("推荐「咖啡机」给你。", seen)
        assert bad.violated is True and "咖啡机" in bad.bad_names

    def test_goods_id_and_no_card_skip(self):
        seen = build_seen_facts([demo_products()[0].to_card()])
        assert check_reply("goods_id=1001 这款", seen).violated is False
        bad = check_reply("goods_id=9999 这款", seen)
        assert bad.violated is True and "9999" in bad.bad_ids
        # 没有商品卡（纯品类知识回答）不做价格断言
        empty_seen = build_seen_facts([])
        assert check_reply("一般 100 到 200 元价位比较合理。", empty_seen).violated is False

    def test_strip_unsupported_sentences(self):
        seen = build_seen_facts([demo_products()[0].to_card()])
        text = "推荐便携露营灯，199 元。现在下单只要 399 元。还有别的吗？"
        result = check_reply(text, seen)
        cleaned = strip_unsupported_sentences(text, result)
        assert "399" not in cleaned and "便携露营灯" in cleaned


class TestFactGuardOrchestrator:
    async def test_correction_round_and_degrade(self):
        bus = TradeEventBus()
        orch = MainAgentOrchestrator(SimpleNamespace(), bus, _EmptyPrefs())
        calls: list[list] = []

        async def fake_reply(session_id, agent, inputs):
            calls.append(inputs)
            return "抱歉，具体价格以商品卡为准，这款便携露营灯 199 元。"

        orch._reply_with_retry = fake_reply
        hits = [demo_products()[0].to_card()]
        out = await orch._apply_fact_guard("s-fg", SimpleNamespace(), "这款只要 399 元。", hits)
        assert len(calls) == 1
        assert "199" in out and "399" not in out
        assert "fact_guard" in str(calls[0][0].name)
        assert "399" in _msg_text(calls[0][0])

        # 改写后仍不符 → 确定性删句降级
        calls.clear()

        async def stubborn(session_id, agent, inputs):
            calls.append(inputs)
            return "还是 399 元，绝了。"

        orch._reply_with_retry = stubborn
        out2 = await orch._apply_fact_guard("s-fg", SimpleNamespace(), "原价 399 元。", hits)
        assert "399" not in out2


# ============================ B. ToolBudget ============================
class TestToolBudgetTracker:
    def test_normalize_key_equivalences(self):
        k1 = normalize_call_key("product_search_tool", {"normalized_query": "露营灯", "price_max_major": "300", "top_k": "3", "category": None})
        k2 = normalize_call_key("product_search_tool", {"normalized_query": " 露营灯 ", "price_max_major": 300.0, "top_k": 3, "is_new": False})
        assert k1 == k2
        k3 = normalize_call_key("product_search_tool", {"normalized_query": "露营灯", "price_max_major": 300.0, "top_k": 4})
        assert k1 != k3
        g1 = normalize_call_key("recommend_products_tool", {"goods_ids": [1001, 1002]})
        g2 = normalize_call_key("recommend_products_tool", {"goods_ids": [1002, 1001]})
        assert g1 == g2

    def test_claim_dedup_and_exhaust(self):
        tracker = ToolBudgetTracker(max_calls_per_turn=3)
        tracker.begin_turn("s1")
        args = {"normalized_query": "露营灯"}
        assert tracker.claim("s1", "product_search_tool", args).allowed is True
        dup = tracker.claim("s1", "product_search_tool", args)
        assert dup.allowed is False and dup.reason == "duplicate" and dup.message == DUPLICATE_MESSAGE
        assert tracker.used("s1") == 1, "重复调用不重复扣预算"
        assert tracker.claim("s1", "product_search_tool", {"normalized_query": "毛巾"}).allowed is True
        assert tracker.claim("s1", "product_search_tool", {"normalized_query": "行李箱"}).allowed is True
        exhausted = tracker.claim("s1", "product_search_tool", {"normalized_query": "床品"})
        assert exhausted.allowed is False and exhausted.reason == "exhausted"
        assert exhausted.message == EXHAUSTED_MESSAGE
        # 内置 Task 计划工具不计费
        assert tracker.claim("s1", "TaskCreate", {}).allowed is True
        # begin_turn 清空
        tracker.begin_turn("s1")
        assert tracker.used("s1") == 0
        assert tracker.claim("s1", "product_search_tool", args).allowed is True
        # 会话隔离
        assert tracker.claim("s2", "product_search_tool", args).allowed is True


class TestToolBudgetMiddleware:
    async def test_duplicate_rejected_body_not_executed_and_event_emitted(self):
        bus = TradeEventBus()
        queue = bus.subscribe("s1")
        tracker = ToolBudgetTracker(max_calls_per_turn=2)
        tracker.begin_turn("s1")
        spy = {"calls": 0}

        async def tool_func(normalized_query: str, price_max_major: float | str | None = None) -> ToolChunk:
            """检索工具。"""
            spy["calls"] += 1
            return ToolChunk(content=[TextBlock(type="text", text='{"hits": []}')], state=ToolResultState.SUCCESS)

        tool = FunctionTool(
            tool_func,
            middlewares=[ToolBudgetMiddleware(tracker, bus)],
        )
        token = ShoppingContext.set(SNAPSHOT)
        try:
            first = await _call_tool(tool, normalized_query="露营灯", price_max_major="300")
            assert first.state == ToolResultState.SUCCESS
            second = await _call_tool(tool, normalized_query="露营灯", price_max_major=300.0)
            assert second.state == ToolResultState.ERROR
            assert "已经执行过" in _chunk_text(second)
            assert spy["calls"] == 1, "重复调用不能执行工具本体"
            third = await _call_tool(tool, normalized_query="毛巾")
            assert third.state == ToolResultState.SUCCESS and spy["calls"] == 2
            fourth = await _call_tool(tool, normalized_query="行李箱")
            assert fourth.state == ToolResultState.ERROR
            assert "预算已耗尽" in _chunk_text(fourth)
            assert spy["calls"] == 2
        finally:
            ShoppingContext.reset(token)
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        assert any(e.type == "tool.result" and e.payload.get("harness") == "tool_budget" for e in events)
        bus.unsubscribe("s1", queue)


class TestToolBudgetWiring:
    def _settings(self, tmp_path):
        return _SettingsMixin.make_settings(tmp_path)

    def test_factories_put_budget_middleware_outermost(self, tmp_path):
        settings = self._settings(tmp_path)
        tracker = ToolBudgetTracker(max_calls_per_turn=2)
        bus = TradeEventBus()
        repo = InMemoryProductRepository(demo_products())
        search_factory = SearchAgentFactory(
            settings, CatalogSearchUseCase(repo), bus,
            knowledge_base=None,
            circuit_registry=CircuitBreakerRegistry(),
            throttle=GatewayThrottle(2, 0.0),
            tool_budget=tracker,
            case_store=ShoppingCaseStore(),
        )
        tools = search_factory.build_tools()
        names0 = [type(mw).__name__ for mw in tools[0]._middlewares]
        assert names0[0] == "ToolBudgetMiddleware"
        assert "HarnessToolMiddleware" in names0 and "ToolResilienceMiddleware" in names0

    def test_trade_and_main_factories_chain_order(self, tmp_path):
        settings = self._settings(tmp_path)
        tracker = ToolBudgetTracker(max_calls_per_turn=2)
        bus = TradeEventBus()
        stub = SimpleNamespace()
        trade_factory = TradeAgentFactory(
            settings, stub, stub, stub, bus,
            CircuitBreakerRegistry(), GatewayThrottle(2, 0.0),
            tool_budget=tracker,
        )
        trade_chain = [type(mw).__name__ for mw in trade_factory._resilience()]
        assert trade_chain[:2] == ["ToolBudgetMiddleware", "HarnessToolMiddleware"]
        assert trade_chain[-1] == "ToolResilienceMiddleware"

        main_factory = MainAgentFactory(
            settings, stub, stub, bus, stub,
            CircuitBreakerRegistry(), GatewayThrottle(2, 0.0),
            tool_budget=tracker, case_store=ShoppingCaseStore(),
        )
        assert type(main_factory._resilience()[0]).__name__ == "ToolBudgetMiddleware"
        # 未显式传预算时保持旧行为（链首仍是 HarnessToolMiddleware，兼容 P0-1 断言）
        legacy = MainAgentFactory(
            settings, stub, stub, bus, stub,
            CircuitBreakerRegistry(), GatewayThrottle(2, 0.0),
        )
        assert type(legacy._resilience()[0]).__name__ == "HarnessToolMiddleware"

    def test_loop_detector_parameter_level(self):
        det = LoopDetector(repeat_threshold=3)
        for query in ("露营灯", "毛巾", "行李箱"):
            assert det.check("s1", "product_search_tool", key=f"q:{query}") is None
        # 同一 (工具, 参数) 连续 3 次才提示；空 key 退化为旧行为
        det2 = LoopDetector(repeat_threshold=3)
        assert det2.check("s1", "product_search_tool", key="q:1") is None
        assert det2.check("s1", "product_search_tool", key="q:1") is None
        hint = det2.check("s1", "product_search_tool", key="q:1")
        assert hint is not None and "相同参数" in hint and "连续 3 次" in hint


# ============================ C. Knowledge ============================
class TestKnowledgeVersionAndEvidence:
    def test_fingerprint_changes_with_content(self, tmp_path):
        from app.infrastructure.rag.category_knowledge import knowledge_fingerprint

        docs = tmp_path / "knowledge"
        docs.mkdir()
        (docs / "a.md").write_text("# A\n内容一", encoding="utf-8")
        fp1 = knowledge_fingerprint(docs)
        assert fp1 == knowledge_fingerprint(docs)
        (docs / "a.md").write_text("# A\n内容二", encoding="utf-8")
        fp2 = knowledge_fingerprint(docs)
        assert fp1 != fp2
        (docs / "b.md").write_text("# B\n新增", encoding="utf-8")
        assert knowledge_fingerprint(docs) != fp2

    async def test_insight_tool_publishes_evidence_and_id(self, tmp_path):
        from agentscope.rag import KnowledgeBase, QdrantStore
        from app.application.tools.category_insight_tool import build_category_insight_tool
        from app.infrastructure.rag.category_knowledge import bootstrap_category_knowledge
        from tests.test_phase3 import TermAxisEmbedding

        kb = KnowledgeBase(
            name="evidence_test",
            description="测试",
            embedding_model=TermAxisEmbedding(),
            vector_store=QdrantStore(path=str(tmp_path / "kb")),
            collection="test_kb",
        )
        docs = tmp_path / "knowledge"
        docs.mkdir()
        (docs / "guide.md").write_text("# 户外照明选购\n露营灯看防水等级与续航。", encoding="utf-8")
        assert await bootstrap_category_knowledge(kb, knowledge_dir=docs) == 1

        bus = TradeEventBus()
        queue = bus.subscribe("s-kb")
        tool = build_category_insight_tool(kb, bus)
        token = ShoppingContext.set(
            ShoppingContextSnapshot("s-kb", "b1", "zh-CN", "CNY"),
        )
        try:
            resp = await tool(question="露营灯怎么挑", top_k=1)
        finally:
            ShoppingContext.reset(token)
        payload = json.loads(resp.content[0].text)
        insight = payload["insights"][0]
        assert insight["id"].startswith("doc:guide.md#")
        assert insight["source"] == "guide.md"
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        result_event = [e for e in events if e.type == "tool.result"][-1]
        evidence = result_event.payload["evidence"]
        assert evidence and evidence[0]["id"] == insight["id"]
        assert evidence[0]["source"] == "guide.md"
        assert "户外照明选购" in evidence[0]["title"]
        assert evidence[0]["snippet"]
        bus.unsubscribe("s-kb", queue)

    async def test_semantic_cache_invalidates_on_kb_version(self):
        cache = InMemoryCache()
        version = {"v": "kb-v1"}
        sem = SemanticCache(
            cache, _FixedEmbedder(), threshold=0.9, enabled=True,
            namespace="test-model:v1",
            kb_version_provider=lambda: version["v"],
        )
        await sem.remember("b1", "露营灯怎么挑", "看防水与续航", False,
                           hits=[{"goods_id": 1001, "name": "便携露营灯"}])
        assert await sem.lookup("b1", "露营灯怎么挑", False) is not None
        version["v"] = "kb-v2"
        assert await sem.lookup("b1", "露营灯怎么挑", False) is None


# ============================ D. ShoppingCase ============================
CATEGORIES = {1: "户外照明", 2: "出行装备", 3: "家纺"}


class TestShoppingCaseDomain:
    def test_apply_add_change_reset_drop(self):
        case = ShoppingCase()
        rev = case.apply(ExtractedConstraints(budget=BudgetRange(max=200)))
        assert rev.added == ("预算",) and case.budget == BudgetRange(max=200)

        rev2 = case.apply(ExtractedConstraints(category_name="户外照明", category_id=1))
        assert rev2.added == ("类目",) and case.category_name == "户外照明"

        rev3 = case.apply(ExtractedConstraints(budget=BudgetRange(max=300)))
        assert rev3.changed == ("预算",) and case.budget == BudgetRange(max=300)

        rev4 = case.apply(ExtractedConstraints(attributes=("纯棉", "便携")))
        assert rev4.added == ("属性",) and case.attributes == ("纯棉", "便携")
        rev5 = case.apply(ExtractedConstraints(attributes=("纯棉", "防水")))
        assert rev5.added == ("属性",) and case.attributes == ("纯棉", "便携", "防水")

        rev6 = case.apply(ExtractedConstraints(drop_budget=True))
        assert "预算" in rev6.dropped and case.budget is None

        rev7 = case.apply(ExtractedConstraints(reset=True, budget=BudgetRange(max=500)))
        assert set(rev7.dropped) == {"类目", "属性"} and "新品" not in rev7.dropped
        assert case.budget == BudgetRange(max=500) and case.category_name is None

    def test_extractor_patterns(self):
        ex = ConstraintExtractor(CATEGORIES)
        assert ex.extract("预算300元 的露营灯").budget == BudgetRange(max=300)
        assert ex.extract("200元以内").budget == BudgetRange(max=200)
        assert ex.extract("100到200元的行李箱").budget == BudgetRange(min=100, max=200)
        found = ex.extract("300根 纯棉 200元以内")
        assert found.budget == BudgetRange(max=200)
        assert "纯棉" in found.attributes
        # 多个不同上限：分不清 → 不取值
        assert ex.extract("预算200元，300元以内都行").budget is None
        assert ex.extract("不限预算").drop_budget is True
        assert ex.extract("算了重新来").reset is True
        # 类目最长匹配
        found_cat = ex.extract("看看户外照明里的新品")
        assert found_cat.category_id == 1 and found_cat.category_name == "户外照明"
        assert found_cat.is_new is True
        # "换个" 不是 reset
        assert ex.extract("换个300元以内的").reset is False
        assert ex.extract("换个300元以内的").budget == BudgetRange(max=300)

    def test_briefing_contains_known_and_change_note(self):
        case = ShoppingCase()
        case.apply(ExtractedConstraints(budget=BudgetRange(max=200)))
        rev = case.apply(ExtractedConstraints(budget=BudgetRange(max=300)))
        text = render_case_briefing(case, rev)
        assert "300 元以内" in text and "变更：预算" in text and "不再适用" in text
        assert render_case_briefing(ShoppingCase()) == ""

    def test_clarify_hint_only_once(self):
        case = ShoppingCase()
        assert needs_clarify_hint(case, "推荐点便宜实惠的") is True
        assert needs_clarify_hint(case, "推荐点便宜实惠的") is False
        case2 = ShoppingCase()
        case2.apply(ExtractedConstraints(budget=BudgetRange(max=200)))
        assert needs_clarify_hint(case2, "推荐点便宜实惠的") is False


class TestShoppingCaseInOrchestrator:
    async def test_multi_turn_case_briefing_and_change(self):
        bus = TradeEventBus()
        store = ShoppingCaseStore()
        registry = RecommendationRegistry()
        orch = MainAgentOrchestrator(
            SimpleNamespace(), bus, _EmptyPrefs(),
            recommendation_registry=registry,
            case_store=store,
            constraint_extractor=ConstraintExtractor(CATEGORIES),
        )
        first = await orch._build_inputs(
            SubmitIntentInput("s-case", "b1", "zh-CN", "CNY", "200元以内的户外照明"), "s-case",
        )
        assert len(first) == 2
        hint = _msg_text(first[0])
        assert "200 元以内" in hint and "户外照明" in hint
        assert first[0].name == "shopping_case"

        # 改口：预算 300 → briefing 带变更说明；旧候选登记被清空
        registry.record("s-case", [{"goods_id": 1001, "name": "旧候选", "score": 1.0, "retail_price": 199.0}])
        assert registry.candidate_ids("s-case")
        second = await orch._build_inputs(
            SubmitIntentInput("s-case", "b1", "zh-CN", "CNY", "改成300元以内的"), "s-case",
        )
        hint2 = _msg_text(second[0])
        assert "300 元以内" in hint2 and "变更：预算" in hint2 and "不再适用" in hint2
        assert not registry.candidate_ids("s-case"), "改口后旧候选必须清空"

        # 换话题 reset
        third = await orch._build_inputs(
            SubmitIntentInput("s-case", "b1", "zh-CN", "CNY", "算了，重新来"), "s-case",
        )
        hint3 = _msg_text(third[0])
        assert "取消：" in hint3 and "预算" in hint3

    async def test_product_search_inherits_case_and_explicit_overrides(self):
        bus = TradeEventBus()
        store = ShoppingCaseStore()
        case = ShoppingCase()
        case.apply(ExtractedConstraints(budget=BudgetRange(max=300), category_name="户外照明", category_id=1))
        store.set("s-inh", case)
        tool = build_product_search_tool(
            CatalogSearchUseCase(InMemoryProductRepository(demo_products())),
            bus,
            case_store=store,
        )
        queue = bus.subscribe("s-inh")
        token = ShoppingContext.set(
            ShoppingContextSnapshot("s-inh", "b1", "zh-CN", "CNY"),
        )
        try:
            resp = await tool(normalized_query="露营灯 行李箱 毛巾")
            assert resp.state == ToolResultState.SUCCESS
            payload = json.loads(resp.content[0].text)
            # 继承类目+预算：只剩户外照明的 199 元露营灯
            assert [h["goods_id"] for h in payload["hits"]] == [1001]
            invoke_events = []
            while not queue.empty():
                invoke_events.append(queue.get_nowait())
            invoke = [e for e in invoke_events if e.type == "tool.invoke"][-1]
            assert invoke.payload["args"]["price_max_major"] == 300
            assert invoke.payload["args"]["category_id"] == 1
            assert "price_max_major" in invoke.payload.get("inherited_from_case", [])

            # 模型显式传参优先于 case（类目与预算都被显式值覆盖）
            resp2 = await tool(normalized_query="露营灯 行李箱 毛巾", price_max_major=1000, category_id=2)
            payload2 = json.loads(resp2.content[0].text)
            assert 1002 in [h["goods_id"] for h in payload2["hits"]], "显式预算/类目应覆盖 case"
        finally:
            ShoppingContext.reset(token)
            bus.unsubscribe("s-inh", queue)


# ============================ E. Arg validation ============================
class TestProductSearchArgValidation:
    async def _make(self, session="s-val"):
        bus = TradeEventBus()
        queue = bus.subscribe(session)
        tool = build_product_search_tool(
            CatalogSearchUseCase(InMemoryProductRepository(demo_products())), bus,
        )
        return tool, bus, queue

    async def test_bad_category_and_price_guards(self):
        tool, bus, queue = await self._make()
        token = ShoppingContext.set(
            ShoppingContextSnapshot("s-val", "b1", "zh-CN", "CNY"),
        )
        try:
            bad_id = await tool(normalized_query="露营灯", category_id=999)
            text = _chunk_text(bad_id)
            assert bad_id.state == ToolResultState.ERROR
            assert "category_id=999" in text and "1=户外照明" in text

            bad_name = await tool(normalized_query="露营灯", category="不存在类目")
            assert bad_name.state == ToolResultState.ERROR
            assert "可选类目" in _chunk_text(bad_name)

            # 唯一子串匹配 → 规范化放行
            fuzzy = await tool(normalized_query="露营灯", category="户外")
            assert fuzzy.state == ToolResultState.SUCCESS
            payload = json.loads(_chunk_text(fuzzy))
            assert payload["hits"] and payload["hits"][0]["category_name"] == "户外照明"

            too_big = await tool(normalized_query="露营灯", price_max_major=2_000_000)
            assert too_big.state == ToolResultState.ERROR
            assert "超出合理范围" in _chunk_text(too_big)

            inverted = await tool(normalized_query="露营灯", price_min_major=500, price_max_major=100)
            assert inverted.state == ToolResultState.ERROR
            assert "不能大于" in _chunk_text(inverted)

            bad_cid_str = await tool(normalized_query="露营灯", category_id="abc")
            assert bad_cid_str.state == ToolResultState.ERROR
            assert "category_id 非法" in _chunk_text(bad_cid_str)
        finally:
            ShoppingContext.reset(token)
            bus.unsubscribe("s-val", queue)


# ============================ G. stop_reason / evidence ============================
class TestStopReasonAndEvidence:
    async def test_orchestrator_returns_evidence_and_stop_reason(self):
        bus = TradeEventBus()
        queue = bus.subscribe("s-g")
        agent = SimpleNamespace(state=SimpleNamespace(context=[], summary=""))

        class _Sessions:
            async def get_or_create(self, sid):
                return agent

            async def persist(self, sid):
                return None

        orch = MainAgentOrchestrator(_Sessions(), bus, _EmptyPrefs())

        evidence_item = {
            "id": "doc:guide.md#abcd1234", "source": "guide.md",
            "title": "户外照明选购", "snippet": "露营灯看防水与续航", "score": 0.91,
        }

        async def fake_reply(session_id, ag, inputs):
            bus.publish(session_id, "tool.result", {"tool": "product_search_tool", "hits": [demo_products()[0].to_card()]})
            bus.publish(session_id, "tool.result", {
                "tool": "recommend_products_tool", "selected": [demo_products()[0].to_card()],
            })
            bus.publish(session_id, "tool.result", {
                "tool": "category_insight_tool", "hit_count": 1, "evidence": [evidence_item],
            })
            return "推荐便携露营灯，199 元。"

        orch._reply_with_retry = fake_reply
        result = await orch.handle_intent(
            SubmitIntentInput("s-g", "b1", "zh-CN", "CNY", "露营灯"),
        )
        assert result.ok is True and result.stop_reason == "answered"
        assert [h["goods_id"] for h in result.hits] == [1001]
        assert result.evidence == (evidence_item,)
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        final = [e for e in events if e.type == "final.result"][-1]
        assert final.payload["stop_reason"] == "answered"
        assert final.payload["evidence"] == [evidence_item]
        bus.unsubscribe("s-g", queue)

    async def test_budget_fallback_sets_stop_reason(self, monkeypatch):
        from app.infrastructure.budget import BudgetExhausted

        bus = TradeEventBus()
        orch = MainAgentOrchestrator(
            SimpleNamespace(state=SimpleNamespace(context=[], summary="")),
            bus, _EmptyPrefs(),
        )

        class _Sessions:
            async def get_or_create(self, sid):
                return SimpleNamespace(state=SimpleNamespace(context=[], summary=""))

            async def persist(self, sid):
                return None

        orch._sessions = _Sessions()

        async def exhausted(*args, **kwargs):
            raise BudgetExhausted("exhausted")

        monkeypatch.setattr(orch, "_reply_with_retry", exhausted)
        result = await orch.handle_intent(
            SubmitIntentInput("s-b", "b1", "zh-CN", "CNY", "200元内的露营灯"),
        )
        assert result.degraded is True and result.stop_reason == "budget_exhausted"

    async def test_collect_hits_carries_evidence_and_unpacks_old_tuple(self):
        from app.presentation import server as srv

        bus = TradeEventBus()
        evidence_item = {"id": "doc:guide.md#abcd1234", "source": "guide.md", "title": "t", "snippet": "s"}

        async def run():
            bus.publish("s-c", "tool.result", {"tool": "product_search_tool", "hits": [{"goods_id": 1001, "name": "A"}]})
            bus.publish("s-c", "tool.result", {"tool": "category_insight_tool", "evidence": [evidence_item]})
            return SimpleNamespace(
                final_text="ok", ok=True, error_code="", hits=(), explicit_cards=False,
                evidence=(evidence_item,), stop_reason="answered",
            )

        collected = await srv._collect_hits(SimpleNamespace(bus=bus), "s-c", run())
        final_text, hits, ok, error_code, explicit = collected
        assert (final_text, ok, error_code, explicit) == ("ok", True, "", False)
        assert hits and hits[0]["goods_id"] == 1001
        assert collected.evidence == [evidence_item]
        assert collected.stop_reason == "answered"

        # 事件里也有 evidence 但 result 没有时兜底从事件提取
        async def run2():
            bus.publish("s-c2", "tool.result", {"tool": "category_insight_tool", "evidence": [evidence_item]})
            return SimpleNamespace(final_text="ok", ok=True, error_code="", hits=(), explicit_cards=False)

        collected2 = await srv._collect_hits(SimpleNamespace(bus=bus), "s-c2", run2())
        assert collected2.evidence == [evidence_item]
        assert collected2.stop_reason == "answered"