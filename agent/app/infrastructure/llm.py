# -*- coding: utf-8 -*-
"""llm

统一创建 AgentScope 2.0 大模型对象。全项目只从这里拿 model，
主 / 子 Agent 各自持有独立实例。

2.0 的模型接入方式：OpenAICredential（携带 api_key + base_url，天然支持
OpenAI 兼容网关）→ OpenAIChatModel(credential=..., model=...)。

四期在此加两层框架不覆盖的东西：
    1. 配额闸门：闸门必须持有到「流耗尽」。流式调用返回的是异步生成器，
       若在 `async with slot()` 内直接 return，名额会在数据还没读完时释放，
       限流等于没做；
    2. 限流回退：实测网关配额池紧张时主模型单发也会 429，退避重试用尽后换用
       备用模型，并发 model.fallback 事件如实告知，不静默降级。

【在全链路里的位置】
    main_agent.build() 调 create_chat_model → 得到的模型对象负责真正向上游发请求。
    orchestrator._consume_reply 里收到的 TextBlockDeltaEvent 就是这里的流式分片。
"""
from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any, AsyncGenerator, Optional

from agentscope.credential import OpenAICredential
from agentscope.message import Msg
from agentscope.model import ChatResponse, OpenAIChatModel
from agentscope.tool import ToolChoice

from app.infrastructure.budget import (
    BudgetExhausted,
    current_tier,
    get_budget,
    minimal_mode_hint,
    resolve_model,
)
from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus
from app.infrastructure.metrics import metrics
from app.infrastructure.settings import Settings
from app.infrastructure.throttle import GatewayThrottle
from app.infrastructure.transient import is_transient_error

logger = logging.getLogger(__name__)


