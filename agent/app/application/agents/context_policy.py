# -*- coding: utf-8 -*-
"""context_policy

Context 工程策略：把 2.0 内置的上下文压缩配置成购物场景的口径
（即上下文缓存策略要解决的问题——长对话不爆 token 且关键事实不丢）。

【在全链路里的位置】
    本模块是「主 Agent 构造函数」的一个零件：main_agent.py:173 / search_agent.py:92 /
    trade_agent.py:88 在创建 ReActAgent 时把 build_context_config(...) 的返回值塞进
    context_config 参数。也就是说，它不参与 HTTP/SSE 的请求-响应，而是决定「这一轮
    ReAct 循环读到多少历史、什么时候把历史压成摘要」——属于 Agent 内部的记忆管理。

压缩触发：上下文占用达 context_size * trigger_ratio 时，Agent 自动把早期消息
压缩成摘要写入 AgentState.summary，保留末段 reserve_ratio 的原始消息。

关键取舍：摘要提示词显式列出"必须逐字保留"的事实清单（偏好、product_id/sku_id、
订单号与金额、待确认动作），避免压缩后 Agent 忘记已确认的商品或订单。

注意：summary_template 的占位符必须与 2.0 内置 summary_schema 的五个字段一致
（task_overview / current_state / important_discoveries / next_steps / context_to_preserve），
否则压缩时渲染摘要会抛 KeyError。
"""
from __future__ import annotations

# ContextConfig 是 AgentScope 2.0 内置的压缩开关集合：
#   trigger_ratio / reserve_ratio / compression_prompt / summary_template / tool_result_limit
from agentscope.agent import ContextConfig

# 压缩用的「指令」：告诉模型把上下文压成中文摘要时该留什么、该丢什么。
# 这里用 <system-hint> 包裹，是框架约定的「内部提示」标记，不会以用户消息身份进入对话历史。
_COMPRESSION_PROMPT = """<system-hint>当前对话上下文即将超出窗口，请把此前的工作压缩成一份中文摘要，
供你后续继续为这位买家服务。当前时间：{current_time}。

必须逐字保留的事实（丢失会导致后续回答出错）：
1. 买家的偏好与硬约束：材质忌口、风格取向、预算上限、收货国家/地址；
2. 已经推荐或买家已认可的商品：完整 product_id、sku_id、标题、价格与币种；
3. 订单相关：订单号、状态、总金额与币种、取消原因；
4. 当前待确认的动作：是否有等待买家确认的确认卡、下一步该做什么。

可以压缩或丢弃的内容：工具返回的完整候选列表（只留最终推荐项）、寒暄、重复表述、
已被更新覆盖的中间结论。

摘要中的所有数字必须来自此前的工具返回，不得重新估算。</system-hint>"""

# 摘要是「回灌」给模型的，所以模板本身也要像一段系统信息：
# 五个 {} 占位符必须与框架 summary_schema 的字段名逐一对齐，
# 少一个或多一个都会在渲染时抛 KeyError（这是 2.0 的硬校验，不是本项目的约定）。
_SUMMARY_TEMPLATE = """<system-info>以下是你此前为该买家服务的工作摘要，视作事实基准继续服务。
# 买家诉求与约束
{task_overview}

# 当前进展（已推荐商品 / 已创建订单）
{current_state}

# 关键事实（product_id / sku_id / 价格 / 订单号）
{important_discoveries}

# 下一步与待确认事项
{next_steps}

# 买家偏好与必须保留的上下文
{context_to_preserve}</system-info>"""


def build_context_config(context_size: int, tool_result_limit: int) -> ContextConfig:
    """构造 LeoMall 的上下文压缩策略。

    三个 Agent（main / search / trade）各建一个实例，但用同一套阈值与提示词，
    保证「主 Agent 压缩掉的历史」与「子 Agent 压缩掉的历史」口径一致，
    不会出现主 Agent 记得、子 Agent 忘了的分裂状态。

    Args:
        context_size (`int`):
            模型上下文窗口大小（与 create_chat_model 保持一致）。
        tool_result_limit (`int`):
            单个工具结果的字符上限，超出会被截断，防止商品卡 JSON 挤爆上下文。
    """
    # 窗口大小仅用于「配套关系」的语义表达：trigger_ratio 是比例，
    # 真正的 token 计数由 model 侧（tokenizer）提供，这里不参与计算。
    del context_size  # 窗口由 model 侧提供，这里仅保留参数以标明配套关系
    return ContextConfig(
        # 75% 触发压缩：留 25% 给「当前这一轮」的推理与新工具结果，
        # 太早压缩会丢细节，太晚压缩会直接超窗报错。
        trigger_ratio=0.75,
        # 压缩后保留最近 15% 的原始消息：最近几轮往往正是买家刚说的话，
        # 摘要无法替代原文里的指代（“那个白的”“再来一双”）。
        reserve_ratio=0.15,
        compression_prompt=_COMPRESSION_PROMPT,
        summary_template=_SUMMARY_TEMPLATE,
        # 商品卡是一次工具调用的完整 JSON（含 4 个候选的描述），
        # 不裁剪会一轮就把上下文吃掉大半，所以按字符数硬截断。
        tool_result_limit=tool_result_limit,
    )
