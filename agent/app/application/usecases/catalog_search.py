# -*- coding: utf-8 -*-
"""CatalogSearchUseCase（leomall 版）

商品检索核心 UseCase，二阶段召回 + 结构化硬约束过滤：
    1. EmbeddingClient 把 normalized_query 向量化
    2. ProductVectorIndex.search(top_n) 拿候选 product_id（Qdrant，COSINE）
    3. ProductRepository.find_by_ids 还原 Product 聚合
    4. Reranker 精排；失败/未配置时降级按向量分排序（rerank_applied=false）
    5. 组装 leomall 商品卡（goods_id / name / brief / pic_url / retail_price ...）

降级链（recall_strategy 如实标注）：
    embedding_rerank → embedding_only → keyword_2gram（无 embedding 服务时兜底）

与旧版跨境实现的差异：
    - 移除 TariffSchedule / ExchangeRateTable / landed_price，价格恒为人民币元；
    - 移除 ship_to 过滤，改为 category_id / is_new / is_hot / 价格区间 / 上架状态；
    - 商品卡直接输出 leomall 的 goods_id 整数字段，BFF 无需再做字段映射。

【读代码主线】execute() 里三个 if 就是三段降级：
    向量召回成功 → 试 rerank（成功=embedding_rerank，失败=embedding_only）
    向量召回失败 → 关键词召回（keyword_2gram）
    最后统一做硬约束过滤 + top_k 截断。
"""
from __future__ import annotations

import logging
from typing import Optional

from app.domain.catalog.ports.product_repository import ProductRepository
from app.domain.catalog.ports.retrieval_ports import (
    EmbeddingClient,
    ProductVectorIndex,
    Reranker,
)
from app.domain.catalog.product import Product
from app.domain.catalog.product_search_spec import ProductSearchSpec

logger = logging.getLogger(__name__)

# 一阶段召回候选数（> top_k，给精排与硬约束过滤留空间）
_RECALL_TOP_N = 20

# 被硬约束挡掉的候选回传条数上限（只回摘要，避免上下文膨胀）
_FILTERED_OUT_LIMIT = 3


def tokenize(text: str) -> set[str]:
    """极简分词：空格切词 + 中文连续段落的 2-gram/3-gram（关键词降级召回用）。

    leomall 商品名是连续中文（如 "轻奢纯棉刺绣水洗四件套"），
    只靠空格切词会完全失配，必须补 n-gram。

    例：'纯棉四件套' → {纯棉四件套, 纯棉, 棉四, 四件, 件套, 纯棉四, 棉四件, 四件套}
    """
    terms: set[str] = set()
    for chunk in text.lower().split():
        # 纯数字来自预算（"200元内"）或规格（"300根"），参与召回只会制造假命中
        if chunk.isdigit():
            continue
        terms.add(chunk)
        # 只对含中文且长度≥2 的片段做 n-gram（英文按空格切已经够用）
        if any("\u4e00" <= ch <= "\u9fff" for ch in chunk) and len(chunk) >= 2:
            terms.update(
                gram for gram in (chunk[i : i + 2] for i in range(len(chunk) - 1))
                if not gram.isdigit()
            )
            terms.update(
                gram for gram in (chunk[i : i + 3] for i in range(len(chunk) - 2))
                if not gram.isdigit()
            )
    return terms


