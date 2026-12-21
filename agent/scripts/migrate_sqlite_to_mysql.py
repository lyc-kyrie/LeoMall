# -*- coding: utf-8 -*-
"""B1 一次性迁移：把 SQLite 存量会话数据导入 MySQL（leomall_agent 库）。

用法（agent 根目录）：
    set DATABASE_URL=mysql+asyncmy://leomall_agent:<口令>@127.0.0.1:3306/leomall_agent?charset=utf8mb4
    uv run python scripts/migrate_sqlite_to_mysql.py [--source data/leomall.db]

口径：
    - 目标库表结构必须先 alembic upgrade head 建好（本脚本只搬数据，不做 DDL）。
    - 按 Base.metadata 外键序逐表搬运（orders 先于 order_items），显式保留自增 id。
    - INSERT IGNORE 幂等：目标已存在的行跳过不覆盖（重跑安全，MySQL 侧更新的数据优先）。
    - 结束逐表比对行数并打印；会话保留期 30 天（server.py 清理任务），迁移量小。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import warnings
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.ext.asyncio import create_async_engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.infrastructure.persistence.sql.tables import Base  # noqa: E402

_BATCH = 500


async def migrate(source: Path, target_url: str) -> int:
    if not source.exists():
        print(f"[SKIP] 源库不存在：{source}（全新环境无需迁移）")
        return 0
    if not target_url.startswith("mysql"):
        print(f"[ERR] 目标必须是 mysql+asyncmy://...，当前：{target_url}", file=sys.stderr)
        return 2

    src = create_engine(f"sqlite:///{source}")
    dst = create_async_engine(target_url, pool_pre_ping=True)
    failures = 0
    try:
        for table in Base.metadata.sorted_tables:
            with src.connect() as conn:
                rows = [dict(r._mapping) for r in conn.execute(select(table))]
            inserted = 0
            if rows:
                async with dst.begin() as conn:
                    for i in range(0, len(rows), _BATCH):
                        chunk = rows[i:i + _BATCH]
                        stmt = mysql_insert(table).values(chunk).prefix_with("IGNORE")
                        # INSERT IGNORE 命中重复键时 MySQL 回 warning，属预期跳过，不刷屏
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            result = await conn.execute(stmt)
                        inserted += result.rowcount or 0
            with src.connect() as conn:
                src_count = conn.execute(select(func.count()).select_from(table)).scalar()
            async with dst.connect() as conn:
                dst_count = (await conn.execute(select(func.count()).select_from(table))).scalar()
            ok = dst_count >= src_count
            failures += 0 if ok else 1
            print(
                f"[{'OK' if ok else 'WARN'}] {table.name}: 源 {src_count} 行，"
                f"新插入 {inserted}，目标现有 {dst_count} 行",
            )
    finally:
        await dst.dispose()
        src.dispose()
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path,
        default=Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "data"))) / "leomall.db",
        help="SQLite 源库路径（默认 DATA_DIR/leomall.db）",
    )
    args = parser.parse_args()
    target = os.getenv("DATABASE_URL") or os.getenv("MYSQL_URL") or ""
    if not target:
        print("[ERR] 请先设置 DATABASE_URL（mysql+asyncmy://...）", file=sys.stderr)
        return 2
    return asyncio.run(migrate(args.source, target))


if __name__ == "__main__":
    raise SystemExit(main())