# -*- coding: utf-8 -*-
"""category_knowledge

品类洞察 RAG 知识库：复用 AgentScope 2.0 的 KnowledgeBase + QdrantStore + OpenAIEmbeddingModel。

与商品向量索引分开两套 collection：
    leomall_products     商品卡向量（模块一：二阶段召回）
    leomall_category_kb  品类洞察知识（本模块：RAG 问答）

建库流程：TextParser 读 knowledge/*.md → ApproxTokenChunker 切块 → insert_document（按文件名做 document_id，幂等）。

版本化（对标 KamaAgenticRAG 不可变集合）：
    - `knowledge_fingerprint()` 对 knowledge/*.md 的文件名+内容求 sha256；
    - 集合名带指纹前缀 `{category_kb_collection}_{fingerprint[:8]}`：
      内容没变 → 集合名不变 → 复用已建集合（bootstrap 按 document_id 幂等跳过）；
      内容变了 → 新指纹 → 新集合名 → 自动全量重建，旧集合保留可回滚/对比；
    - 语义缓存 namespace 也带上该指纹，知识更新后旧回复自动失效。
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Optional

from agentscope.credential import OpenAICredential
from agentscope.embedding import OpenAIEmbeddingModel
from agentscope.rag import ApproxTokenChunker, KnowledgeBase, QdrantStore, TextParser

from app.infrastructure.settings import PROJECT_ROOT, Settings

logger = logging.getLogger(__name__)

KNOWLEDGE_DIR = PROJECT_ROOT / "knowledge"


def knowledge_fingerprint(knowledge_dir: Optional[Path] = None) -> str:
    """知识库内容指纹：文件名 + 内容按文件名排序后求 sha256（前 16 位）。"""
    directory = Path(knowledge_dir or KNOWLEDGE_DIR)
    digest = hashlib.sha256()
    try:
        files = sorted(directory.glob("*.md"), key=lambda p: p.name)
    except OSError:
        return "noknowledge"
    if not files:
        return "noknowledge"
    for path in files:
        try:
            data = path.read_bytes()
        except OSError:
            continue
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(data)
        digest.update(b"\x00")
    return digest.hexdigest()[:16]

_KB_DESCRIPTION = (
    "leomall 商城品类导购知识库：家居床品、宠物、糕点、服饰文具等类目的"
    "选购口径、属性判断、价格区间、避坑点，以及商城服务与助手能力边界。"
)


def build_category_knowledge_base(settings: Settings) -> KnowledgeBase:
    """构建品类知识库对象（不建库，建库见 bootstrap_category_knowledge）。"""
    credential = OpenAICredential(
        api_key=settings.embedding_api_key,
        base_url=settings.embedding_base_url,
    )
    embedding_model = OpenAIEmbeddingModel(
        credential=credential,
        model=settings.embedding_model,
        dimensions=settings.embedding_dim,
        pass_dimensions=False,  # 兼容不接受 dimensions 入参的网关，维度仅用于建 collection
    )
    if settings.qdrant_url:
        vector_store = QdrantStore(url=settings.qdrant_url)
    else:
        local_path = settings.data_dir / "qdrant_kb_leomall"
        local_path.parent.mkdir(parents=True, exist_ok=True)
        vector_store = QdrantStore(path=str(local_path))
    # 版本化集合名：指纹变了就换新集合全量重建（旧集合保留，便于回滚/对比）
    version = knowledge_fingerprint()
    collection = f"{settings.category_kb_collection}_{version[:8]}"
    logger.info("品类知识库集合：%s（knowledge 指纹 %s）", collection, version)
    return KnowledgeBase(
        name="category_insight",
        description=_KB_DESCRIPTION,
        embedding_model=embedding_model,
        vector_store=vector_store,
        collection=collection,
    )


async def bootstrap_category_knowledge(
    knowledge_base: KnowledgeBase,
    knowledge_dir: Optional[Path] = None,
) -> int:
    """把 knowledge/*.md 灌入知识库（幂等），返回入库文档数；失败仅告警返回 0。"""
    directory = knowledge_dir or KNOWLEDGE_DIR
    try:
        await knowledge_base.ensure_collection()
        existing = {doc.document_id for doc in await knowledge_base.list_documents()}
        parser, chunker = TextParser(), ApproxTokenChunker(chunk_size=512, overlap=50)
        inserted = 0
        for md_file in sorted(directory.glob("*.md")):
            document_id = md_file.stem
            if document_id in existing:
                continue
            sections = await parser.parse(str(md_file), filename=md_file.name)
            chunks = await chunker.chunk(sections)
            await knowledge_base.insert_document(
                chunks=chunks,
                document_id=document_id,
                document_metadata={"source": md_file.name},
            )
            inserted += 1
        logger.info(
            "品类知识库就绪：新增 %d 篇，累计 %d 篇",
            inserted,
            len(existing) + inserted,
        )
        return inserted
    except Exception as err:  # noqa: BLE001 —— 知识库不可用不阻塞启动
        logger.warning("品类知识库建库失败，category_insight 将不可用：%s", err)
        return 0
