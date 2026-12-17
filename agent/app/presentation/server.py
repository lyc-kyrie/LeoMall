# -*- coding: utf-8 -*-
"""FastAPI 服务入口

路由：
    POST /commerce/intents                 提交买家意图（同步返回最终回复；启用队列时内部入队后等结果）
    POST /commerce/intents/stream          提交买家意图（SSE 流式：delta 逐 token + final 全量结果）
    POST /commerce/intents/async           提交买家意图（立即返回 task_id，结果走 WS 或轮询）
    GET  /commerce/tasks/{task_id}         查任务状态（queued / running / done / failed）
    WS   /commerce/events                  订阅会话事件流
    GET  /commerce/orders/{order_id}       查询订单（直连 UseCase，不过 Agent）
    POST /commerce/orders/{order_id}/cancel  取消订单（直连 UseCase）
    GET  /health                           健康检查（含依赖连通性与队列深度）

启动：
    uv run uvicorn app.presentation.server:app --port 8000
    uv run python -m app.worker          # 启用队列时另起消费进程

同步接口为什么保留：13 case 评测脚本与前端都依赖它直接返回 final_text，
改成纯异步会一次性搞挂回归与前端。削峰由 worker 并发度保证，与接口形态无关。

【在全链路里的位置】
    Spring Boot（AgentGateway） → 本文件（HTTP 层） → orchestrator（业务编排） → 模型/工具
    本文件只做「HTTP 入口 + 鉴权 + 事件转 SSE」，不写业务逻辑：
      - token 流：订阅事件总线拿到 token.delta，原样转成 SSE 的 delta 事件；
      - 商品卡：收集 tool.result 里的 hits，去重排序后放进 final 的 recommendations。
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import re
import time
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Response, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import text

from app.application.agents.card_events import extract_hits_from_events
from app.application.agents.orchestrator import PUBLIC_ERROR_TEXT, SubmitIntentInput
from app.composition import Container, build_container
from app.domain.buyer.preference import dislike_keywords
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.domain.queue.ports.task_queue import IntentTask, TaskStatus
from app.infrastructure.idempotency import (
    IDEMPOTENCY_TTL_SECONDS,
    idempotency_key,
    intent_fingerprint,
)
from app.infrastructure.metrics import metrics as runtime_metrics
from app.presentation.connection import ConnectionManager
from app.presentation.dto import (
    CancelOrderRequest,
    RecommendationItem,
    SubmitIntentRequest,
    SubmitIntentResponse,
)

# 全局日志：uvicorn 下也能看到业务日志；格式里带时间/级别/logger 名，便于 grep
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

logger = logging.getLogger(__name__)

# ---------- 幂等相关常量 ----------
# 幂等键有效期：同一会话同一句话在此窗口内重复提交视为重复请求
_IDEMPOTENCY_TTL_SECONDS = IDEMPOTENCY_TTL_SECONDS
# 轮数计数器存活时长：比幂等窗口长得多，让一整段会话都能被正确分类
_TURN_COUNTER_TTL_SECONDS = 86400

# P3-10：无 Redis 队列时同步直跑路径的进程内短窗口幂等。
# 队列路径的幂等在 _enqueue（Redis SETNX）；同步路径此前完全没有保护，
# 重复提交会重复执行 handle_intent（含下单等写操作）。这里用「会话+问句」
# 指纹做结果缓存：窗口内已完成的重复请求直接返回原结果，不再执行；
# 处理中的并发重复返回 409。单进程内存实现，多副本部署请启用 Redis 队列。
_SYNC_IDEM_TTL_SECONDS = 30
_sync_idem_lock = asyncio.Lock()                 # 保护下面两个结构（asyncio 单线程也需要，因为 await 会切换）
_sync_idem_done: dict[str, tuple[float, dict]] = {}  # fp -> (过期时刻, 已完成结果)
_sync_idem_pending: set[str] = set()             # 正在处理的 fp（用于 409 与并发去重）


def _intent_fingerprint(session_id: str, raw_query: str) -> str:
    """幂等指纹：会话 + 原句的 sha256 前 32 位。同一句重复问才算重复，换句话不算。"""
    return intent_fingerprint(session_id, raw_query)


async def _sync_idem_begin(fp: str) -> tuple[bool, Optional[dict]]:
    """返回 (是否命中缓存, 缓存结果)。未命中则登记为处理中，取得执行权。"""
    now = time.monotonic()  # 单调时钟，不受系统时间调整影响
    async with _sync_idem_lock:
        # 顺手清理过期条目（惰性 GC，避免字典无限增长）
        for key in [k for k, (exp, _) in _sync_idem_done.items() if exp <= now]:
            _sync_idem_done.pop(key, None)
        hit = _sync_idem_done.get(fp)
        if hit is not None:
            return True, hit[1]
        if fp in _sync_idem_pending:
            # 同一句正在跑：409，让调用方别重复等
            raise HTTPException(status_code=409, detail="相同请求正在处理中，请勿重复提交")
        _sync_idem_pending.add(fp)  # 抢占执行权
    return False, None


async def _sync_idem_finish(fp: str, result: Optional[dict]) -> None:
    """成功则缓存结果供窗口内复用；失败则释放登记，允许调用方重试。"""
    async with _sync_idem_lock:
        _sync_idem_pending.discard(fp)
        if result is not None:
            _sync_idem_done[fp] = (time.monotonic() + _SYNC_IDEM_TTL_SECONDS, result)


# ---- leomall 集成：内部鉴权 / 推荐结果提取 / 本地确定性降级 ----

# ---------- 本地降级模式（无 LLM_API_KEY 时启用）的极简 NLU ----------
# 预算抽取：覆盖「预算300元」「300元以内」「300块能买啥」等常见说法
_BUDGET_PATTERNS = (
    r"(?:预算|不超过|不高于|低于|少于|控制在)\s*(\d+(?:\.\d+)?)\s*(?:元|块|块钱|rmb)?",
    r"(\d+(?:\.\d+)?)\s*(?:元|块|块钱)\s*(?:以内|以下|之内|内|左右|预算)",
    r"(\d+(?:\.\d+)?)\s*(?:元|块|块钱)\s*(?:能买|可以买|搞定|左右)",
)


def _parse_budget(raw_query: str) -> Optional[float]:
    """从自然语言里抽出预算上限（人民币元），抽不到返回 None。

    第三条限制 (0 < value < 1_000_000) 是防呆：避免把「1999年」之类的数字当成预算。
    """
    for pattern in _BUDGET_PATTERNS:
        match = re.search(pattern, raw_query, flags=re.I)
        if match:
            try:
                value = float(match.group(1))
                if 0 < value < 1_000_000:
                    return value
            except ValueError:
                continue
    return None


# 本地模式下没有 LLM 做 query 改写，用一张极简意图同义词表补足口语 → 商品名鸿沟
_QUERY_SYNONYMS = (
    ("礼物", "礼盒 礼品 送礼 伴手礼"),
    ("送人", "礼盒 礼品 送礼"),
    ("送礼", "礼盒 礼品"),
    ("床品", "四件套 被 枕 床单"),
    ("睡觉", "四件套 被 枕 床品"),
    ("养猫", "猫 宠物"),
    ("养狗", "狗 宠物"),
    ("做饭", "锅 厨具 厨房"),
    ("厨房", "锅 厨具"),
    ("收纳", "收纳 整理 置物"),
)


# 只移除明确的预算短语：带预算引导词（预算/不超过…）或带货币单位（元/块）才算，
# 避免把「5件套」「300根」「1.8米」这类规格数字误删成空词。
_BUDGET_PHRASE_RE = re.compile(
    r"(?:预算|不超过|不高于|低于|少于|控制在)\s*\d+(?:\.\d+)?\s*(?:元|块|块钱|rmb)?"
    r"(?:\s*(?:以内|以下|之内|内|左右|能买啥|可以买啥|能买|可以买|搞定))?"
    r"|\d+(?:\.\d+)?\s*(?:元|块|块钱|rmb)\s*"
    r"(?:以内|以下|之内|内|左右|能买啥|可以买啥|能买|可以买|搞定)?",
    flags=re.I,
)


def _expand_query(raw_query: str) -> str:
    """去掉预算短语，补上常见购物意图的同义词，供关键词降级召回使用。

    例：「200元以内的床品」→「床品 四件套 被 枕 床单」
    预算本身不进 query，而是作为 price_max_major 硬约束传给检索（见 _local_recommend）。
    """
    cleaned = _BUDGET_PHRASE_RE.sub(" ", raw_query)
    extras = [words for keyword, words in _QUERY_SYNONYMS if keyword in raw_query]
    # 原句可能被清成空串（如只问「200元以内」），此时退回原句
    return " ".join([cleaned.strip(), *extras]).strip() or raw_query


def _to_recommendations(
    hits: list[dict], limit: int = 4, preserve_order: bool = False,
) -> list[RecommendationItem]:
    """把本轮商品卡收敛成去重、截断 4 条的推荐列表。

    preserve_order=True 用于模型显式提交（recommend_products_tool）或缓存中的
    有序清单：保留模型推荐顺序；否则按分数排序（兼容多轮原始检索合并）。
    """
    best: dict[int, dict] = {}
    order: list[int] = []
    for hit in hits:
        try:
            goods_id = int(hit["goods_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if goods_id not in best:
            order.append(goods_id)
        current = best.get(goods_id)
        # 同一商品多次命中保留分数更高的卡片；显式清单以最后一次提交为准
        if current is None or float(hit.get("score") or 0) >= float(current.get("score") or 0):
            best[goods_id] = hit
    if preserve_order:
        ordered = [best[goods_id] for goods_id in order if goods_id in best]
    else:
        ordered = sorted(best.values(), key=lambda h: float(h.get("score") or 0), reverse=True)
    return [
        RecommendationItem(
            goods_id=int(h["goods_id"]),
            rank=index + 1,
            score=round(float(h.get("score") or 0), 4),
            name=str(h.get("name") or ""),
            brief=str(h.get("brief") or ""),
            pic_url=str(h.get("pic_url") or ""),
            retail_price=float(h.get("retail_price") or 0),
            counter_price=float(h.get("counter_price") or 0),
            category_name=str(h.get("category_name") or ""),
        )
        for index, h in enumerate(ordered[:limit])
    ]


class _Collected:
    """一次意图执行收集到的结果集合。

    仍可按旧的 5 元组解包：`final_text, hits, ok, error_code, explicit = ...`；
    同时通过属性携带 evidence / stop_reason（新增能力不破坏既有调用方）。
    """

    __slots__ = ("final_text", "hits", "ok", "error_code", "explicit", "evidence", "stop_reason")

    def __init__(
        self,
        final_text: str,
        hits: list[dict],
        ok: bool,
        error_code: str,
        explicit: bool,
        evidence: Optional[list[dict]] = None,
        stop_reason: str = "answered",
    ) -> None:
        self.final_text = final_text
        self.hits = hits
        self.ok = ok
        self.error_code = error_code
        self.explicit = explicit
        self.evidence = list(evidence or [])
        self.stop_reason = stop_reason

    def __iter__(self):
        yield self.final_text
        yield self.hits
        yield self.ok
        yield self.error_code
        yield self.explicit


def _evidence_from_events(events) -> list[dict]:
    """从事件流里提取品类知识证据（去重，保持出现顺序）。"""
    seen: set[str] = set()
    ordered: list[dict] = []
    for event in events:
        payload = getattr(event, "payload", None)
        if not isinstance(payload, dict) or payload.get("tool") != "category_insight_tool":
            continue
        items = payload.get("evidence")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            key = str(item.get("id") or item.get("source") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            ordered.append(item)
    return ordered


async def _collect_hits(
    c: Container, session_id: str, awaitable,
) -> _Collected:
    """跑一轮 Agent，同时收集本轮商品卡与知识证据事件。

    返回 _Collected（可按 5 元组解包为 final_text, hits, ok, error_code, explicit）：
      - 优先采用 recommend_products_tool 显式提交的 selected（有序）；
      - 没有显式提交时才降级用原始 product_search hits；
      - 编排层显式 ok=False 时不再谎报成功；
      - evidence / stop_reason 来自编排层结果，用于 DTO 透传。
    """
    queue = c.bus.subscribe(session_id)
    try:
        result = await awaitable
        final_text = result.final_text if hasattr(result, "final_text") else str(result)
        ok = bool(getattr(result, "ok", True))
        error_code = str(getattr(result, "error_code", "") or "")
        events: list = []
        while not queue.empty():
            events.append(queue.get_nowait())
        selected, raw = extract_hits_from_events(events)
        result_hits = list(getattr(result, "hits", ()) or ())
        explicit = bool(getattr(result, "explicit_cards", False))
        if result_hits:
            # 编排层已经汇总好（缓存命中或正常完成）
            hits = result_hits
            explicit = explicit or bool(selected)
        else:
            hits = selected if selected else raw
            explicit = bool(selected)
        result_evidence = [dict(item) for item in (getattr(result, "evidence", ()) or ()) if isinstance(item, dict)]
        evidence = result_evidence or _evidence_from_events(events)
        stop_reason = str(getattr(result, "stop_reason", "") or ("answered" if ok else "error"))
        return _Collected(final_text, hits, ok, error_code, explicit, evidence, stop_reason)
    finally:
        # 必须退订：否则同一 session 的队列会一直堆积到内存里
        c.bus.unsubscribe(session_id, queue)


async def _local_recommend(c: Container, raw_query: str, buyer_id: str = "") -> tuple[str, list[dict], str]:
    """无 LLM 密钥时的确定性推荐：直接跑检索链路 + 结构化预算/偏好过滤。

    保证 leomall 集成在零外部密钥条件下也能端到端跑通与验收。
    正式环境配置 LLM_API_KEY 后会自动走完整 Agent 链路。
    返回 (回复文案, hits, 召回策略)，由调用方组装成 SubmitIntentResponse（model=local-fallback / degraded=True）。
    """
    budget = _parse_budget(raw_query)
    # 本地降级也遵守买家 dislike 黑名单，与正式检索链路口径一致
    exclude_terms: tuple[str, ...] = ()
    preference_store = getattr(c, "preference_store", None)
    if buyer_id and preference_store is not None:
        try:
            preferences = await preference_store.list_by_buyer(buyer_id)
            keywords: list[str] = []
            for preference in preferences:
                if preference.kind != "dislike":
                    continue
                for keyword in dislike_keywords(preference.statement):
                    if keyword not in keywords:
                        keywords.append(keyword)
            exclude_terms = tuple(keywords)
        except Exception as err:  # noqa: BLE001 —— 偏好读取失败不阻断本地推荐
            logger.warning("本地推荐读取偏好失败：%s", err)
    spec = ProductSearchSpec(
        normalized_query=_expand_query(raw_query),  # 口语 → 商品词
        top_k=4,                                   # 上限 4（与全局产品决策一致）
        price_max_major=budget,                    # 预算作为硬约束，单位「元」
        exclude_terms=exclude_terms,
    )
    result = await c.catalog_search.execute(spec)
    hits: list[dict] = list(result["hits"])

    # 关键词完全没命中时给热卖/新品，避免用户看到空回复
    if not hits:
        products = await c.product_repo.list_all()
        pool = []
        for p in products:
            if not p.is_on_sale:
                continue
            if budget is not None and p.retail_price > budget:
                continue
            haystack = p.searchable_text().lower()
            if exclude_terms and any(term.lower() in haystack for term in exclude_terms):
                continue
            pool.append(p)
        # 排序键：热卖 > 新品 > sort_order 越小越靠前（-p.sort_order 实现升序）
        pool.sort(key=lambda p: (p.is_hot, p.is_new, -p.sort_order), reverse=True)
        hits = [{**p.to_card(), "score": 0.0} for p in pool[: spec.top_k]]

    if hits:
        names = "、".join(str(h.get("name") or "") for h in hits[:3])  # 文案里只点名前 3 件
        budget_text = f"（预算 {budget:g} 元内）" if budget else ""
        text = (
            f"根据「{raw_query}」{budget_text}，从商城在售商品里为你挑了 {len(hits)} 件：{names}。"
            "点下方商品卡可以看详情、加入购物车。"
        )
    else:
        text = (
            f"暂时没有找到符合「{raw_query}」的在售商品，"
            "换个说法或放宽预算再试试吧。"
        )
    # recall_strategy 如实回传（embedding_rerank / embedding_only / keyword_2gram），便于排查
    return text, hits, result["recall_strategy"]


def build_app() -> FastAPI:
    """工厂函数：所有路由/中间件/lifespan 都在闭包里，state 只在一次构建内有效。"""
    state: dict = {}  # 轻量「容器注册表」：c / connections / forwarder / catalog_refresher

    def require_internal_token(
        x_internal_token: Optional[str] = Header(default=None, alias="X-Internal-Token"),
    ) -> None:
        """P0-6：所有 HTTP 端点统一内部 token 校验（含异步/任务/订单端点）。

        token 未配置时仅允许回环绑定（lifespan 启动自检保证）；配置后强制校验。
        实现方式是 FastAPI 依赖注入 —— 端点签名里 dependencies=[Depends(...)] 即可生效。
        """
        c = state.get("c")
        expected = c.settings.internal_api_token if c else ""
        if expected and not (
            x_internal_token is not None
            and hmac.compare_digest(x_internal_token.encode("utf-8"), expected.encode("utf-8"))
        ):
            # 401 会让 Java 侧 AgentGateway 抛 IOException → 控制器回 802
            raise HTTPException(status_code=401, detail="内部 token 无效")

    async def _forward_remote_events(c: Container) -> None:
        """把其他进程（worker）广播的事件转发给本进程的 WS/SSE 订阅者。

        Pub/Sub 连接断开后不能直接退出，否则队列模式下 worker 的 token/商品卡
        事件永久到不了 API 进程。这里按指数退避持续重连。
        """
        if c.backplane is None:
            return  # 单进程部署无背板，无需转发
        backoff = 1.0
        while True:
            try:
                async for event in c.backplane.listen():
                    backoff = 1.0
                    c.bus.deliver_local(event)
            except asyncio.CancelledError:
                raise  # 关停时的正常取消，继续上抛让 lifespan 能 await 到
            except Exception as err:  # noqa: BLE001
                logger.warning("事件背板监听中断，%.1fs 后重连：%s", backoff, err)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        """启动/关停钩子：装配容器 → 自检 → 起后台任务；关停时反向清理。"""
        c = await build_container()  # 依赖装配（DB/缓存/LLM/工具/编排器都在这里接线）
        # P0-6 启动自检：未配置内部 token 时只允许回环绑定，拒绝裸奔对外
        if not c.settings.internal_api_token and c.settings.host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(
                "INTERNAL_API_TOKEN 未配置且 HOST 非回环地址：拒绝启动。"
                "请配置 INTERNAL_API_TOKEN，或将 HOST 绑定为 127.0.0.1"
            )
        state["c"] = c
        state["connections"] = ConnectionManager(c.bus, lambda: c.settings.internal_api_token)
        await c.startup()  # 建表/建向量集合/预热等
        if c.backplane is not None:
            # 跨进程事件转发：不开这个任务，worker 产生的流式事件到不了前端
            state["forwarder"] = asyncio.create_task(_forward_remote_events(c))

        # P2-11：商品快照定时热加载——改价/上下架后重跑导出脚本即可生效，无需重启。
        # 快照为空时 reload 保留原目录；向量索引重建仍走管理端手动触发。
        async def _refresh_catalog() -> None:
            while True:
                await asyncio.sleep(c.settings.catalog_refresh_seconds)
                try:
                    before = c.product_repo.version
                    count = c.product_repo.reload()
                    if c.product_repo.version != before and c.index_sync is not None:
                        await c.index_sync.sync()
                        logger.info("商品快照热加载并增量同步向量索引完成：%d 件", count)
                    else:
                        logger.info("商品快照定时热加载完成：%d 件", count)
                except Exception as err:  # noqa: BLE001
                    # 热加载失败不能让循环退出：下一轮还会再试
                    logger.warning("商品快照热加载失败：%s", err)

        # 0 表示关闭定时热加载（测试/离线环境常用）
        if c.settings.catalog_refresh_seconds > 0:
            state["catalog_refresher"] = asyncio.create_task(_refresh_catalog())

        async def _retention_cleanup() -> None:
            while True:
                try:
                    days = c.settings.conversation_retention_days
                    if days > 0 and c.db_engine is not None:
                        from app.infrastructure.persistence.sql.repositories import (
                            SqlConversationStore,
                        )
                        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
                        removed = await SqlConversationStore(c.db_engine).purge_before(cutoff)
                        if any(removed.values()):
                            logger.info("会话保留期清理完成：%s", removed)
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # noqa: BLE001 —— 清理失败不影响服务
                    logger.warning("会话保留期清理失败：%s", err)
                await asyncio.sleep(6 * 3600)

        if c.settings.conversation_retention_days > 0:
            state["retention"] = asyncio.create_task(_retention_cleanup())
        try:
            yield  # 服务运行期
        finally:
            # 关停顺序：先取消后台任务（等它们真正退出），再关容器
            for key in ("forwarder", "catalog_refresher", "retention"):
                task = state.pop(key, None)
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            state.pop("c", None)
            await c.shutdown()

    api = FastAPI(title="leomall 智能导购 Agent", version="0.5.0", lifespan=lifespan)

    def container() -> Container:
        """取容器；未就绪（启动完之前）返回 503，避免半初始化状态下处理请求。"""
        if "c" not in state:
            raise HTTPException(status_code=503, detail="服务尚未就绪")
        return state["c"]

    # CORS 必须在 add_middleware 时确定，所以单独读一次配置（不能等 lifespan）
    settings_origins = build_container_origins()
    api.add_middleware(
        CORSMiddleware,
        allow_origins=settings_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # D4：进程内 HTTP 计数（Prometheus 文本格式直接暴露，不引入额外依赖）。
    # path 用路由模板而不是原始 URL，避免 /commerce/orders/{id} 造成标签基数爆炸。
    http_requests: Counter[tuple[str, str, int]] = Counter()

    @api.middleware("http")
    async def _count_requests(request, call_next):
        try:
            response = await call_next(request)
        except Exception:
            http_requests[(request.method, request.url.path, 500)] += 1
            raise
        route = request.scope.get("route")
        label = getattr(route, "path", request.url.path)
        http_requests[(request.method, label, response.status_code)] += 1
        return response

    @api.get("/metrics")
    async def metrics_endpoint() -> PlainTextResponse:
        """D4：Prometheus 抓取入口（只暴露聚合计数，不含订单/用户数据）。"""
        lines = []
        count = 0
        for (method, path, status), value in sorted(http_requests.items()):
            if count == 0:
                lines.extend([
                    "# HELP leomall_agent_http_requests_total Agent HTTP 请求数",
                    "# TYPE leomall_agent_http_requests_total counter",
                ])
            lines.append(
                f'leomall_agent_http_requests_total{{method="{method}",path="{path}",status="{status}"}} {value}'
            )
            count += 1
        # 运行态 HTTP 聚合（LLM 时延/错误、工具错误、语义缓存、会话状态）先写入快照
        c = state.get("c")
        if c is not None:
            runtime_metrics.set_gauge(
                "leomall_agent_active_sessions",
                getattr(c.orchestrator, "active_session_count", 0),
            )
            if c.task_queue is not None:
                try:
                    runtime_metrics.set_gauge(
                        "leomall_agent_queue_depth", float(await c.task_queue.depth()),
                    )
                except Exception:  # noqa: BLE001
                    pass
        lines.extend(runtime_metrics.render())
        return PlainTextResponse("\n".join(lines) + "\n")

    @api.get("/health")
    async def health() -> dict:
        """P2-11：公开健康检查只暴露存活与依赖状态；
        模型名/目录规模等内部信息移到需鉴权的 /health/detail。"""
        c = container()
        database = "disabled"
        if c.db_engine is not None:
            try:
                # 最轻量的探活：select 1
                async with c.db_engine.connect() as conn:
                    await conn.execute(text("select 1"))
                database = c.db_engine.url.get_backend_name()
            except Exception as err:  # noqa: BLE001
                # 异常原文可能含 DSN / 凭据，只写日志，不回显到 /health
                logger.warning("health check database error: %s", err)
                database = "error"
        redis_state = "disabled"
        if c.cache.enabled:
            redis_state = "ok" if await c.cache.ping() else "error"
        return {"status": "ok", "database": database, "redis": redis_state}

    @api.get("/ready")
    async def ready(response: Response) -> dict:
        """D4：readiness 探针。任一依赖不可用返回 503；liveness 仍看 /health。"""
        c = container()
        checks: dict[str, str] = {}
        healthy = True
        if c.db_engine is not None:
            try:
                async with c.db_engine.connect() as conn:
                    await conn.execute(text("select 1"))
                checks["database"] = c.db_engine.url.get_backend_name()
            except Exception as err:  # noqa: BLE001
                logger.warning("readiness database error: %s", err)
                checks["database"] = "error"
                healthy = False
        else:
            checks["database"] = "disabled"
        if c.cache.enabled:
            redis_ok = await c.cache.ping()
            checks["redis"] = "ok" if redis_ok else "error"
            healthy = healthy and redis_ok
        else:
            checks["redis"] = "disabled"
        qdrant_ok = await c.vector_index.ping()
        checks["qdrant"] = "ok" if qdrant_ok else "error"
        healthy = healthy and qdrant_ok
        response.status_code = 200 if healthy else 503
        return {"status": "ok" if healthy else "degraded", **checks}

    def require_trade_enabled() -> None:
        """D3：演示交易域默认下线（ENABLE_TRADE_TOOLS=0），端点直接 404。"""
        if not container().settings.enable_trade_tools:
            raise HTTPException(status_code=404, detail="演示交易域已下线")

    @api.get("/health/detail", dependencies=[Depends(require_internal_token)])
    async def health_detail() -> dict:
        """P2-11：内部运维详情，需内部 token。"""
        c = container()
        return {
            "status": "ok",
            "model": c.settings.llm_model,
            "semantic_cache": c.semantic_cache.enabled,
            "queue": "enabled" if c.task_queue is not None else "disabled",
            "queue_depth": await c.task_queue.depth() if c.task_queue is not None else 0,
            "catalog_source": "leomall_snapshot",   # 商品目录来自离线快照，不是直连主库
            "catalog_count": c.product_repo.count,
            "catalog_refresh_seconds": c.settings.catalog_refresh_seconds,
            "local_fallback": c.settings.local_fallback,
        }

    @api.post("/admin/index/rebuild", dependencies=[Depends(require_internal_token)])
    async def rebuild_index() -> dict:
        """手动重建/同步向量索引（后台导出新快照后也可等定时热加载自动同步）。"""
        c = container()
        if c.index_sync is None:
            raise HTTPException(status_code=503, detail="当前为本地降级模式，未启用向量索引")
        ok = await c.index_sync.sync()
        if not ok:
            raise HTTPException(status_code=503, detail="向量索引同步失败，请检查快照与 embedding 服务")
        return {"status": "ok", "catalog_count": c.product_repo.count}

    @api.post("/commerce/intents", response_model=SubmitIntentResponse,
              dependencies=[Depends(require_internal_token)])
    async def submit_intent(body: SubmitIntentRequest) -> SubmitIntentResponse:
        """同步意图处理（Java 侧 /commerce/intents 走这里）。"""
        c = container()

        # 内部服务鉴权由 require_internal_token 统一处理（P0-6）。
        # buyer_id 由 BFF 从登录态注入，前端无法伪造。
        # 没带 session_id 时兜底生成一个（直连调试时常见）
        session_id = body.shopping_session_id or f"session-{uuid.uuid4().hex[:8]}"

        # 无 LLM 密钥（或显式 LOCAL_FALLBACK=1）时走确定性推荐，保证链路可用
        if c.settings.local_fallback:
            fp = _intent_fingerprint(session_id, body.raw_query)
            hit, cached = await _sync_idem_begin(fp)
            if hit:
                logger.info("本地降级同步幂等命中：session=%s", session_id)
                return SubmitIntentResponse(**cached)
            try:
                final_text, hits, strategy = await _local_recommend(
                    c, body.raw_query, buyer_id=body.buyer_id,
                )
                response = SubmitIntentResponse(
                    shopping_session_id=session_id,
                    final_text=final_text,
                    recommendations=_to_recommendations(hits),
                    model="local-fallback",  # 前端/后台据此识别「降级模式」
                    degraded=True,
                    recall_strategy=strategy,
                    stop_reason="degraded",
                )
                await _sync_idem_finish(fp, response.model_dump())
                return response
            except BaseException:
                await _sync_idem_finish(fp, None)
                raise

        # 组装编排层入参（application 层不认识 HTTP DTO，只认识 SubmitIntentInput）
        intent = SubmitIntentInput(
            shopping_session_id=session_id,
            buyer_id=body.buyer_id,
            locale=body.locale,
            currency=body.currency,
            raw_query=body.raw_query,
        )
        if c.task_queue is None:
            # ---- 无队列：同步直跑 ----
            # P3-10：同步直跑也要幂等——重复提交不再重复执行（含写操作）
            fp = _intent_fingerprint(session_id, body.raw_query)
            hit, cached = await _sync_idem_begin(fp)
            if hit:
                logger.info("同步幂等命中，复用已完成结果：session=%s", session_id)
                # cached 是 model_dump 的字典，直接展开成 DTO
                return SubmitIntentResponse(**cached)
            try:
                # 跑 Agent 并收集本轮商品卡 / 知识证据事件
                collected = await _collect_hits(
                    c, session_id, c.orchestrator.handle_intent(intent),
                )
                final_text, hits, ok, error_code, explicit = collected
                if not ok:
                    # 失败结果绝不缓存，也不伪装成成功 200；交给 BFF 统一 802 兜底
                    logger.warning("同步意图执行失败：session=%s code=%s", session_id, error_code)
                    raise HTTPException(status_code=503, detail=PUBLIC_ERROR_TEXT)
                response = SubmitIntentResponse(
                    shopping_session_id=session_id,
                    final_text=final_text,
                    recommendations=_to_recommendations(hits, preserve_order=explicit),
                    model=c.settings.llm_model,
                    degraded=False,
                    evidence=collected.evidence,
                    stop_reason=collected.stop_reason,
                )
                # 只有成功才写缓存；失败交给 finally 分支释放登记
                await _sync_idem_finish(fp, response.model_dump())
                return response
            except BaseException:
                # BaseException 含 CancelledError：任务被取消也要释放 pending，否则同一句永远 409
                await _sync_idem_finish(fp, None)
                raise

        # ---- 有队列：入队 + 等结果（worker 在别的进程消费）----
        task_id = await _enqueue(c, intent)
        collected = await _await_result(c, task_id, session_id)
        final_text, hits, ok, error_code, explicit = collected
        if not ok:
            logger.warning("队列意图执行失败：session=%s task=%s code=%s", session_id, task_id, error_code)
            raise HTTPException(status_code=503, detail=PUBLIC_ERROR_TEXT)
        return SubmitIntentResponse(
            shopping_session_id=session_id,
            final_text=final_text,
            recommendations=_to_recommendations(hits, preserve_order=explicit),
            model=c.settings.llm_model,
            degraded=False,
            evidence=collected.evidence,
            stop_reason=collected.stop_reason,
        )

    @api.post("/commerce/intents/stream", dependencies=[Depends(require_internal_token)])
    async def submit_intent_stream(body: SubmitIntentRequest):
        """SSE 流式意图处理（2026-11-25）：delta 逐 token 推送，final 一次性给全量结果。

        事件协议（BFF 原样透传 delta / final）：
            event: delta  data: {"token": "..."}
            event: final  data: SubmitIntentResponse 全量 JSON（含 recommendations）
            event: error  data: {"message": "..."}

        幂等说明：流式路径不做同步幂等缓存（重放流复杂度高），
        滥用防护由 BFF 的每用户限流/配额/并发守卫承担。

        三个要点（对应下方三段代码）：
          1) token 靠事件总线旁路拿：编排层把模型 delta 发到 TradeEventBus，
             端点订阅同一 session_id 再转 SSE；
          2) 商品卡靠收集 tool.result：不让模型在文本里吐 JSON；
          3) 异常不炸连接：except 里 yield 一个 error 事件，然后正常收尾。
        """
        c = container()
        session_id = body.shopping_session_id or f"session-{uuid.uuid4().hex[:8]}"

        def sse(event: str, data: dict) -> str:
            """拼一帧 SSE 文本。ensure_ascii=False 保证中文原样输出（token 里有大量中文）。"""
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        async def event_stream():
            """生成器：StreamingResponse 会逐块把这个 yield 出去。"""
            if c.settings.local_fallback:
                # 本地降级：没有 LLM 就没有 token 流，直接给一次 final（Java/H5 仍按同一协议解析）
                final_text, hits, strategy = await _local_recommend(
                    c, body.raw_query, buyer_id=body.buyer_id,
                )
                resp = SubmitIntentResponse(
                    shopping_session_id=session_id,
                    final_text=final_text,
                    recommendations=_to_recommendations(hits),
                    model="local-fallback",
                    degraded=True,
                    recall_strategy=strategy,
                    stop_reason="degraded",
                )
                yield sse("final", resp.model_dump())
                return

            intent = SubmitIntentInput(
                shopping_session_id=session_id,
                buyer_id=body.buyer_id,
                locale=body.locale,
                currency=body.currency,
                raw_query=body.raw_query,
            )

            # 1) 先订阅再入队/起任务：反过来会漏掉早期事件（worker 可能立刻开跑）
            queue = c.bus.subscribe(session_id)
            task: Optional[asyncio.Task] = None
            state: dict = {"selected": [], "raw": [], "evidence": []}
            token_buf: list[str] = []
            token_chars = 0

            def flush_tokens() -> Optional[str]:
                nonlocal token_chars
                if not token_buf:
                    return None
                text = "".join(token_buf)
                token_buf.clear()
                token_chars = 0
                return sse("delta", {"token": text})

            def drain_event(event) -> Optional[str]:
                """处理一个总线事件：token.delta 聚合后转 SSE；reset 透传；tool.result 收商品卡。"""
                nonlocal token_chars
                etype = getattr(event, "type", "")
                payload = event.payload if hasattr(event, "payload") else None
                if etype == "token.delta" and isinstance(payload, dict):
                    token = str(payload.get("token") or "")
                    if not token:
                        return None
                    token_buf.append(token)
                    token_chars += len(token)
                    # 按 64 字符批量发送；时间维度靠 50ms 的队列等待超时 flush 兜底
                    if token_chars >= 64:
                        return flush_tokens()
                    return None
                if etype == "stream.reset" and isinstance(payload, dict):
                    # 上游重试：丢弃尚未发出的旧片段，通知前端清空已累积文本
                    token_buf.clear()
                    token_chars = 0
                    return sse("reset", {"attempt": payload.get("attempt", 1)})
                if etype == "tool.result" and isinstance(payload, dict):
                    selected, raw = extract_hits_from_events([event])
                    if selected:
                        state["selected"] = selected
                    if raw:
                        state["raw"].extend(raw)
                    if payload.get("tool") == "category_insight_tool":
                        items = payload.get("evidence")
                        if isinstance(items, list):
                            state["evidence"].extend(item for item in items if isinstance(item, dict))
                return None

            def build_final(
                text: str, hits: list[dict], explicit: bool, degraded: bool = False,
                evidence: Optional[list[dict]] = None, stop_reason: str = "",
            ) -> str:
                resp = SubmitIntentResponse(
                    shopping_session_id=session_id,
                    final_text=text,
                    recommendations=_to_recommendations(hits, preserve_order=explicit),
                    model=c.settings.llm_model,
                    degraded=degraded,
                    evidence=[item for item in (evidence or []) if isinstance(item, dict)],
                    stop_reason=stop_reason,
                )
                return sse("final", resp.model_dump())

            try:
                if c.task_queue is not None:
                    # 队列模式：入队后继续消费本会话事件（worker 经 Redis 背板转发），
                    # 既有 token.delta 流式，也能通过 final.result / 状态拿到商品卡
                    task_id = await _enqueue(c, intent)
                    deadline = time.monotonic() + c.settings.queue_wait_seconds
                    final_payload: Optional[dict] = None
                    while time.monotonic() < deadline:
                        # 有未发 token 时用 50ms 窗口 flush 一次，否则 250ms 轮询任务状态
                        idle_timeout = 0.05 if token_buf else 0.25
                        try:
                            event = await asyncio.wait_for(queue.get(), timeout=idle_timeout)
                        except asyncio.TimeoutError:
                            out = flush_tokens()
                            if out:
                                yield out
                            status = await c.task_queue.get_status(task_id)
                            if status is not None and status.state == "done":
                                final_payload = {
                                    "text": status.final_text,
                                    "hits": list(status.hits),
                                    "explicit_cards": status.explicit_cards,
                                    "evidence": list(status.evidence),
                                    "stop_reason": status.stop_reason,
                                }
                                break
                            if status is not None and status.state == "failed":
                                yield sse("error", {"message": PUBLIC_ERROR_TEXT})
                                return
                            continue
                        if event.type == "final.result" and isinstance(event.payload, dict):
                            final_payload = event.payload
                            break
                        out = drain_event(event)
                        if out:
                            yield out
                    if final_payload is None:
                        logger.warning("队列流式等待超时：session=%s task=%s", session_id, task_id)
                        yield sse("error", {"message": PUBLIC_ERROR_TEXT})
                        return
                    out = flush_tokens()
                    if out:
                        yield out
                    payload_hits = final_payload.get("hits")
                    hits = payload_hits if isinstance(payload_hits, list) and payload_hits else (
                        state["selected"] or state["raw"]
                    )
                    explicit = bool(final_payload.get("explicit_cards") or state["selected"])
                    payload_evidence = final_payload.get("evidence")
                    yield build_final(
                        str(final_payload.get("text") or ""), hits, explicit,
                        bool(final_payload.get("degraded", False)),
                        evidence=payload_evidence if isinstance(payload_evidence, list) else list(state.get("evidence") or []),
                        stop_reason=str(final_payload.get("stop_reason") or "answered"),
                    )
                    return

                # 单进程直跑：先起任务，边跑边推 token
                task = asyncio.create_task(c.orchestrator.handle_intent(intent))
                while not task.done():
                    idle_timeout = 0.05 if token_buf else 0.25
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=idle_timeout)
                    except asyncio.TimeoutError:
                        out = flush_tokens()
                        if out:
                            yield out
                        continue
                    out = drain_event(event)
                    if out:
                        yield out
                # 任务结束后把队列里剩余事件排空（避免最后几个 token 丢掉）
                while not queue.empty():
                    out = drain_event(queue.get_nowait())
                    if out:
                        yield out
                out = flush_tokens()
                if out:
                    yield out
                result = await task
                if not getattr(result, "ok", True):
                    yield sse("error", {"message": PUBLIC_ERROR_TEXT})
                    return
                result_hits = list(getattr(result, "hits", ()) or ())
                hits = result_hits or state["selected"] or state["raw"]
                explicit = bool(getattr(result, "explicit_cards", False) or state["selected"])
                yield build_final(
                    result.final_text, hits, explicit,
                    bool(getattr(result, "degraded", False)),
                    evidence=list(getattr(result, "evidence", ()) or ()),
                    stop_reason=str(getattr(result, "stop_reason", "") or "answered"),
                )
            except Exception:  # noqa: BLE001 —— 流内异常只发脱敏 error 事件，连接正常收尾
                logger.exception("流式意图处理失败：session=%s", session_id)
                yield sse("error", {"message": PUBLIC_ERROR_TEXT})
            finally:
                # 无论正常/异常/客户端断开，都要退订并取消未完成的 Agent 任务
                c.bus.unsubscribe(session_id, queue)
                if task is not None and not task.done():
                    task.cancel()

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            # X-Accel-Buffering: no —— 关键头，让 nginx 不缓冲 SSE（否则 token 会被攒成一坨）
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @api.post("/commerce/intents/async", dependencies=[Depends(require_internal_token)])
    async def submit_intent_async(body: SubmitIntentRequest) -> dict:
        """异步提交：立刻返回 task_id，调用方自行轮询 /commerce/tasks/{task_id}。"""
        c = container()
        session_id = body.shopping_session_id or f"session-{uuid.uuid4().hex[:8]}"
        intent = SubmitIntentInput(
            shopping_session_id=session_id,
            buyer_id=body.buyer_id,
            locale=body.locale,
            currency=body.currency,
            raw_query=body.raw_query,
        )
        if c.task_queue is None:
            raise HTTPException(status_code=503, detail="队列未启用，请使用 /commerce/intents")
        task_id = await _enqueue(c, intent)
        return {"shopping_session_id": session_id, "task_id": task_id, "state": "queued"}

    @api.get("/commerce/tasks/{task_id}", dependencies=[Depends(require_internal_token)])
    async def get_task(task_id: str) -> dict:
        """查任务状态：queue_position 用于给用户「前面还有几个」的提示。"""
        c = container()
        if c.task_queue is None:
            raise HTTPException(status_code=503, detail="队列未启用")
        status = await c.task_queue.get_status(task_id)
        if status is None:
            raise HTTPException(status_code=404, detail=f"任务不存在或已过期：{task_id}")
        return {
            "task_id": status.task_id,
            "state": status.state,
            "final_text": status.final_text,
            "error": status.error,
            "queue_position": status.queue_position,
        }

    @api.websocket("/commerce/events")
    async def commerce_events(websocket: WebSocket) -> None:
        """WS 事件流：委托给 ConnectionManager（它负责 token 校验与 per-session 分发）。"""
        await state["connections"].serve(websocket)

    @api.get("/commerce/orders/{order_id}", dependencies=[Depends(require_internal_token), Depends(require_trade_enabled)])
    async def get_order(order_id: str, buyer_id: str) -> dict:
        # P0-6：必须携带买家身份并校验归属，杜绝任意订单读取
        try:
            return await container().query_order.execute(order_id, buyer_id=buyer_id)
        except ValueError as err:
            raise HTTPException(status_code=404, detail=str(err)) from err

    @api.post("/commerce/orders/{order_id}/cancel", dependencies=[Depends(require_internal_token), Depends(require_trade_enabled)])
    async def cancel_order_endpoint(order_id: str, body: CancelOrderRequest, buyer_id: str) -> dict:
        # P0-6：必须携带买家身份并校验归属，杜绝任意订单取消
        try:
            return await container().cancel_order.execute(order_id, body.reason, buyer_id=buyer_id)
        except ValueError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err

    return api


async def _queue_priority(c: Container, session_id: str) -> int:
    """按对话轮数定队列优先级（0 = 正常，1 = 大请求）。

    长会话上下文大、单次耗时长，分到低优先流，避免堵住新会话。
    轮数计数存 Redis（计数不原子，但优先级本身是启发式，差一两次无影响）；
    Redis 不可用或开关关闭时一律返回 0，退化为单队列。
    """
    if not c.settings.queue_priority_enabled or not c.cache.enabled:
        return 0
    key = f"leomall:turns:{session_id}"
    try:
        current = int(await c.cache.get_raw(key) or 0) + 1  # 先读后写，非原子
        await c.cache.set_json(key, current, _TURN_COUNTER_TTL_SECONDS)
    except Exception:  # noqa: BLE001 —— 计数失败不能影响入队
        return 0
    return 1 if current >= c.settings.queue_large_request_turns else 0


async def _enqueue(c: Container, intent: SubmitIntentInput) -> str:
    """入队并做幂等保护。

    队列是 at-least-once，且买家/前端可能重复提交。用「会话 + 问句」指纹做幂等键，
    命中说明短时间内已提交过同样内容，直接复用原 task_id，不再入队一次。
    这一步对写操作（下单）尤其关键：重复消费等于重复下单。
    """
    fingerprint = _intent_fingerprint(intent.shopping_session_id, intent.raw_query)
    idem_key = idempotency_key(fingerprint)
    task_id = f"task-{uuid.uuid4().hex[:12]}"

    # SETNX：抢到才入队；抢不到说明重复（或别人正在抢），读回已有 task_id 复用
    acquired = await c.cache.set_if_absent(idem_key, task_id, _IDEMPOTENCY_TTL_SECONDS)
    if not acquired:
        previous = await c.cache.get_raw(idem_key)
        if previous:
            logger.info("幂等命中，复用已有任务：%s", previous)
            return previous

    try:
        await c.task_queue.enqueue(  # type: ignore[union-attr]
            IntentTask(
                task_id=task_id,
                shopping_session_id=intent.shopping_session_id,
                buyer_id=intent.buyer_id,
                locale=intent.locale,
                currency=intent.currency,
                raw_query=intent.raw_query,
                priority=await _queue_priority(c, intent.shopping_session_id),
            ),
        )
        await c.task_queue.set_status(TaskStatus(task_id=task_id, state="queued"))  # type: ignore[union-attr]
    except BaseException:
        # 入队失败也必须释放幂等键，否则同一句话在 TTL 内重试只会拿回不存在的 task_id
        if acquired:
            with contextlib.suppress(Exception):
                await c.cache.delete(idem_key)
        raise
    c.bus.publish(intent.shopping_session_id, "task.queued", {"task_id": task_id})
    return task_id


async def _await_result(
    c: Container, task_id: str, session_id: str,
) -> _Collected | tuple[str, list[dict], bool, str, bool]:
    """等 worker 跑完，返回 _Collected（可按 5 元组解包）。

    优先等 final.result 事件（实时，带 hits）：携带 evidence / stop_reason；
    同时定期查任务状态兜底——worker 崩溃或任务进死信时事件永远不会来，
    只靠等事件会把请求挂死。
    """
    queue = c.bus.subscribe(session_id)
    deadline = time.monotonic() + c.settings.queue_wait_seconds  # 总等待上限
    try:
        while time.monotonic() < deadline:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=2.0)
            except asyncio.TimeoutError:
                status = await c.task_queue.get_status(task_id)  # type: ignore[union-attr]
                if status is not None and status.state == "done":
                    return _Collected(
                        status.final_text, list(status.hits), True, "", status.explicit_cards,
                        list(status.evidence), status.stop_reason or "answered",
                    )
                if status is not None and status.state == "failed":
                    return _Collected(
                        PUBLIC_ERROR_TEXT, [], False, status.error or "failed", False,
                        [], "error",
                    )
                continue
            if event.type == "final.result":
                payload = event.payload if isinstance(event.payload, dict) else {}
                hits = payload.get("hits")
                evidence = payload.get("evidence")
                return _Collected(
                    str(payload.get("text", "")),
                    [hit for hit in hits if isinstance(hit, dict)] if isinstance(hits, list) else [],
                    True,
                    "",
                    bool(payload.get("explicit_cards", False)),
                    [item for item in evidence if isinstance(item, dict)] if isinstance(evidence, list) else [],
                    str(payload.get("stop_reason") or "answered"),
                )
            # task.queued / token.delta / error(retrying) 等事件继续等 final.result
        return _Collected(PUBLIC_ERROR_TEXT, [], False, "timeout", False, [], "error")
    finally:
        c.bus.unsubscribe(session_id, queue)


def build_container_origins() -> list[str]:
    """CORS 需要在 app 构造期就确定，此处单独读一次配置。"""
    from app.infrastructure.settings import load_settings

    return load_settings().cors_origins


# 模块级 app：uvicorn / gunicorn 直接按 "app.presentation.server:app" 导入
app = build_app()


if __name__ == "__main__":
    import uvicorn

    from app.infrastructure.settings import load_settings

    # 本地直接跑：uv run python -m app.presentation.server
    _s = load_settings()
    uvicorn.run(app, host=_s.host, port=_s.port)
