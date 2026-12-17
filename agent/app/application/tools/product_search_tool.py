# -*- coding: utf-8 -*-
"""product_search_tool（leomall 版）

商品检索工具：结构化检索入参 → CatalogSearchUseCase → leomall 商品卡 JSON。
MainAgent 单干与 SearchAgent 派发两条路径共用同一工具实例。

2026-12-17 增量（对标 KamaAgenticRAG 的封闭取值与结构化跨轮状态）：
    1. 参数封闭取值校验：类目 id / 类目名必须存在于目录快照，非法值返回带合法取值列表的
       `[error]` 让模型自纠（不再是静默不命中、看起来像"没货"的假空结果）；
    2. 价格护栏：单值必须落在 (0, 1000000] 元，下限不能大于上限；
    3. 会话级约束继承：模型没传的槽位（类目 / 预算 / 新品热卖）从 ShoppingCaseStore 补全，
       买家上一轮确认过的约束不依赖模型记性。

注意：本模块不能用 `from __future__ import annotations`——
AgentScope 用 pydantic 从函数签名动态生成 JSON schema，字符串化注解会解析失败。

【在全链路里的关键作用】
    本工具除了给模型返回文本，还会把命中结果发布成 `tool.result` 事件：
        server.py 的 SSE 端点正是从这个事件里捞 hits，组装成商品卡。
    也就是说 —— 商品卡是「旁路拿到」的，不是让模型在回复里吐 JSON。
"""
import json
import logging
import uuid
from typing import Optional

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

from app.application.agents.recommendation_registry import RecommendationRegistry
from app.application.usecases.catalog_search import CatalogSearchUseCase
from app.domain.buyer.preference import PreferenceStore, dislike_keywords
from app.domain.catalog.product_search_spec import ProductSearchSpec
from app.domain.catalog.shopping_case import ShoppingCaseStore
from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus

logger = logging.getLogger(__name__)

_MAX_PRICE_MAJOR = 1_000_000.0
_MAX_OPTION_ITEMS = 20


def _error_chunk(message: str) -> ToolChunk:
    return ToolChunk(
        content=[TextBlock(type="text", text=message)],
        state=ToolResultState.ERROR,
    )


def _format_categories(categories: dict[int, str]) -> str:
    ordered = sorted(categories.items(), key=lambda pair: pair[0])
    shown = "、".join(f"{cid}={name}" for cid, name in ordered[:_MAX_OPTION_ITEMS])
    if len(ordered) > _MAX_OPTION_ITEMS:
        shown += f" 等共 {len(ordered)} 个"
    return shown


async def _dislike_exclude_terms(preference_store: Optional[PreferenceStore], buyer_id: str) -> tuple[str, ...]:
    """读取买家长期偏好里的 dislike，转成检索期硬过滤关键词。"""
    if preference_store is None or not buyer_id:
        return ()
    try:
        preferences = await preference_store.list_by_buyer(buyer_id)
    except Exception as err:  # noqa: BLE001 —— 偏好读取失败不能阻塞检索
        logger.warning("读取买家偏好失败，跳过忌口过滤：%s", err)
        return ()
    terms: list[str] = []
    for preference in preferences:
        if preference.kind != "dislike":
            continue
        terms.extend(dislike_keywords(preference.statement))
    return tuple(dict.fromkeys(terms))