class ThrottledChatModel(OpenAIChatModel):
    """带配额闸门、退避重试与限流回退的 OpenAIChatModel。

    继承而不是包装，是为了保持 AgentScope 对 model 的调用契约（__call__ 签名）不变。
    """

    def __init__(
        self,
        *,
        throttle: GatewayThrottle,
        fallback: Optional[OpenAIChatModel] = None,
        lite: Optional[OpenAIChatModel] = None,
        max_transient_retries: int = 2,
        retry_base_seconds: float = 6.0,
        bus: Optional[TradeEventBus] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._throttle = throttle                  # 全局并发/最小间隔闸门
        self._fallback = fallback                  # 备用模型（配额紧张/重试耗尽时切换）
        self._lite = lite                          # 预算 lite/minimal 档使用的轻量模型
        self._max_transient_retries = max_transient_retries
        self._retry_base_seconds = retry_base_seconds
        self._bus = bus                            # 用于发 model.fallback 事件

    async def __call__(  # type: ignore[override]
        self,
        messages: list[Msg],
        tools: Optional[list[dict]] = None,
        tool_choice: Optional[ToolChoice] = None,
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """一次模型调用：先拿闸门名额，再决定是「一次性返回」还是「流式移交」。

        关键点：流式时不能在这里释放闸门，否则 return 时流还没被消费完，
        名额提前释放 = 限流失效。所以把 slot 交给包装生成器，读完再释放。
        """
        # 手动进出上下文而非 async with：流式分支要把名额移交给包装生成器
        slot = self._throttle.slot()
        await slot.__aenter__()
        try:
            result = await self._call_with_fallback(messages, tools, tool_choice, **kwargs)
        except BaseException:
            # 异常路径必须自己释放，否则名额永久泄漏
            metrics.inc("leomall_agent_llm_requests_total", model=self.model, outcome="error")
            await slot.__aexit__(*sys.exc_info())
            raise
        metrics.inc("leomall_agent_llm_requests_total", model=self.model, outcome="ok")

        if not hasattr(result, "__aiter__"):
            # 非流式（一次性 ChatResponse）：立即释放并记账
            await slot.__aexit__(None, None, None)
            _charge_budget(result)
            return result
        # 流式：把释放动作推迟到生成器结束
        return self._release_after_stream(slot, result)

    @staticmethod
    async def _release_after_stream(slot: Any, stream: Any) -> AsyncGenerator[ChatResponse, None]:
        """把闸门名额持有到流真正读完（含调用方提前中断的情况）。

        finally 保证：正常读完 / 上游报错 / 调用方 break 或取消，三种情况都会释放名额。
        """
        last: Any = None
        try:
            async for chunk in stream:
                last = chunk
                yield chunk
        finally:
            # 流式的 usage 在最后一个 chunk 上，读完再记账
            _charge_budget(last)
            await slot.__aexit__(None, None, None)

    async def _invoke_upstream(
        self,
        messages: list[Msg],
        tools: Optional[list[dict]],
        tool_choice: Optional[ToolChoice],
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """真正打上游的一跳。抽成方法便于替换与测试。

        同时是四档预算降级（16-4 章）的作用点：
          - fallback 档：预算已耗尽，抛 BudgetExhausted，由编排层用已收集信息做确定性收尾；
          - lite / minimal 档：切轻量模型（LLM_LITE_MODEL），minimal 额外注入简洁模式提示；
          - main 档：走主模型。
        降级并发 model.fallback 事件如实告知——**降级不静默**。
        """
        budget = get_budget()
        if budget is not None and budget.exhausted:
            raise BudgetExhausted("Token 预算已耗尽")
        tier = current_tier()
        if tier in ("lite", "minimal"):
            hint = minimal_mode_hint()
            if hint:
                # 在消息列表末尾追加一条 system 提示（不改 system_prompt，避免污染人设）
                messages = [*messages, Msg(name="system", content=hint, role="system")]
            lite_model = self._lite.model if self._lite is not None else ""
            target_model = resolve_model(self.model, lite_model)
            if self._lite is not None and target_model != self.model:
                logger.info("Token 预算档位 %s，切用轻量模型 %s", tier, target_model)
                self._publish_budget_tier(tier, target_model)
                return await self._lite(messages, tools, tool_choice, **kwargs)
        # 默认路径：交给父类 OpenAIChatModel 真正发请求
        return await super().__call__(messages, tools, tool_choice, **kwargs)

    def _publish_budget_tier(self, tier: str, target_model: str) -> None:
        """预算降级事件：告诉前端「为什么换模型了」。"""
        if self._bus is None:
            return
        self._bus.publish(
            ShoppingContext.current_session_id(),
            "model.fallback",
            {
                "from": self.model,
                "to": target_model,
                "reason": f"Token 预算档位 {tier}",
                "budget_tier": tier,
            },
        )

    async def _call_with_fallback(
        self,
        messages: list[Msg],
        tools: Optional[list[dict]],
        tool_choice: Optional[ToolChoice],
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """瞬时错误重试（最多 max_transient_retries 次）→ 仍失败则切备用模型。"""
        last_error: Optional[BaseException] = None
        for attempt in range(self._max_transient_retries + 1):
            try:
                return await self._invoke_upstream(messages, tools, tool_choice, **kwargs)
            except BudgetExhausted:
                raise
            except BaseException as err:
                # 非瞬时错误（鉴权错/参数错/预算耗尽）不重试，直接抛给上层
                if not is_transient_error(err):
                    raise
                last_error = err
                if attempt < self._max_transient_retries:
                    # 指数退避：网关速率类限流对固定间隔重试不敏感
                    delay = self._retry_base_seconds * (3**attempt)
                    logger.warning(
                        "模型 %s 遇上游瞬时故障，%.0fs 后重试（第 %d/%d 次）：%s",
                        self.model, delay, attempt + 1, self._max_transient_retries, err,
                    )
                    await asyncio.sleep(delay)

        if self._fallback is None:
            raise last_error  # type: ignore[misc]

        # 主模型彻底不可用：换备用模型（带一层轻量重试）
        logger.warning("模型 %s 重试用尽，回退到 %s：%s", self.model, self._fallback.model, last_error)
        self._publish_fallback(str(last_error))
        return await self._call_fallback_with_retry(messages, tools, tool_choice, **kwargs)

    async def _call_fallback_with_retry(
        self,
        messages: list[Msg],
        tools: Optional[list[dict]],
        tool_choice: Optional[ToolChoice],
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """备用模型调用：瞬时故障再给一次机会，避免备用模型单次抖动直接打挂主链路。"""
        last_error: Optional[BaseException] = None
        for attempt in range(2):
            try:
                return await self._fallback(messages, tools, tool_choice, **kwargs)  # type: ignore[misc]
            except BaseException as err:
                if not is_transient_error(err) or attempt >= 1:
                    raise
                last_error = err
                await asyncio.sleep(min(self._retry_base_seconds, 1.0))
        raise last_error  # type: ignore[misc]

    def _publish_fallback(self, reason: str) -> None:
        """限流回退事件（与预算降级共用 model.fallback 事件类型，用 reason 区分）。"""
        if self._bus is None or self._fallback is None:
            return
        session_id = ShoppingContext.current_session_id()
        self._bus.publish(
            session_id,
            "model.fallback",
            {"from": self.model, "to": self._fallback.model, "reason": reason},
        )


def _safe_field(source: Any, name: str) -> Any:
    """宽容取字段。

    坑：ChatResponse.usage 的 `__getattr__` 对缺失字段抛 **KeyError**，
    而 `getattr(obj, name, default)` 只吃 AttributeError——直接用 getattr 带默认值
    依旧会把 KeyError 抛到主链路，把整轮对话搞成 [error]。实测踩过。

    所以这里用 try/except Exception 全兜住，返回 None 表示取不到。
    """
    if isinstance(source, dict):
        return source.get(name)
    try:
        return getattr(source, name, None)
    except Exception:  # noqa: BLE001 —— 包含 KeyError 等非标准实现
        return None


def _charge_budget(response: Any) -> None:
    """把一次模型调用的 token 记进当前意图的预算账本。

    未启用预算（TOKEN_BUDGET_TOTAL=0）时直接返回，零开销。
    usage 字段各网关存在差异，取不到就不计——**记账失败绝不能影响主链路**。
    """
    try:
        if response is None:
            return
        usage = _safe_field(response, "usage")
        if usage is None:
            return
        total = _safe_field(usage, "total_tokens")
        if total is None:
            # 不同网关字段名不同：Anthropic 用 input/output_tokens，OpenAI 用 prompt/completion_tokens
            prompt = _safe_field(usage, "input_tokens") or _safe_field(usage, "prompt_tokens") or 0
            completion = (
                _safe_field(usage, "output_tokens")
                or _safe_field(usage, "completion_tokens")
                or 0
            )
            total = int(prompt) + int(completion)
        total = int(total)
        metrics.inc("leomall_agent_llm_tokens_total", total)
        budget = get_budget()
        if budget is not None:
            budget.charge("llm", total)
    except Exception as err:  # noqa: BLE001
        logger.debug("Token 记账跳过（不影响主链路）：%s", err)


def create_chat_model(
    settings: Settings,
    stream: bool = True,
    throttle: Optional[GatewayThrottle] = None,
    bus: Optional[TradeEventBus] = None,
) -> OpenAIChatModel:
    """工厂：按配置创建主模型（可选备用模型）。

    stream 默认 True —— 导购要的就是逐 token 输出，否则前端不会看到「逐字出现」。
    """
    credential = OpenAICredential(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,  # 兼容各类 OpenAI 兼容网关
    )
    common = {
        "credential": credential,
        "stream": stream,
        # 上下文窗口：压缩触发阈值（ContextConfig.trigger_ratio）按此值比例计算
        "context_size": settings.context_size,
    }
    # 备用模型：名字与主模型相同则不创建（避免自己回退到自己）
    fallback = (
        OpenAIChatModel(model=settings.llm_fallback_model, **common)
        if settings.llm_fallback_model and settings.llm_fallback_model != settings.llm_model
        else None
    )
    # 轻量模型：预算进入 lite/minimal 档时使用（LLM_LITE_MODEL 未配置则不切换）
    lite = (
        OpenAIChatModel(model=settings.llm_lite_model, **common)
        if settings.llm_lite_model and settings.llm_lite_model != settings.llm_model
        else None
    )
    return ThrottledChatModel(
        model=settings.llm_model,
        throttle=throttle or GatewayThrottle(settings.llm_max_concurrency, settings.llm_min_interval_seconds),
        fallback=fallback,
        lite=lite,
        max_transient_retries=settings.llm_max_retries,
        bus=bus,
        **common,
    )
