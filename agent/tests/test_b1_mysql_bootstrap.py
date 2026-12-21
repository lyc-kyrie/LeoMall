# -*- coding: utf-8 -*-
"""B1：生产口径 DB_BOOTSTRAP=0 只校验不建表 + 配置解析。"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.infrastructure.persistence.sql.repositories import bootstrap_schema, create_engine
from app.infrastructure.settings import load_settings


@pytest.fixture
async def empty_engine():
    eng = create_engine("sqlite+aiosqlite:///:memory:")
    yield eng
    await eng.dispose()


class TestBootstrapValidateOnly:
    async def test_missing_tables_raises(self, empty_engine):
        with pytest.raises(RuntimeError, match="alembic upgrade head"):
            await bootstrap_schema(empty_engine, bootstrap=False)

    async def test_no_ddl_in_validate_mode(self, empty_engine):
        """校验失败也不允许顺手建表（生产 DDL 必须走迁移）。"""
        with pytest.raises(RuntimeError):
            await bootstrap_schema(empty_engine, bootstrap=False)
        async with empty_engine.connect() as conn:
            names = (await conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'"),
            )).scalars().all()
        assert names == []

    async def test_complete_schema_passes(self, empty_engine):
        await bootstrap_schema(empty_engine, bootstrap=True)
        await bootstrap_schema(empty_engine, bootstrap=False)  # 不抛错即通过


class TestDbBootstrapSetting:
    async def test_default_is_dev_bootstrap(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.delenv("DB_BOOTSTRAP", raising=False)
        assert load_settings().db_bootstrap is True

    async def test_zero_disables_bootstrap(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        monkeypatch.setenv("DB_BOOTSTRAP", "0")
        assert load_settings().db_bootstrap is False