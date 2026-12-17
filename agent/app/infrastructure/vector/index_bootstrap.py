# -*- coding: utf-8 -*-
"""index_bootstrap

启动时对种子商品建向量库：searchable_text 批量 embed → ensure_ready → upsert（幂等）。
embedding 服务异常时仅告警不阻塞启动，检索链路自动降级关键词召回。

ProductIndexSynchronizer：商品快照热加载后做增量同步——按 searchable_text 指纹
只对变化商品重新 embed，未变化商品复用缓存向量；同时删除已从目录消失的商品点。
"""
from __future__ import annotations

import hashlib
import logging

from app.domain.catalog.ports.product_repository import ProductRepository
from app.domain.catalog.ports.retrieval_ports import EmbeddingClient, ProductVectorIndex
from app.domain.catalog.product import Product

logger = logging.getLogger(__name__)


def _fingerprint(product: Product) -> str:
    return hashlib.sha256(product.searchable_text().encode("utf-8")).hexdigest()[:16]


class ProductIndexSynchronizer:
    """目录 → 向量索引增量同步器（进程内缓存商品文本指纹与向量）。"""

    def __init__(
        self,
        product_repo: ProductRepository,
        embedder: EmbeddingClient,
        vector_index: ProductVectorIndex,
    ) -> None:
        self._product_repo = product_repo
        self._embedder = embedder
        self._vector_index = vector_index
        self._fingerprints: dict[str, str] = {}
        self._vectors: dict[str, list[float]] = {}

    async def sync(self) -> bool:
        """增量同步一次；失败告警返回 False（检索自动降级关键词召回）。"""
        try:
            products = await self._product_repo.list_all()
            if not products:
                logger.warning("商品库为空，跳过向量索引同步")
                return False

            changed: list[Product] = []
            changed_fps: dict[str, str] = {}
            for product in products:
                fp = _fingerprint(product)
                if self._fingerprints.get(product.product_id) != fp:
                    changed.append(product)
                    changed_fps[product.product_id] = fp

            if changed:
                new_vectors = await self._embedder.embed_batch(
                    [product.searchable_text() for product in changed],
                )
                if len(new_vectors) != len(changed):
                    raise RuntimeError("embedding 返回数量与变更商品数不一致")
                for product, vector in zip(changed, new_vectors):
                    self._vectors[product.product_id] = vector

            current_ids = {product.product_id for product in products}
            # 首次同步若全部命中缓存（理论不发生），仍需保证索引已建好
            missing_vectors = [p.product_id for p in products if p.product_id not in self._vectors]
            if missing_vectors:
                fetched = await self._embedder.embed_batch(
                    [p.searchable_text() for p in products if p.product_id in missing_vectors],
                )
                for product in products:
                    if product.product_id in missing_vectors:
                        vector = fetched[missing_vectors.index(product.product_id)]
                        self._vectors[product.product_id] = vector
                        self._fingerprints[product.product_id] = _fingerprint(product)

            embeddings = [self._vectors[product.product_id] for product in products]
            if not embeddings:
                return False
            await self._vector_index.ensure_ready(vector_dim=len(embeddings[0]))
            await self._vector_index.upsert_products(products, embeddings)

            stale = sorted(set(self._vectors) - current_ids)
            if stale:
                await self._vector_index.delete_products(stale)
                for product_id in stale:
                    self._vectors.pop(product_id, None)
                    self._fingerprints.pop(product_id, None)

            for product in products:
                self._fingerprints[product.product_id] = _fingerprint(product)

            logger.info(
                "向量索引同步完成：%d 个商品（变更 %d，删除 %d，dim=%d）",
                len(products), len(changed), len(stale), len(embeddings[0]),
            )
            return True
        except Exception as err:  # noqa: BLE001 —— 同步失败不阻塞主链路
            logger.warning("向量索引同步失败，检索将降级关键词召回：%s", err)
            return False


async def bootstrap_product_index_with_sync(
    product_repo: ProductRepository,
    embedder: EmbeddingClient,
    vector_index: ProductVectorIndex,
) -> ProductIndexSynchronizer:
    sync = ProductIndexSynchronizer(product_repo, embedder, vector_index)
    await sync.sync()
    return sync


async def bootstrap_product_index(
    product_repo: ProductRepository,
    embedder: EmbeddingClient,
    vector_index: ProductVectorIndex,
) -> bool:
    """建库成功返回 True；失败告警返回 False（检索走关键词降级）。"""
    try:
        products = await product_repo.list_all()
        embeddings = await embedder.embed_batch([p.searchable_text() for p in products])
        if not embeddings:
            logger.warning("商品库为空，跳过向量建库")
            return False
        await vector_index.ensure_ready(vector_dim=len(embeddings[0]))
        await vector_index.upsert_products(products, embeddings)
        logger.info("向量索引就绪：%d 个商品（dim=%d）", len(products), len(embeddings[0]))
        return True
    except Exception as err:  # noqa: BLE001 —— 建库失败不阻塞启动
        logger.warning("向量建库失败，检索将降级关键词召回：%s", err)
        return False