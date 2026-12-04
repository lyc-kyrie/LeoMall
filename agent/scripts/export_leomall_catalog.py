# -*- coding: utf-8 -*-
"""从 leomall MySQL 导出在售商品目录，生成 Agent 侧的商品快照 JSON。

【在全链路里的位置】
    离线脚本，不在请求链路上，但决定了「商品卡里能出现哪些商品」：
        MySQL(leomall_goods) → 本脚本 → data/leomall_catalog.json
        → catalog_search.py 读取并做关键词/向量召回
        → product_search_tool.py 调它 → tool.result 事件 → BFF 落库 → H5 商品卡
    换句话说：快照过期 = Agent 推荐下架商品/旧价格（BFF 的 persistTurn 会二次校验
    商品是否仍存在、是否在售，但价格以主库为准，所以这里导出的价格只是给模型看的
    「参考价」，不是成交价）。

设计取舍：
    - **零第三方依赖**：用 `mysql --xml`（MySQL 8 自带）+ 标准库 ElementTree 解析，
      不引入 pymysql / sqlalchemy 的 MySQL 驱动，Windows 上也能直接跑。
      XML 输出会正确转义中文、引号、换行与富文本里的 `<`，比 TSV/CSV 稳。
    - **离线快照**：Agent 服务不需要连 leomall 的 MySQL，改价/上下架后重跑本脚本即可。
      生产可加定时任务，或把 `LEOMALL_CATALOG_PATH` 指向挂载的共享卷。
      （server.py 的 lifespan 每 300s 检查一次快照文件的 mtime，改了就热加载，
        所以重跑脚本后不需要重启 Agent 进程。）
    - **只导出在售且未删除**的商品，避免 Agent 推荐下架商品（BFF 仍会二次校验）。

用法（在 leomall-agent 根目录）：
    uv run python scripts/export_leomall_catalog.py
    # 或显式指定连接参数
    set LEOMALL_MYSQL_PASSWORD=1234 && uv run python scripts/export_leomall_catalog.py

可用环境变量：
    LEOMALL_MYSQL_BIN        mysql 可执行文件，默认 mysql
    LEOMALL_MYSQL_HOST       默认 127.0.0.1
    LEOMALL_MYSQL_PORT       默认 3306
    LEOMALL_MYSQL_USER       默认 root
    LEOMALL_MYSQL_PASSWORD   默认 1234（本机开发默认值；生产请显式注入）
    LEOMALL_MYSQL_DB         默认 leomall
    LEOMALL_CATALOG_PATH     输出路径，默认 <项目根>/data/leomall_catalog.json
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

# 项目根 = 本脚本的上一级目录（agent/scripts/ → agent/），
# 这样无论从哪个 cwd 启动，默认输出路径都落在 agent/data/ 下。
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "leomall_catalog.json"

# 富文本详情只参与召回，保留纯文本即可，避免快照体积膨胀
_DETAIL_LIMIT = 500

# 一条 SQL 取齐「商品 + 类目名 + 品牌名」，避免 N+1 次查询；
# LEFT JOIN 而不是 INNER JOIN：类目/品牌被删时商品仍应导出（名称留空）。
_SQL = r"""
SELECT
  g.id, g.goods_sn, g.name, g.category_id, g.brand_id, g.gallery,
  g.keywords, g.brief, g.is_on_sale, g.sort_order, g.pic_url, g.share_url,
  g.is_new, g.is_hot, g.unit, g.counter_price, g.retail_price, g.detail,
  c.name AS category_name, b.name AS brand_name
