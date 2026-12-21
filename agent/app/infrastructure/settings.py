# -*- coding: utf-8 -*-
"""settings

从 .env / 环境变量读取全部配置，Infrastructure 之外不允许直接触碰 os.environ。

二期增量：embedding / Qdrant / Reranker / Tavily / OTLP / 数据目录。
三期增量：品类知识库 collection、Context 工程（压缩阈值/结果截断/Token 预算）、工具超时与熔断、CORS。
四期增量：模型回退与网关配额闸门（并发上限/请求间隔/重试次数）。
可选能力全部按"空值即关闭/降级"设计，保证零外部依赖也能启动。

【在全链路里的关键配置】
    LLM_API_KEY       → 没有就自动进 local_fallback（server.py 的降级分支由它决定）
    INTERNAL_API_TOKEN → 与 Java 的 LEOMALL_AGENT_INTERNAL_TOKEN 必须一致
    HOST              → 未配 token 时只允许 127.0.0.1（lifespan 里自检）
    CATALOG_REFRESH_SECONDS → 商品快照热加载周期
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# 项目根目录（leomall-agent/）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# 启动即加载 .env（已被环境变量覆盖时 load_dotenv 不会反向覆盖，符合 12-factor 习惯）
load_dotenv(PROJECT_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    """不可变的配置对象：全进程共享一份，便于测试注入与环境切换。"""
    llm_base_url: str
    llm_api_key: str = field(repr=False)   # repr=False：日志/异常里不打印密钥
    llm_model: str
    port: int
    log_level: str
    # ---- 检索升级（模块一）----
    embedding_base_url: str
    embedding_api_key: str = field(repr=False)
    embedding_model: str
    embedding_dim: int  # 知识库建库需显式维度（text-embedding-v4 实测 1024）
    qdrant_url: str  # 空 = qdrant-client 本地嵌入模式（DATA_DIR/qdrant）
    qdrant_collection: str
    reranker_base_url: str  # 空 = 降级为按向量分排序
    reranker_model: str
    tavily_api_key: str = field(repr=False)  # 空 = 不注册 web_search_tool
    # ---- 可观测（模块四）----
    otlp_endpoint: str  # 空 = 不启用 TracingMiddleware
    # ---- 数据目录（模块三）----
    data_dir: Path
    # ---- 三期：品类知识库 ----
    category_kb_collection: str
    # ---- 三期：Context 工程 ----
    context_size: int  # 模型上下文窗口，压缩阈值按此比例计算
    tool_result_limit: int  # 单个工具结果字符上限（商品卡 JSON 较大，需比默认收紧）
    reply_token_budget: int  # 0 = 不启用 Token 预算护栏
    # ---- 三期：工具韧性 ----
    tool_failure_threshold: int  # 连续失败达阈值后熔断
    tool_circuit_reset_seconds: float  # 熔断后多久转半开探测
    # ---- 三期：前端 ----
    cors_origins: list[str]
    # ---- 四期：模型回退与网关配额闸门 ----
    # 这组给默认值：前面几期每次扩字段都会打断测试里手工构造的 Settings，
    # 新增可选配置一律带默认值，避免同样的修改成本反复发生。
    llm_fallback_model: str = ""  # 空 = 不回退，重试用尽直接报错
    llm_lite_model: str = ""  # 空 = 预算 lite/minimal 档仍用主模型
    llm_max_concurrency: int = 2  # 同时在飞的模型请求上限
    llm_min_interval_seconds: float = 1.0  # 相邻请求起跑最小间隔，治速率爬升过快
    llm_max_retries: int = 2  # 瞬时故障重试次数（指数退避）
    # ---- 四期：存储 ----
    # 默认 SQLite（零外部依赖，落在 DATA_DIR/leomall.db）。
    # 生产形态：DATABASE_URL=mysql+asyncmy://...（驱动已随 pyproject 安装），
    # 表结构由 Alembic 迁移管理（migrations/），并设 DB_BOOTSTRAP=0 只校验不建表。
    # 特殊值 "file" = 退回三期的 JSON 文件存储（无数据库）
    database_url: str = ""
    # True（默认）= 启动时 create_all 幂等建表（dev/测试便利）；
    # False = 只校验表齐全，缺表报错降级，DDL 一律走 alembic upgrade head（生产口径）
    db_bootstrap: bool = True
    # ---- 四期：Redis 缓存 ----
    redis_url: str = ""  # 空 = 全部缓存能力关闭（零外部依赖）
    semantic_cache_enabled: bool = True  # Redis 可用时是否开启语义缓存
    semantic_cache_threshold: float = 0.95  # 余弦相似度阈值，调低会提高答非所问风险
    # ---- 四期：队列削峰 ----
    queue_enabled: bool = True  # 需同时配上 REDIS_URL 才生效；否则意图在 API 进程内直跑
    queue_wait_seconds: float = 300.0  # 同步接口等待队列结果的上限
    worker_concurrency: int = 2  # 单个 worker 同时处理的任务数
    # ---- 五期：运行时护栏（Harness / 安全 / 预算）----
    # 默认值取向：零成本的纯本地护栏默认开，
    # 会额外调模型或改变模型选择的一律默认关，必须是显式开启的选择。
    harness_enabled: bool = True  # 单步断言 + 循环检测 + L3 内容过滤
    loop_repeat_threshold: int = 3  # 同一工具连续调用达此数即注入收敛提示
    output_guard_enabled: bool = True  # L4 输出审核（纯正则）
    drift_detect_enabled: bool = False  # 需额外轻量 LLM 调用，默认关
    token_budget_total: int = 0  # 0 = 不启用请求级 Token 预算与四档降级
    breaker_shared: bool = False  # 熔断状态跨实例共享（需 REDIS_URL）
    # 长期记忆：偏好注入策略
    preference_relevance_enabled: bool = False  # 向量相关性筛选，每轮多一次 embedding，默认关
    preference_top_k: int = 5  # like 注入上限；dislike（黑名单）不受此限
    preference_subagent_inject: bool = True  # 给检索子 Agent 注入偏好（纯本地拼装，零成本）
    queue_priority_enabled: bool = True  # 双队列优先级（无 Redis 时自动无效）
    queue_large_request_turns: int = 30  # 对话轮数 >= 此值走大请求队列
    # ---- 2026-12-17：KamaAgenticRAG 借鉴护栏 ----
    # 提交前事实核对（纯文本、零模型调用；默认开）
    fact_guard_enabled: bool = True
    # 每轮工具调用预算 + 参数级去重（与子 Agent 共用一份账）
    tool_budget_enabled: bool = True
    tool_budget_per_turn: int = 6
    # ---- leomall 集成（新增项一律带默认值，避免打断测试里手工构造的 Settings）----
    catalog_snapshot_path: Path = PROJECT_ROOT / "data" / "leomall_catalog.json"
    # P2-11：商品快照定时热加载间隔（秒），0 = 关闭。改价/上下架后重跑导出脚本，
    # API 进程会在下个周期自动 reload，无需重启（worker 进程仍需重启或自行 reload）。
    catalog_refresh_seconds: int = 300
    internal_api_token: str = field(default="", repr=False)  # 空 = 不校验（仅限本机回环，生产必须配置）
    host: str = "127.0.0.1"  # 只监听回环，Java BFF 走内网调用
    local_fallback: bool = False  # 无 LLM 密钥时用确定性关键词推荐，保证链路可跑通
    enable_trade_tools: bool = False  # 关闭跨境订单工具，下单统一走 leomall 原生流程
    # 对话原文/事件/会话快照的保留天数（SQL 持久化生效；<=0 表示不自动清理）
    conversation_retention_days: int = 30


def load_settings() -> Settings:
    """读环境变量并构造 Settings（唯一允许读 os.environ 的地方）。"""
    # 新增可选配置一律带默认值，避免同样的修改成本反复发生。
    llm_base_url = os.getenv("LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    llm_api_key = os.getenv("LLM_API_KEY", "")
    # 显式开关：LOCAL_FALLBACK=1 可强制降级（评测/离线演示用）
    local_fallback = os.getenv("LOCAL_FALLBACK", "0") not in ("0", "false", "False")
    if not llm_api_key and not local_fallback:
        # 没有 LLM 密钥时不再直接拒绝启动：自动切到「本地确定性推荐」，
        # 让 leomall 集成链路在零外部密钥的条件下也能端到端跑通与验证。
        local_fallback = True
        logging.getLogger(__name__).warning(
            "未配置 LLM_API_KEY，已自动启用 LOCAL_FALLBACK 本地确定性推荐模式；"
            "配置密钥后重启即可恢复完整 LLM Agent 能力。"
        )
    data_dir = Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "data")))
    data_dir.mkdir(parents=True, exist_ok=True)  # SQLite 默认落在此目录，建库前必须存在
    return Settings(
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        llm_model=os.getenv("LLM_MODEL", "deepseek-v4.1-flash"),
        port=int(os.getenv("PORT", "8000")),
        log_level=os.getenv("LOG_LEVEL", "info"),
        # embedding 默认复用 LLM 网关（OpenAI 兼容 /v1/embeddings）
        embedding_base_url=os.getenv("EMBEDDING_BASE_URL", llm_base_url),
        embedding_api_key=os.getenv("EMBEDDING_API_KEY", llm_api_key),
        embedding_model=os.getenv("EMBEDDING_MODEL", "text-embedding-v4"),
        embedding_dim=int(os.getenv("EMBEDDING_DIM", "1024")),
        # 空 qdrant_url = 本地内嵌模式（数据存在 DATA_DIR/qdrant），部署时再指向服务端
        qdrant_url=os.getenv("QDRANT_URL", ""),
        qdrant_collection=os.getenv("QDRANT_COLLECTION", "leomall_products"),
        reranker_base_url=os.getenv("RERANKER_BASE_URL", ""),
        reranker_model=os.getenv("RERANKER_MODEL", ""),
        tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
        otlp_endpoint=os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", ""),
        data_dir=data_dir,
        category_kb_collection=os.getenv("CATEGORY_KB_COLLECTION", "leomall_category_kb"),
        context_size=int(os.getenv("CONTEXT_SIZE", "128000")),
        tool_result_limit=int(os.getenv("TOOL_RESULT_LIMIT", "20000")),
        reply_token_budget=int(os.getenv("REPLY_TOKEN_BUDGET", "0")),
        tool_failure_threshold=int(os.getenv("TOOL_FAILURE_THRESHOLD", "3")),
        tool_circuit_reset_seconds=float(os.getenv("TOOL_CIRCUIT_RESET_SECONDS", "60")),
        # 多域名用逗号分隔，空项过滤掉（避免 [""] 这种非法 origin）
        cors_origins=[
            origin.strip()
            for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
            if origin.strip()
        ],
        # 实测 qwen3.7-plus 配额池极紧（单发一条也可能 429），默认配上备用模型保底，
        # 重试用尽后自动回退并发 model.fallback 事件，不静默降级
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", "deepseek-v4.1-flash-1017"),
        llm_lite_model=os.getenv("LLM_LITE_MODEL", ""),
        # 默认 2 而不是 1：三期真并行 fork 实测 1.84x 加速，设 1 会把并行收益完全抹掉
        llm_max_concurrency=int(os.getenv("LLM_MAX_CONCURRENCY", "2")),
        llm_min_interval_seconds=float(os.getenv("LLM_MIN_INTERVAL_SECONDS", "1.0")),
        llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        # 兼容早期变量名 MYSQL_URL；两者都没配时默认本地 SQLite
        database_url=(
            os.getenv("DATABASE_URL")
            or os.getenv("MYSQL_URL")
            or f"sqlite+aiosqlite:///{data_dir / 'leomall.db'}"
        ),
        db_bootstrap=os.getenv("DB_BOOTSTRAP", "1") not in ("0", "false", "False"),
        redis_url=os.getenv("REDIS_URL", ""),
        # 布尔开关统一按 "0/false/False" 判否，其余任何值都算开
        semantic_cache_enabled=os.getenv("SEMANTIC_CACHE_ENABLED", "1") not in ("0", "false", "False"),
        semantic_cache_threshold=float(os.getenv("SEMANTIC_CACHE_THRESHOLD", "0.95")),
        queue_enabled=os.getenv("QUEUE_ENABLED", "1") not in ("0", "false", "False"),
        queue_wait_seconds=float(os.getenv("QUEUE_WAIT_SECONDS", "300")),
        worker_concurrency=int(os.getenv("WORKER_CONCURRENCY", "2")),
        harness_enabled=os.getenv("HARNESS_ENABLED", "1") not in ("0", "false", "False"),
        loop_repeat_threshold=int(os.getenv("LOOP_REPEAT_THRESHOLD", "3")),
        output_guard_enabled=os.getenv("OUTPUT_GUARD_ENABLED", "1") not in ("0", "false", "False"),
        drift_detect_enabled=os.getenv("DRIFT_DETECT_ENABLED", "0") not in ("0", "false", "False"),
        token_budget_total=int(os.getenv("TOKEN_BUDGET_TOTAL", "0")),
        breaker_shared=os.getenv("BREAKER_SHARED", "0") not in ("0", "false", "False"),
        preference_relevance_enabled=os.getenv("PREFERENCE_RELEVANCE_ENABLED", "0")
        not in ("0", "false", "False"),
        preference_top_k=int(os.getenv("PREFERENCE_TOP_K", "5")),
        preference_subagent_inject=os.getenv("PREFERENCE_SUBAGENT_INJECT", "1")
        not in ("0", "false", "False"),
        queue_priority_enabled=os.getenv("QUEUE_PRIORITY_ENABLED", "1") not in ("0", "false", "False"),
        queue_large_request_turns=int(os.getenv("QUEUE_LARGE_REQUEST_TURNS", "30")),
        # ---- 2026-12-17：KamaAgenticRAG 借鉴护栏 ----
        fact_guard_enabled=os.getenv("FACT_GUARD_ENABLED", "1") not in ("0", "false", "False"),
        tool_budget_enabled=os.getenv("TOOL_BUDGET_ENABLED", "1") not in ("0", "false", "False"),
        tool_budget_per_turn=int(os.getenv("TOOL_BUDGET_PER_TURN", "6")),
        # ---- leomall 集成 ----
        catalog_snapshot_path=Path(
            os.getenv("LEOMALL_CATALOG_PATH", str(data_dir / "leomall_catalog.json")),
        ),
        catalog_refresh_seconds=int(os.getenv("CATALOG_REFRESH_SECONDS", "300")),
        internal_api_token=os.getenv("INTERNAL_API_TOKEN", ""),
        host=os.getenv("HOST", "127.0.0.1"),
        local_fallback=local_fallback,
        enable_trade_tools=os.getenv("ENABLE_TRADE_TOOLS", "0") not in ("0", "false", "False"),
        conversation_retention_days=int(os.getenv("CONVERSATION_RETENTION_DAYS", "30")),
    )
