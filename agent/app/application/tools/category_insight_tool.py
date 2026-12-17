# -*- coding: utf-8 -*-
"""category_insight_tool

品类洞察工具（RAG）：回答"这个品类当前热卖什么、看哪些属性、价格区间、有什么坑"
这类选购常识问题，与 product_search_tool（出具体商品清单）分工明确。

证据链（对标 KamaAgenticRAG 的 PassageSet / for_model）：
    - 给每条知识片段生成稳定引用 id `doc:{source}#{内容短哈希}`，模型可据此引用；
    - 回给模型的是精简体（id / content / source 文件名 / score）；
    - 溯源信息（source / 标题 / snippet）放进 tool.result 的 `evidence` 字段，
      由编排层汇总后随 final.result 下发前端，不重复塞进模型上下文。

注意：本模块不能用 `from __future__ import annotations`（AgentScope schema 生成依赖运行时注解）。
"""
import hashlib
import json

from agentscope.message import TextBlock, ToolResultState
from agentscope.rag import KnowledgeBase
from agentscope.tool import ToolChunk

from app.infrastructure.context import ShoppingContext
from app.infrastructure.eventbus import TradeEventBus

_SNIPPET_LIMIT = 200


def _chunk_text(content) -> str:
    """Chunk.content 是 TextBlock / DataBlock 而非纯字符串，统一归一为可序列化文本。"""
    if isinstance(content, str):
        return content
    text = getattr(content, "text", None)
    if text is not None:
        return text
    if isinstance(content, dict):
        return content.get("text") or str(content)
    return str(content)


def _passage_id(source: str, content: str) -> str:
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()[:8]
    return f"doc:{source}#{digest}"


def _passage_title(content: str, source: str) -> str:
    """取片段里的第一条 Markdown 标题作为资料标题；没有标题时退回文件名。"""
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            if title:
                return title
    return source


def build_category_insight_tool(knowledge_base: KnowledgeBase, bus: TradeEventBus):
    async def category_insight_tool(question: str, top_k: int = 3) -> ToolChunk:
        """查询品类洞察知识库：热卖款型、关键属性判断口径、价格区间、避坑点。

        适用于"这个品类怎么挑""现在流行什么""多少钱算合理""有什么坑"这类选购常识问题；
        需要具体商品清单与价格时用 product_search_tool。

        Args:
            question (`str`):
                自然语言问题，建议带上品类词，如"旅行装备怎么挑材质"、"露营灯怎么选亮度"。
            top_k (`int`):
                返回知识片段数量，默认 3，最多 10。
        """
        session_id = ShoppingContext.current_session_id()
        try:
            k = max(1, min(int(top_k), 10))
        except (TypeError, ValueError):
            k = 3
        bus.publish(
            session_id,
            "tool.invoke",
            {"tool": "category_insight_tool", "args": {"question": question, "top_k": k}},
        )
        try:
            results = await knowledge_base.search(queries=[question], top_k=k)
        except Exception as err:  # noqa: BLE001 —— 知识库不可用时如实降级，不编造洞察
            bus.publish(session_id, "tool.result", {"tool": "category_insight_tool", "error": str(err)})
            return ToolChunk(
                content=[TextBlock(type="text", text=f"[error] 品类知识库不可用：{err}")],
                state=ToolResultState.ERROR,
            )

        insights = []
        evidence = []
        for item in results:
            content = _chunk_text(item.chunk.content)
            source = str(
                item.chunk.metadata.get("source", item.document_id)
                if item.chunk.metadata
                else item.document_id
            )
            passage_id = _passage_id(source, content)
            score = round(item.score, 4)
            # 给模型看的：只保留回答必需的 4 个字段（溯源由 evidence 旁路下发）
            insights.append(
                {"id": passage_id, "content": content, "source": source, "score": score},
            )
            # 给编排层/前端看的：可展开引用的证据（不进模型上下文）
            evidence.append(
                {
                    "id": passage_id,
                    "source": source,
                    "title": _passage_title(content, source),
                    "snippet": content[:_SNIPPET_LIMIT],
                    "score": score,
                },
            )
        bus.publish(
            session_id,
            "tool.result",
            {
                "tool": "category_insight_tool",
                "hit_count": len(insights),
                "evidence": evidence,
            },
        )
        return ToolChunk(
            content=[TextBlock(type="text", text=json.dumps({"insights": insights}, ensure_ascii=False))],
            state=ToolResultState.SUCCESS,
        )

    return category_insight_tool