def build_product_search_tool(
    usecase: CatalogSearchUseCase,
    bus: TradeEventBus,
    preference_store: Optional[PreferenceStore] = None,
    registry: Optional[RecommendationRegistry] = None,
    case_store: Optional[ShoppingCaseStore] = None,
):
    """闭包工厂：把 usecase、事件总线、偏好、候选登记表与会话约束表绑进工具函数。"""

    async def product_search_tool(
        normalized_query: str,
        category: Optional[str] = None,
        category_id: Optional[int] = None,
        top_k: int | str = 4,
        price_max_major: float | str | None = None,
        price_min_major: float | str | None = None,
        is_new: bool = False,
        is_hot: bool = False,
    ) -> ToolChunk:
        """检索商城在售商品（embedding + rerank 二阶段召回），返回 Top-K 真实商品卡 JSON。
        商品卡含 goods_id（对应 leomall_goods.id）、name、brief、pic_url、retail_price（元）、
        counter_price、category_name、brand_name；价格口径恒为人民币元，不涉及运费与关税。
        BFF 会用 goods_id 去 leomall 校验上架状态后才展示给用户。

        Args:
            normalized_query (`str`):
                标准化检索词，保留品类词与关键属性词（如"纯棉 四件套 送礼 200元内"）。
            category (`str | None`):
                类目名称槽位，可选，必须取自商品卡 category_name，如"户外照明"、"家纺"，用于加权召回。
            category_id (`int | None`):
                leomall 类目 ID，可选；传入后作为硬约束，只返回该类目商品。
            top_k (`int`):
                返回候选数量，默认 4，上限 4（超出会被截断）。
            price_max_major (`float | None`):
                价格上限（人民币元）。买家有预算硬约束时必传，由检索链路结构化过滤。
            price_min_major (`float | None`):
                价格下限（人民币元），可选。
            is_new (`bool`):
                只要新品，默认 False。
            is_hot (`bool`):
                只要人气推荐商品，默认 False。
        """
        # ---------- 1) 参数强转与钳制 ----------
        # 模型有时会把数字参数当字符串传，这里统一强转后再进检索链路。
        if isinstance(top_k, str):
            try:
                top_k = int(top_k)
            except ValueError:
                # 参数非法时不要抛异常（会打断 Agent 循环），返回 ERROR ToolChunk 让模型自己纠正
                return _error_chunk(f"[error] top_k 非法：{top_k}")
        # 产品决策 2026-11-25：推荐上限 4，模型传更大值也截断（第 1 道钳制）
        top_k = max(1, min(int(top_k), 4))
        if isinstance(price_max_major, str):
            try:
                price_max_major = float(price_max_major)
            except ValueError:
                return _error_chunk(f"[error] price_max_major 非法：{price_max_major}")
        if isinstance(price_min_major, str):
            try:
                price_min_major = float(price_min_major)
            except ValueError:
                return _error_chunk(f"[error] price_min_major 非法：{price_min_major}")
        if isinstance(category_id, str):
            try:
                category_id = int(category_id)
            except ValueError:
                return _error_chunk(
                    f"[error] category_id 非法：{category_id}；必须是整数类目 ID",
                )

        # 会话号从 ContextVar 取（orchestrator 在 handle_intent 开头 set 过），工具无需入参
        snapshot = ShoppingContext.current()
        session_id = snapshot.shopping_session_id if snapshot else "anonymous"
        buyer_id = snapshot.buyer_id if snapshot else ""

        # ---------- 1.5) 会话级约束继承（模型没传的槽位从 ShoppingCase 补全）----------
        # 买家上一轮确认过的预算/类目/新品热卖，即使模型忘了带，检索仍按约束过滤。
        inherited: list[str] = []
        if case_store is not None:
            case = case_store.get(session_id)
            if case is not None:
                if category_id is None and not category and case.category_id is not None:
                    category_id = case.category_id
                    category = case.category_name
                    inherited.append("category")
                if (
                    price_max_major is None
                    and case.budget is not None
                    and case.budget.max is not None
                ):
                    price_max_major = case.budget.max
                    inherited.append("price_max_major")
                if (
                    price_min_major is None
                    and case.budget is not None
                    and case.budget.min is not None
                ):
                    price_min_major = case.budget.min
                    inherited.append("price_min_major")
                if is_new is False and case.is_new:
                    is_new = True
                    inherited.append("is_new")
                if is_hot is False and case.is_hot:
                    is_hot = True
                    inherited.append("is_hot")

        # ---------- 1.6) 封闭取值 / 数值护栏 ----------
        categories: dict[int, str] = {}
        try:
            categories = await usecase.list_categories()
        except Exception as err:  # noqa: BLE001 —— 目录读取失败不因校验阻断检索
            logger.warning("读取类目列表失败，跳过类目封闭校验：%s", err)

        for field_name, value in (
            ("price_max_major", price_max_major),
            ("price_min_major", price_min_major),
        ):
            if value is not None and (value <= 0 or value > _MAX_PRICE_MAJOR):
                return _error_chunk(
                    f"[error] {field_name} 超出合理范围（0, {_MAX_PRICE_MAJOR:g}] 元：{value:g}；"
                    "单位是人民币元，请确认没有多写零。",
                )
        if (
            price_min_major is not None
            and price_max_major is not None
            and price_min_major > price_max_major
        ):
            return _error_chunk(
                f"[error] price_min_major 不能大于 price_max_major"
                f"（下限 {price_min_major:g} 元 > 上限 {price_max_major:g} 元）。",
            )

        if categories:
            if category_id is not None and category_id not in categories:
                return _error_chunk(
                    f"[error] category_id={category_id} 不存在；"
                    f"可选类目（id=名称）：{_format_categories(categories)}",
                )
            if category is not None:
                cat_text = str(category).strip()
                names = set(categories.values())
                if cat_text not in names:
                    matches = sorted(
                        (n for n in names if cat_text and (cat_text in n or n in cat_text)),
                        key=len,
                        reverse=True,
                    )
                    if matches and (len(matches) == 1 or len(matches[0]) > len(matches[1])):
                        category = matches[0]
                    else:
                        return _error_chunk(
                            f"[error] category 非法：{category}；请从商品卡的 category_name 中选择，"
                            f"可选类目：{'、'.join(sorted(names)[:_MAX_OPTION_ITEMS])}",
                        )
                else:
                    category = cat_text

        call_id = uuid.uuid4().hex[:12]
        args = {
            "normalized_query": normalized_query,
            "category": category,
            "category_id": category_id,
            "top_k": top_k,
            "price_max_major": price_max_major,
            "price_min_major": price_min_major,
            "is_new": is_new,
            "is_hot": is_hot,
        }
        # ---------- 2) 广播「工具开始调用」 ----------
        # 前端/后台可用它展示过程（“正在检索商品…”），也便于 trace 回放
        invoke_payload = {"tool": "product_search_tool", "args": args}
        if inherited:
            invoke_payload["inherited_from_case"] = inherited
        bus.publish(session_id, "tool.invoke", invoke_payload)
        try:
            # ---------- 3) 调用检索用例 ----------
            # is_new/is_hot 用 `or None`：False 语义是「不限制」，而不是「只要非新品」
            exclude_terms = await _dislike_exclude_terms(preference_store, buyer_id)
            spec = ProductSearchSpec(
                normalized_query=normalized_query,
                category=category,
                category_id=category_id,
                top_k=top_k,
                price_max_major=price_max_major,
                price_min_major=price_min_major,
                is_new=is_new or None,
                is_hot=is_hot or None,
                exclude_terms=exclude_terms,
            )
            result = await usecase.execute(spec)
        except ValueError as err:
            # 检索参数非法（如 query 为空）：也发一条 tool.result（带 error），保证订阅方不会漏等
            bus.publish(
                session_id,
                "tool.result",
                {"tool": "product_search_tool", "call_id": call_id, "error": str(err)},
            )
            return _error_chunk(f"[error] {err}")
        # ---------- 4) 登记本轮候选 + 广播「工具结果」 ----------
        # hits 会被 server.py 的 SSE 循环收集为「原始候选」；最终商品卡以
        # recommend_products_tool 提交的 selected 为准。
        if registry is not None:
            registry.record(session_id, result["hits"])
        bus.publish(
            session_id,
            "tool.result",
            {
                "tool": "product_search_tool",
                "call_id": call_id,
                "hit_count": len(result["hits"]),
                "recall_strategy": result["recall_strategy"],
                "hits": result["hits"],
            },
        )
        # ---------- 5) 给模型看结果 ----------
        # 模型只读这段 JSON 文本（用来组织话术），不负责拼商品卡结构
        return ToolChunk(
            content=[TextBlock(type="text", text=json.dumps(result, ensure_ascii=False))],
            state=ToolResultState.SUCCESS,
        )

    return product_search_tool