class CatalogSearchUseCase:
    """检索用例：入参 ProductSearchSpec，出参 {hits, total_candidates, recall_strategy, rerank_applied, [filtered_out]}。

    依赖全部走构造注入（可选 None），因此「没有 embedding/rerank 服务」时也能跑关键词链路。
    """

    def __init__(
        self,
        product_repo: ProductRepository,
        embedder: Optional[EmbeddingClient] = None,
        vector_index: Optional[ProductVectorIndex] = None,
        reranker: Optional[Reranker] = None,
    ) -> None:
        self._product_repo = product_repo
        self._embedder = embedder
        self._vector_index = vector_index
        self._reranker = reranker

    async def list_categories(self) -> dict[int, str]:
        """目录快照里的类目映射 {category_id: category_name}（供工具参数封闭取值校验用）。"""
        categories: dict[int, str] = {}
        for product in await self._product_repo.list_all():
            if product.category_id and product.category_name:
                categories.setdefault(int(product.category_id), product.category_name)
        return categories

    async def execute(self, spec: ProductSearchSpec) -> dict:
        """执行两阶段召回 + 硬约束过滤，返回可直接下发的结果字典。"""
        scored: list[tuple[float, Product]] = []   # (分数, 商品) 列表
        recall_strategy = "keyword_2gram"          # 默认按最保守的策略标注
        rerank_applied = False

        # ---- 一阶段：向量召回（有 embedder + 索引才尝试）----
        if self._embedder is not None and self._vector_index is not None:
            try:
                scored = await self._vector_recall(spec)
                recall_strategy = "embedding_only"
            except Exception as err:  # noqa: BLE001 —— 召回基建异常必须降级而非失败
                logger.warning("向量召回不可用，降级关键词召回：%s", err)
                scored = []

        # ---- 二阶段：精排（仅在向量召回有结果时）----
        if recall_strategy == "embedding_only" and scored:
            try:
                scored = await self._rerank(spec, scored)
                recall_strategy = "embedding_rerank"
                rerank_applied = True
            except Exception as err:  # noqa: BLE001
                # rerank 失败不算错：保留向量分排序，策略标 embedding_only
                logger.warning("rerank 不可用，按向量分排序：%s", err)
        elif not scored:
            # 向量召回为空/失败 → 关键词 2-gram 兜底
            scored = await self._keyword_recall(spec)
            recall_strategy = "keyword_2gram"

        # ---- 硬约束过滤 + top_k 截断（硬约束走结构化过滤，不交给模型）----
        filtered: list[tuple[float, Product]] = []
        filtered_out: list[dict] = []
        rejected_seen: set[str] = set()
        for score, product in scored:
            reason = self._reject_reason(product, spec)
            if reason is None:
                filtered.append((score, product))
            elif (
                product.product_id not in rejected_seen
                and len(filtered_out) < _FILTERED_OUT_LIMIT
            ):
                # 只保留前 3 条被拒摘要：足够让模型解释「有货但超预算」
                rejected_seen.add(product.product_id)
                filtered_out.append(self._to_rejected(product, reason))

        # 召回前置过滤后候选不足 top_k：用关键词召回补齐（避免向量 Top20 被硬约束/偏好
        # 筛掉后直接返回空，而库里其实还有符合约束的商品）；不改 recall_strategy 语义。
        if len(filtered) < spec.top_k and recall_strategy != "keyword_2gram":
            try:
                extra = await self._keyword_recall(spec)
            except Exception as err:  # noqa: BLE001 —— 补齐失败不影响已有候选
                logger.warning("关键词补齐召回失败，沿用现有候选：%s", err)
                extra = []
            seen_ids = {product.product_id for _, product in filtered}
            for score, product in extra:
                if len(filtered) >= spec.top_k:
                    break
                if product.product_id in seen_ids:
                    continue
                reason = self._reject_reason(product, spec)
                if reason is None:
                    filtered.append((score, product))
                    seen_ids.add(product.product_id)
                elif (
                    product.product_id not in rejected_seen
                    and len(filtered_out) < _FILTERED_OUT_LIMIT
                ):
                    rejected_seen.add(product.product_id)
                    filtered_out.append(self._to_rejected(product, reason))

        hits = [self._to_card(score, product) for score, product in filtered[: spec.top_k]]
        result = {
            "hits": hits,
            "total_candidates": len(filtered),  # 过滤后总数（可能 > len(hits)）
            "recall_strategy": recall_strategy,
            "rerank_applied": rerank_applied,
        }
        if filtered_out:
            # 如实告知"召回到了但被硬约束挡掉"，避免模型把超预算商品说成"没有这个商品"
            result["filtered_out"] = filtered_out
        return result

    def _reject_reason(self, product: Product, spec: ProductSearchSpec) -> Optional[str]:
        """返回硬约束拒绝原因，None 表示通过。

        顺序对应文档里的「上架/类目/价格区间/新品/热卖」五道硬约束。
        """
        if not product.is_on_sale:
            return "off_sale"                                          # 已下架
        if spec.exclude_terms:
            haystack = product.searchable_text().lower()
            if any(term.lower() in haystack for term in spec.exclude_terms):
                return "preference_dislike"                            # 命中买家长期忌口黑名单
        if spec.category_id is not None and product.category_id != spec.category_id:
            return "category_mismatch"                                 # 类目不符
        if spec.price_max_major is not None and product.retail_price > spec.price_max_major:
            return "over_price_cap"                                    # 超预算上限
        if spec.price_min_major is not None and product.retail_price < spec.price_min_major:
            return "under_price_floor"                                 # 低于价格下限
        if spec.is_new is True and not product.is_new:
            return "not_new"                                           # 要求新品但不是
        if spec.is_hot is True and not product.is_hot:
            return "not_hot"                                           # 要求热卖但不是
        return None

    @staticmethod
    def _to_rejected(product: Product, reason: str) -> dict:
        """被拒候选的摘要（给模型解释用，不展示给买家）。"""
        return {
            "goods_id": int(product.product_id),
            "name": product.name,
            "category_name": product.category_name,
            "retail_price": round(product.retail_price, 2),
            "currency": "CNY",
            "reason": reason,
        }

    # ---- 一阶段：向量召回 ----

    async def _vector_recall(self, spec: ProductSearchSpec) -> list[tuple[float, Product]]:
        """query → embedding → 向量库 top_n → 用 id 还原 Product 聚合。

        向量库只存 id + 向量，商品详情始终以 Repository 为准（避免两份数据漂移）。
        """
        embedding = await self._embedder.embed(spec.normalized_query)
        # 动态召回数：top_k 越大需要越多候选给硬约束过滤留余量（20 起步，上限 100）
        recall_top_n = max(_RECALL_TOP_N, min(100, int(spec.top_k) * 5))
        vector_hits = await self._vector_index.search(embedding, top_n=recall_top_n)
        products = await self._product_repo.find_by_ids([hit.product_id for hit in vector_hits])
        by_id = {product.product_id: product for product in products}
        # 用 by_id[...] 取值时先判存在（if hit.product_id in by_id），防止索引里有已删除商品
        return [
            (hit.score, by_id[hit.product_id])
            for hit in vector_hits
            if hit.product_id in by_id
        ]

    # ---- 二阶段：精排 ----

    async def _rerank(
        self,
        spec: ProductSearchSpec,
        scored: list[tuple[float, Product]],
    ) -> list[tuple[float, Product]]:
        """用 cross-encoder 重排：documents 是每个商品的 searchable_text（名称+简介+属性）。"""
        if self._reranker is None:
            raise RuntimeError("Reranker 未配置")  # 由上层 catch 后降级为 embedding_only
        documents = [product.searchable_text() for _, product in scored]
        rerank_scores = await self._reranker.rerank(spec.normalized_query, documents)
        # 用 enumerate 对齐：rerank_scores[i] 对应 scored[i] 的商品
        reranked = [(rerank_scores[i], product) for i, (_, product) in enumerate(scored)]
        reranked.sort(key=lambda pair: pair[0], reverse=True)
        return reranked

    # ---- 兜底：关键词召回 ----

    async def _keyword_recall(self, spec: ProductSearchSpec) -> list[tuple[float, Product]]:
        """全量商品逐条打分（离线快照通常几千条，够用；量再大应换倒排索引）。"""
        query_terms = tokenize(spec.normalized_query)
        candidates: list[tuple[float, Product]] = []
        for product in await self._product_repo.list_all():
            score = self._keyword_score(query_terms, product, spec)
            if score > 0:
                candidates.append((score, product))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        return candidates

    @staticmethod
    def _keyword_score(query_terms: set[str], product: Product, spec: ProductSearchSpec) -> float:
        """关键词得分 = 命中词数 + 名称加权 + 品类槽位加权。

        权重设计意图：名称命中比简介/详情命中更可信（×2），
        品类槽位命中又比全文命中更可信（+3），保证「槽位过滤」优先于「碰巧含词」。
        """
        doc_terms = tokenize(product.searchable_text())
        matched = query_terms & doc_terms
        if not matched:
            return 0.0
        score = float(len(matched))
        # 名称命中比简介/详情命中更可信，加权
        name_terms = tokenize(product.name)
        score += 2.0 * len(query_terms & name_terms)
        # 品类槽位命中加权，让"槽位过滤"优于全文命中
        if spec.category and spec.category in product.category_name:
            score += 3.0
        if spec.category_id is not None and spec.category_id == product.category_id:
            score += 3.0
        return score

    # ---- 商品卡组装 ----

    @staticmethod
    def _to_card(score: float, product: Product) -> dict:
        """在 Product.to_card() 的基础上补 score 与币种，字段名与 Java 的 snake→camel 映射对齐。"""
        card = product.to_card()
        card["score"] = round(score, 4)
        card["currency"] = "CNY"
        return card
