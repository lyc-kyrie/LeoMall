# -*- coding: utf-8 -*-
"""二期检索链路单测（leomall 语义）：二阶段召回 / 降级链 / 价格与类目硬约束。

embedding 用确定性桩实现（关键词特征轴 + 余弦），向量索引用 Qdrant 本地嵌入模式，
商品目录用 tests/catalog_fixtures.py 的 3 条稳定商品（ID 1001~1003）。
旧跨境概念（ship_to / 关税 / landed_price）已随商品改造移除，不在本文件断言。
"""
import pytest

from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.catalog.ports.retrieval_ports import EmbeddingClient, Reranker
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.infrastructure.persistence.in_memory_repositories import InMemoryProductRepository
from app.infrastructure.settings import Settings
from app.infrastructure.vector.index_bootstrap import bootstrap_product_index
from app.infrastructure.vector.qdrant_product_index import QdrantProductIndex

from tests.catalog_fixtures import demo_products

# 特征轴词表：文本命中即该维置 1，余弦相似度即可反映关键词重合度
_FEATURE_TERMS = ("露营灯", "行李箱", "毛巾", "睡袋", "背包", "茶具", "四件套", "耳机", "充电器", "登山杖")


class AxisEmbeddingClient(EmbeddingClient):
    """确定性桩：按特征词命中构造向量。"""

    async def embed(self, text: str) -> list[float]:
        return [1.0 if term in text else 0.0 for term in _FEATURE_TERMS]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed(t) for t in texts]


class BrokenEmbeddingClient(EmbeddingClient):
    async def embed(self, text: str) -> list[float]:
        raise RuntimeError("embedding 服务不可用")

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("embedding 服务不可用")


class ReverseReranker(Reranker):
    """确定性桩：把候选顺序整体反转（分数与原顺序相反）。"""

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        return [float(i) for i in range(len(documents))]


def _settings(tmp_path) -> Settings:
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


@pytest.fixture()
async def indexed(tmp_path):
    """已建库的（repo, embedder, index）三元组。"""
    repo = InMemoryProductRepository(demo_products())
    embedder = AxisEmbeddingClient()
    index = QdrantProductIndex(_settings(tmp_path))
    ok = await bootstrap_product_index(repo, embedder, index)
    assert ok, "本地嵌入模式建库应成功"
    yield repo, embedder, index
    await index.close()


class TestTwoStageRecall:
    async def test_embedding_recall_ranks_camping_light_first(self, indexed):
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(ProductSearchSpec(normalized_query="露营灯 抗造"))
        assert result["recall_strategy"] == "embedding_only"
        assert result["rerank_applied"] is False
        assert result["hits"][0]["goods_id"] == 1001, "露营灯应排第一"

    async def test_rerank_applied_changes_order(self, indexed):
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(
            repo, embedder=embedder, vector_index=index, reranker=ReverseReranker(),
        )
        result = await usecase.execute(ProductSearchSpec(normalized_query="露营灯"))
        assert result["recall_strategy"] == "embedding_rerank"
        assert result["rerank_applied"] is True
        # 反转桩生效：露营灯不再是第一位
        assert result["hits"][0]["goods_id"] != 1001

    async def test_degrade_to_keyword_when_embedding_broken(self, indexed):
        repo, _, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=BrokenEmbeddingClient(), vector_index=index)
        result = await usecase.execute(ProductSearchSpec(normalized_query="露营灯 抗造"))
        assert result["recall_strategy"] == "keyword_2gram"
        assert result["hits"], "关键词降级仍应有召回"
        assert result["hits"][0]["goods_id"] == 1001

    async def test_price_cap_hard_filter(self, indexed):
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(
            ProductSearchSpec(normalized_query="行李箱", price_max_major=500.0),
        )
        # 1002 行李箱 899 CNY 超预算，必须被结构化过滤
        assert all(hit["goods_id"] != 1002 for hit in result["hits"])

    async def test_over_price_cap_candidate_reported_in_filtered_out(self, indexed):
        """超预算候选必须如实回传，否则模型会把"有但超预算"答成"没有这个商品"。"""
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(
            ProductSearchSpec(normalized_query="行李箱", price_max_major=500.0),
        )
        rejected = {item["goods_id"]: item for item in result["filtered_out"]}
        assert 1002 in rejected, "被价格上限挡掉的候选必须在 filtered_out 里可见"
        assert rejected[1002]["reason"] == "over_price_cap"
        assert rejected[1002]["currency"] == "CNY"
        assert rejected[1002]["retail_price"] > 500.0

    async def test_category_mismatch_reported_in_filtered_out(self, indexed):
        """类目硬约束：要求户外照明时，出行装备必须被挡并标注 category_mismatch。"""
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(
            ProductSearchSpec(normalized_query="行李箱", category_id=1),
        )
        reasons = {item["reason"] for item in result["filtered_out"]}
        assert reasons == {"category_mismatch"}

    async def test_not_new_candidate_reported_in_filtered_out(self, indexed):
        """新品硬约束：要求 is_new 时，非新品候选必须被挡并标注 not_new。"""
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(
            ProductSearchSpec(normalized_query="行李箱", is_new=True),
        )
        rejected = {item["goods_id"]: item["reason"] for item in result["filtered_out"]}
        assert rejected.get(1002) == "not_new"

    async def test_no_filtered_out_key_without_hard_constraints(self, indexed):
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(ProductSearchSpec(normalized_query="露营灯"))
        assert "filtered_out" not in result, "无硬约束时不应污染工具返回"

    async def test_card_is_leomall_semantic(self, indexed):
        """商品卡必须是 leomall 字段：整数 goods_id、retail_price、CNY，
        不再有跨境 ship_to / landed_price。"""
        repo, embedder, index = indexed
        usecase = CatalogSearchUseCase(repo, embedder=embedder, vector_index=index)
        result = await usecase.execute(ProductSearchSpec(normalized_query="露营灯"))
        top = result["hits"][0]
        assert top["goods_id"] == 1001
        assert top["retail_price"] == 199.0
        assert top["currency"] == "CNY"
        assert "landed_price" not in top

    async def test_tool_event_carries_hits_for_frontend(self, indexed):
        """tool.result 事件必须带 hits，否则前端商品卡渲染不出来。"""
        from app.application.tools.product_search_tool import build_product_search_tool
        from app.infrastructure.context import ShoppingContext, ShoppingContextSnapshot
        from app.infrastructure.eventbus import TradeEventBus

        repo, embedder, index = indexed
        bus = TradeEventBus()
        queue = bus.subscribe("s-cards")
        tool = build_product_search_tool(
            CatalogSearchUseCase(repo, embedder=embedder, vector_index=index),
            bus,
        )
        token = ShoppingContext.set(
            ShoppingContextSnapshot(
                shopping_session_id="s-cards", buyer_id="b", locale="zh-CN", currency="CNY",
            ),
        )
        try:
            await tool(normalized_query="露营灯")
        finally:
            ShoppingContext.reset(token)

        queue.get_nowait()  # tool.invoke
        result_event = queue.get_nowait()
        assert result_event.type == "tool.result"
        hits = result_event.payload["hits"]
        assert hits and hits[0]["goods_id"] == 1001
