# -*- coding: utf-8 -*-
"""装配容器（Composition Root）

API 进程与 worker 进程共用同一份接线，避免两处各自 new 一套导致行为漂移。
洋葱由内向外装配：infrastructure → application → （presentation 在 server.py）。

所有外部依赖都是可选的，按「不配就降级」设计：
    DATABASE_URL 未配 → SQLite；= "file" → JSON 文件存储
    REDIS_URL    未配 → 无缓存、无队列、无跨进程事件背板
    QUEUE_ENABLED=0  → 不入队，请求在 API 进程内直接跑（三期行为）

【在全链路里的位置】
    server.py 的 lifespan 调用 build_container()，把下面这些对象一次性接好：
        settings / bus / orchestrator / catalog_search / product_repo / cache …
    从此「谁依赖谁」全部在构造期固定，业务代码里不再出现 new（好测试、好替换）。
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app.application.agents.main_agent import MainAgentFactory, SessionRegistry
from app.application.agents.orchestrator import MainAgentOrchestrator
from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.agents.search_agent import SearchAgentFactory
from app.application.agents.session_locks import SessionLockRegistry
from app.application.agents.trade_agent import TradeAgentFactory
from app.application.harness.assertions import SequencingTracker
from app.application.harness.drift_detector import DriftDetector
from app.application.harness.loop_detector import LoopDetector
from app.application.harness.tool_budget import ToolBudgetTracker
from app.application.memory.constraint_extractor import ConstraintExtractor
from app.application.memory.preference_selector import PreferenceSelector
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.application.usecases.order_usecases import (
    CancelOrderUseCase,
    PlaceOrderUseCase,
    QueryOrderUseCase,
)
from app.domain.queue.ports.task_queue import TaskQueue
from app.domain.catalog.shopping_case import ShoppingCaseStore
from app.infrastructure.cache.cached_embedding_client import CachedEmbeddingClient
from app.infrastructure.cache.redis_cache import RedisCache
from app.infrastructure.cache.semantic_cache import SemanticCache
from app.infrastructure.embedding.openai_embedding_client import OpenAIEmbeddingClient
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.llm import create_chat_model
from app.infrastructure.persistence.in_memory_repositories import InMemoryOrderRepository
from app.infrastructure.persistence.leomall_catalog import LeomallProductRepository
from app.infrastructure.persistence.json_file_stores import (
    JsonFileConversationStore,
    JsonFilePreferenceStore,
    JsonFileSessionStore,
)
from app.infrastructure.persistence.sql.repositories import (
    SqlConversationStore,
    SqlOrderRepository,
    SqlPreferenceStore,
    SqlSessionStore,
    bootstrap_schema,
    create_engine,
)
from app.infrastructure.queue.redis_stream_queue import (
    RedisEventBackplane,
    RedisStreamTaskQueue,
)
from app.infrastructure.rag.category_knowledge import (
    bootstrap_category_knowledge,
    build_category_knowledge_base,
    knowledge_fingerprint,
)
from app.infrastructure.rerank.http_reranker import HttpReranker
from app.infrastructure.resilience import CircuitBreakerRegistry
from app.infrastructure.settings import Settings, load_settings
from app.infrastructure.shared_breaker import SharedCircuitBreakerRegistry
from app.infrastructure.throttle import GatewayThrottle, RedisGatewayThrottle
from app.infrastructure.tracing import setup_tracing
from app.infrastructure.vector.index_bootstrap import (
    ProductIndexSynchronizer,
    bootstrap_product_index,
)
from app.infrastructure.vector.qdrant_product_index import QdrantProductIndex

logger = logging.getLogger(__name__)


def _prompt_fingerprint() -> str:
    """提示词文件指纹，用作语义缓存 namespace 的一部分。

    prompt 一改，旧缓存的回复就不再代表当前 Agent 行为，必须作废。
    读不到文件时返回固定值，不因此阻断启动。
    """
    path = Path(__file__).resolve().parent / "application" / "prompts" / "leomall.yml"
    try:
        # 只取前 8 位：够区分版本，又不会把 namespace 拉长
        return hashlib.sha256(path.read_bytes()).hexdigest()[:8]
    except OSError:
        return "noprompt"


def _response_text(response: Any) -> str:
    if isinstance(response, str):
        return response
    content = getattr(response, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
            else:
                parts.append(str(getattr(item, "text", "") or ""))
        return "".join(parts)
    return str(getattr(response, "text", "") or "")


def _build_drift_judge(settings: Settings, throttle: Any, bus: TradeEventBus):
    """漂移检测的可选 LLM 终审：仅在纯计算信号未命中且到达检测轮次时调用。"""
    from agentscope.message import UserMsg

    judge_model = create_chat_model(settings, stream=False, throttle=throttle, bus=bus)

    async def judge(original_query: str, actions: str) -> str:
        prompt = (
            "你是电商导购 Agent 的行为审计员。判断下面的动作轨迹是否已经偏离买家原始诉求。\n"
            f"原始诉求：{original_query}\n"
            f"最近动作：\n{actions}\n"
            "如果仍然围绕原始诉求，只回复：正常。"
            "如果明显跑偏，用一句话说明原因（不超过 60 字）。"
        )
        response = await judge_model([UserMsg("drift_judge", prompt)])
        return _response_text(response).strip()[:120] or "正常"

    return judge


@dataclass
class Container:
    """装配结果：所有跨层依赖的「句柄集合」，既是依赖注入的根，也是测试替身的挂载点。"""
    settings: Settings
    bus: TradeEventBus
    orchestrator: MainAgentOrchestrator
    cache: RedisCache
    semantic_cache: SemanticCache
    task_queue: Optional[TaskQueue]        # None 表示队列未启用
    backplane: Optional[RedisEventBackplane]
    query_order: QueryOrderUseCase
    cancel_order: CancelOrderUseCase
    product_repo: LeomallProductRepository
    catalog_search: CatalogSearchUseCase
    embedder: Any
    vector_index: QdrantProductIndex
    knowledge_base: Any
    db_engine: Any
    index_sync: Optional[ProductIndexSynchronizer] = None
    preference_store: Any = None
    kb_version: str = ""

    async def startup(self) -> None:
        """建表 / 建向量库 / 建知识库。任一失败只告警，对应能力降级但服务可用。"""
        if self.db_engine is not None:
            try:
                await bootstrap_schema(self.db_engine, bootstrap=self.settings.db_bootstrap)
            except Exception as err:  # noqa: BLE001
                logger.warning("数据库建表失败，持久化能力不可用：%s", err)
        if isinstance(self.task_queue, RedisStreamTaskQueue):
            try:
                await self.task_queue.ensure_group()  # 消费者组不存在时创建
            except Exception as err:  # noqa: BLE001
                logger.warning("队列消费者组创建失败：%s", err)
        # 本地确定性推荐模式没有 embedding 服务，直接走关键词召回，
        # 不尝试建向量库（否则每轮都会打一条无意义的降级告警）
        if not self.settings.local_fallback:
            if self.index_sync is not None:
                await self.index_sync.sync()
            else:
                await bootstrap_product_index(self.product_repo, self.embedder, self.vector_index)
            if self.knowledge_base is not None:
                await bootstrap_category_knowledge(self.knowledge_base)

    async def shutdown(self) -> None:
        """反向释放：向量库连接 → 缓存连接 → 数据库连接池。"""
        await self.vector_index.close()
        await self.cache.close()
        if self.db_engine is not None:
            await self.db_engine.dispose()


async def build_container() -> Container:
    """按「基础设施 → 应用」顺序装配。读这份代码就等于读整个服务的依赖图。"""
    settings = load_settings()
    setup_tracing(settings)

    # ==================== 1) Infrastructure ====================
    # 商品目录以 leomall 导出的离线快照为唯一来源（旧的跨境种子已废弃）
    product_repo = LeomallProductRepository(settings.catalog_snapshot_path)
    bus = TradeEventBus()
    vector_index = QdrantProductIndex(settings)
    # 精排服务是可选的：没配 reranker_base_url 就不建，检索自动降级为 embedding_only
    reranker = HttpReranker(settings) if settings.reranker_base_url else None

    cache = RedisCache(settings.redis_url)
    raw_embedder = OpenAIEmbeddingClient(settings)
    # 有缓存就给 embedding 套一层缓存：重复的 query 不重复计费
    embedder = (
        CachedEmbeddingClient(raw_embedder, cache, settings.embedding_model)
        if cache.enabled
        else raw_embedder
    )
    # 品类知识内容指纹：集合名与语义缓存失效都按它版本化（改 knowledge/*.md 即生效）
    kb_version = knowledge_fingerprint()
    semantic_cache = SemanticCache(
        cache,
        embedder,
        threshold=settings.semantic_cache_threshold,  # 相似度阈值，决定「多像才算命中」
        enabled=settings.semantic_cache_enabled,
        # 模型名 + 提示词指纹入 key：改 prompt 或换模型后旧回复自动失效
        namespace=f"{settings.llm_model}:{_prompt_fingerprint()}",
        # 商品快照版本也入 key：改价/上下架后旧缓存里的文本与商品卡必须失效
        catalog_version_provider=lambda: product_repo.version,
        # 品类知识库版本也入 key：知识口径更新后旧回复必须失效
        kb_version_provider=lambda: kb_version,
    )
    # 无 LLM/Embedding 密钥时不构造品类知识库：AgentScope 的 OpenAIEmbeddingModel
    # 在 api_key 为空时会直接抛 OpenAIError，导致整个服务起不来。
    # 本地确定性推荐模式不经过 Agent，也就用不到 RAG 知识库。
    knowledge_base = None if settings.local_fallback else build_category_knowledge_base(settings)

    # 队列与事件背板都依赖 Redis：没有 Redis 就退回单进程直跑
    task_queue: Optional[TaskQueue] = None
    backplane: Optional[RedisEventBackplane] = None
    if cache.enabled and settings.queue_enabled:
        task_queue = RedisStreamTaskQueue(cache.client)
        backplane = RedisEventBackplane(cache.client)
        # 关键：worker 与 API 是两个进程，不接背板前端收不到 worker 产生的事件
        bus.attach_backplane(backplane)
        logger.info("队列已启用（Redis Stream），事件走跨进程背板")
    else:
        logger.info("队列未启用，意图在当前进程内直接执行")

    # ---- 存储形态：真 DB 还是本地文件（二选一，接口一致）----
    use_database = settings.database_url != "file"
    db_engine = create_engine(settings.database_url) if use_database else None
    if db_engine is not None:
        # 四个 Store 都基于 SQLAlchemy 引擎：订单 / 偏好 / 会话状态 / 对话流水
        order_repo = SqlOrderRepository(db_engine)
        preference_store = SqlPreferenceStore(db_engine)
        session_store = SqlSessionStore(db_engine)
        conversation_store = SqlConversationStore(db_engine)
        logger.info("持久化形态：%s", db_engine.url.get_backend_name())
    else:
        # 无 DB 时的开发/演示形态：订单在内存，其余落 JSON 文件
        order_repo = InMemoryOrderRepository()
        preference_store = JsonFilePreferenceStore(settings.data_dir)
        session_store = JsonFileSessionStore(settings.data_dir)
        conversation_store = JsonFileConversationStore(settings.data_dir)
        logger.info("持久化形态：本地 JSON 文件（DATABASE_URL=file）")

    # 熔断注册表：开 BREAKER_SHARED 且 Redis 可用时跨实例共享，否则进程内
    if settings.breaker_shared and cache.enabled:
        circuit_registry = SharedCircuitBreakerRegistry(
            cache,
            failure_threshold=settings.tool_failure_threshold,
            reset_seconds=settings.tool_circuit_reset_seconds,
        )
        logger.info("熔断状态：Redis 跨实例共享")
    else:
        circuit_registry = CircuitBreakerRegistry(
            failure_threshold=settings.tool_failure_threshold,
            reset_seconds=settings.tool_circuit_reset_seconds,
        )
    # 全进程唯一的网关配额闸门：三个 Agent 工厂共用，否则各限一份等于没限。
    # Redis 可用时用分布式租约/滑窗（多实例共享配额）；否则退回进程内实现。
    if cache.enabled:
        throttle: Any = RedisGatewayThrottle(
            cache,
            max_concurrency=settings.llm_max_concurrency,
            min_interval_seconds=settings.llm_min_interval_seconds,
        )
        logger.info("LLM 网关配额闸门：Redis 分布式限流")
    else:
        throttle = GatewayThrottle(
            max_concurrency=settings.llm_max_concurrency,
            min_interval_seconds=settings.llm_min_interval_seconds,
        )
    # 护栏判定器同样全进程唯一：按会话累积状态，需跨 Agent 实例与轮次共享
    sequencing_tracker = SequencingTracker()
    loop_detector = LoopDetector(repeat_threshold=settings.loop_repeat_threshold)
    # 每轮工具预算 + 参数级去重：主/子 Agent 与编排层共用同一实例
    tool_budget = ToolBudgetTracker(max_calls_per_turn=settings.tool_budget_per_turn)
    # 会话级购物约束状态：编排层写入、product_search_tool 读取（缺省槽位继承）
    case_store = ShoppingCaseStore()
    # 漂移检测默认关：它会改变模型行为（并可选地额外调轻量模型），
    # 必须是显式开启的选择；关时注入 None，主链路零开销
    drift_detector = None
    if settings.drift_detect_enabled:
        drift_detector = DriftDetector(
            judge=(
                _build_drift_judge(settings, throttle, bus)
                if not settings.local_fallback
                else None
            ),
        )

    # ==================== 2) Application ====================
    # 检索用例：local_fallback 时不传 embedder/vector_index → 天然走关键词召回
    catalog_search = CatalogSearchUseCase(
        product_repo,
        embedder=None if settings.local_fallback else embedder,
        vector_index=None if settings.local_fallback else vector_index,
        reranker=reranker,
    )
    # 订单三用例：只在 enable_trade_tools=True 时才被真正注册成工具
    place_order = PlaceOrderUseCase(product_repo, order_repo)
    query_order = QueryOrderUseCase(order_repo)
    cancel_order = CancelOrderUseCase(product_repo, order_repo)

    # 两个子 Agent 工厂（检索专家 / 交易专家）：task_dispatch 调度时用
    # 护栏判定器与候选登记表全进程唯一，主/子 Agent 必须共享同一份
    recommendation_registry = RecommendationRegistry()
    search_factory = SearchAgentFactory(
        settings, catalog_search, bus, knowledge_base, circuit_registry, throttle,
        preference_store=preference_store,
        registry=recommendation_registry,
        sequencing=sequencing_tracker,
        loop_detector=loop_detector,
        tool_budget=tool_budget,
        case_store=case_store,
    )
    trade_factory = TradeAgentFactory(
        settings, place_order, query_order, cancel_order, bus, circuit_registry, throttle,
        sequencing=sequencing_tracker,
        loop_detector=loop_detector,
        tool_budget=tool_budget,
    )
    # 偏好选取器：主 Agent 注入与子 Agent 注入共用同一实例，口径不会两头漂。
    # 用带缓存的 embedder：重复的偏好 statement 不会每轮重复 embed。
    preference_selector = PreferenceSelector(
        embedder=embedder,
        relevance_enabled=settings.preference_relevance_enabled,
    )
    # 主 Agent 工厂 → 会话注册表 → 编排器，三层依次依赖
    main_factory = MainAgentFactory(
        settings, search_factory, trade_factory, bus, preference_store, circuit_registry, throttle,
        sequencing=sequencing_tracker,
        loop_detector=loop_detector,
        preference_selector=preference_selector,
        recommendation_registry=recommendation_registry,
        tool_budget=tool_budget,
        case_store=case_store,
    )
    sessions = SessionRegistry(main_factory, session_store)
    # 会话淘汰时同步清理护栏判定器中的同会话条目，防止进程级状态无限增长
    sessions.add_evict_hook(sequencing_tracker.reset)
    sessions.add_evict_hook(loop_detector.reset)
    sessions.add_evict_hook(tool_budget.reset)
    sessions.add_evict_hook(case_store.reset)
    # 类目别名表来自商品快照（快照热加载后新类目需重启才进抽取器；评估影响很小）
    try:
        catalog_products = await product_repo.list_all()
    except Exception:  # noqa: BLE001 —— 目录读取失败不阻断启动
        catalog_products = []
    constraint_extractor = ConstraintExtractor(
        {int(p.category_id): p.category_name for p in catalog_products if p.category_id and p.category_name},
    )
    orchestrator = MainAgentOrchestrator(
        sessions, bus, preference_store, conversation_store, semantic_cache,
        output_guard_enabled=settings.output_guard_enabled,
        loop_detector=loop_detector,
        token_budget_total=settings.token_budget_total,
        drift_detector=drift_detector,
        preference_selector=preference_selector,
        preference_top_k=settings.preference_top_k,
        recommendation_registry=recommendation_registry,
        session_locks=SessionLockRegistry(),
        fact_guard_enabled=settings.fact_guard_enabled,
        tool_budget=tool_budget,
        case_store=case_store,
        constraint_extractor=constraint_extractor,
    )

    # ==================== 3) 返回容器 ====================
    return Container(
        settings=settings,
        bus=bus,
        orchestrator=orchestrator,
        cache=cache,
        semantic_cache=semantic_cache,
        task_queue=task_queue,
        backplane=backplane,
        query_order=query_order,
        cancel_order=cancel_order,
        product_repo=product_repo,
        catalog_search=catalog_search,
        embedder=embedder,
        vector_index=vector_index,
        knowledge_base=knowledge_base,
        db_engine=db_engine,
        index_sync=(
            None if settings.local_fallback
            else ProductIndexSynchronizer(product_repo, embedder, vector_index)
        ),
        preference_store=preference_store,
        kb_version=kb_version,
    )