FROM leomall_goods g
LEFT JOIN leomall_category c ON c.id = g.category_id AND c.deleted = 0
LEFT JOIN leomall_brand b ON b.id = g.brand_id AND b.deleted = 0
WHERE g.is_on_sale = 1 AND g.deleted = 0
ORDER BY g.id
"""


def _strip_html(raw: str) -> str:
    """商品详情富文本 → 纯文本（供 catalog_search 做关键词召回用）。"""
    if not raw:
        return ""
    # 先去 script/style（其内容不是可见文本），再去其余标签，
    # 最后把连续空白压成一个空格并截断到 _DETAIL_LIMIT。
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", raw, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:_DETAIL_LIMIT]


def _null_to_empty(value: str | None) -> str:
    """MySQL NULL 经 XML 输出后 field.text 为 None，统一成空串，下游少写一次判空。"""
    return value if value is not None else ""


def _as_bool(value: str | None) -> bool:
    """MySQL 的 tinyint(1) 在 XML 里是 '1'/'0'，兼容 'true'/'True' 以防脚本换数据源。"""
    return str(value).strip() in ("1", "true", "True")


def _as_float(value: str | None) -> float:
    """价格转 float 并保留两位小数；脏数据（空串、'abc'）兜底成 0.0，不让整批导出失败。"""
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _as_int(value: str | None) -> int:
    """同上，整型字段的兜底。"""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _gallery(value: str | None) -> list[str]:
    """相册字段在库里是 JSON 字符串（如 ["a.jpg","b.jpg"]），解析失败就返回空列表。"""
    if not value:
        return []
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if item]
    except (ValueError, TypeError):
        pass
    return []


def _run_mysql_xml() -> str:
    """调 mysql CLI 执行 _SQL，拿回 --xml 格式的 stdout。

    为什么用 subprocess 而不是驱动：见文件头「零第三方依赖」的取舍。
    --skip-column-names/--batch 抑制告警噪音；utf8mb4 保证中文/emoji 不乱码。
    """
    binary = os.getenv("LEOMALL_MYSQL_BIN", "mysql")
    host = os.getenv("LEOMALL_MYSQL_HOST", "127.0.0.1")
    port = os.getenv("LEOMALL_MYSQL_PORT", "3306")
    user = os.getenv("LEOMALL_MYSQL_USER", "root")
    password = os.getenv("LEOMALL_MYSQL_PASSWORD", "1234")
    database = os.getenv("LEOMALL_MYSQL_DB", "leomall")

    cmd = [
        binary,
        f"--host={host}",
        f"--port={port}",
        f"--user={user}",
        f"--password={password}",
        "--default-character-set=utf8mb4",
        "--xml",
        "--skip-column-names",
        "--batch",
        "-e",
        _SQL,
        database,
    ]
    # check=False：失败的判断与提示自己来做，这样能把 stderr 原文带给使用者。
    completed = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"mysql 导出失败（exit={completed.returncode}）：{completed.stderr.strip()}\n"
            "请确认 MySQL 已启动、账号密码正确、leomall 库已导入，"
            "或设置 LEOMALL_MYSQL_* 环境变量。"
        )
    return completed.stdout


def parse_rows(xml_text: str) -> list[dict]:
    """把 mysql --xml 输出解析成 [{列名: 值}]。NULL 字段带 xsi:nil，统一转空串。"""
    root = ET.fromstring(xml_text)
    rows: list[dict] = []
    # XML 结构：<resultset><row><field name="id">1</field>...</row></resultset>
    for row in root.iter("row"):
        record: dict[str, str] = {}
        for field in row.iter("field"):
            name = field.get("name")
            if name:
                record[name] = _null_to_empty(field.text)
        rows.append(record)
    return rows


def build_products(rows: list[dict]) -> list[dict]:
    """行记录 → 快照里的商品对象。字段名从「数据库列名」改成「业务字段名」，
    与 catalog_search.py / product_search_tool.py 读的 key 逐一对齐（product_id、retail_price…）。
    """
    products: list[dict] = []
    for row in rows:
        products.append(
            {
                "product_id": str(row.get("id", "")),
                "goods_sn": row.get("goods_sn", ""),
                "name": row.get("name", ""),
                "category_id": _as_int(row.get("category_id")),
                "brand_id": _as_int(row.get("brand_id")),
                "gallery": _gallery(row.get("gallery")),
                "keywords": row.get("keywords", ""),
                "brief": row.get("brief", ""),
                "is_on_sale": _as_bool(row.get("is_on_sale", "1")),
                # sort_order 缺省给 100：让「没设排序」的商品排在显式排序值后面，
                # 而不是排到最前（0 会被当成最小权重）。
                "sort_order": _as_int(row.get("sort_order")) or 100,
                "pic_url": row.get("pic_url", ""),
                "share_url": row.get("share_url", ""),
                "is_new": _as_bool(row.get("is_new")),
                "is_hot": _as_bool(row.get("is_hot")),
                "unit": row.get("unit") or "件",
                "counter_price": _as_float(row.get("counter_price")),
                "retail_price": _as_float(row.get("retail_price")),
                "detail": _strip_html(row.get("detail")),
                "category_name": row.get("category_name", ""),
                "brand_name": row.get("brand_name", ""),
            },
        )
    # 过滤掉没有 id 或没有名称的脏行：这两种商品进了快照也只能生成「无名卡片」。
    return [p for p in products if p["product_id"] and p["name"]]


def main() -> int:
    """脚本入口：导出 → 校验非空 → 原子写入快照。返回码给 CI/定时任务看。"""
    output = Path(os.getenv("LEOMALL_CATALOG_PATH", str(DEFAULT_OUTPUT)))
    output.parent.mkdir(parents=True, exist_ok=True)

    rows = parse_rows(_run_mysql_xml())
    products = build_products(rows)
    # 空结果直接退出、不覆盖旧快照：宁可让 Agent 用昨天的目录，
    # 也不要把「空目录」写进去导致所有推荐都变成“没找到商品”。
    if not products:
        print("[WARN] 没有导出到任何在售商品，快照未更新（避免把空目录写进服务）", file=sys.stderr)
        return 1

    # 外层信封带元信息：generated_at/count 方便排查「是不是忘了重跑脚本」，
    # filter/source 让人一眼看出这份快照的口径。
    payload = {
        "source": "leomall.leomall_goods",
        "filter": "is_on_sale=1 AND deleted=0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(products),
        "products": products,
    }
    # 原子写：先写 .tmp 再 replace，避免 server.py 的 300s 热加载
    # 正好读到「写了一半」的 JSON 而解析失败。
    tmp = output.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output)

    categories = len({p["category_name"] for p in products if p["category_name"]})
    hot = sum(1 for p in products if p["is_hot"])
    print(
        f"[OK] 已导出 {len(products)} 个在售商品（{categories} 个类目，{hot} 个热卖）→ {output}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
