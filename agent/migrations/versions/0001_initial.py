# -*- coding: utf-8 -*-
"""初始表结构：与 app/infrastructure/persistence/sql/tables.py 逐列对齐

四期落库范围：对话记录 + 会话状态 + 订单 + 买家偏好（7 张表）。
自增主键/金额用 BigInteger().with_variant(Integer, "sqlite")，与 tables.py 同口径，
保证 MySQL（BIGINT AUTO_INCREMENT）与 SQLite 单测库都能建。

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-21
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_AutoPk = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_BigInt = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "conversation_sessions",
        sa.Column("session_id", sa.String(64), primary_key=True),
        sa.Column("buyer_id", sa.String(64), nullable=False),
        sa.Column("locale", sa.String(16), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("last_active_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_conversation_sessions_buyer_id", "conversation_sessions", ["buyer_id"],
    )

    op.create_table(
        "conversation_messages",
        sa.Column("id", _AutoPk, primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("turn_index", sa.Integer(), nullable=False),
        sa.Column("buyer_id", sa.String(64), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("model", sa.String(64), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("session_id", "turn_index", name="uq_msg_session_turn"),
    )
    op.create_index(
        "ix_conversation_messages_session_id", "conversation_messages", ["session_id"],
    )
    op.create_index(
        "ix_msg_session_turn", "conversation_messages", ["session_id", "turn_index"],
    )

    op.create_table(
        "conversation_events",
        sa.Column("id", _AutoPk, primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.String(40), nullable=False),
    )
    op.create_index(
        "ix_conversation_events_session_id", "conversation_events", ["session_id"],
    )

    op.create_table(
        "agent_session_states",
        sa.Column("session_id", sa.String(64), primary_key=True),
        sa.Column("state_json", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "orders",
        sa.Column("order_id", sa.String(32), primary_key=True),
        sa.Column("buyer_id", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("total_amount_minor", _BigInt, nullable=False),
        sa.Column("shipping_address_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(), nullable=True),
        sa.Column("cancel_reason", sa.String(255), nullable=True),
    )
    op.create_index("ix_orders_buyer_id", "orders", ["buyer_id"])

    op.create_table(
        "order_items",
        sa.Column("id", _AutoPk, primary_key=True, autoincrement=True),
        sa.Column(
            "order_id", sa.String(32),
            sa.ForeignKey("orders.order_id"), nullable=False,
        ),
        sa.Column("product_id", sa.String(32), nullable=False),
        sa.Column("sku_id", sa.String(32), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("unit_price_minor", _BigInt, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])

    op.create_table(
        "buyer_preferences",
        sa.Column("id", _AutoPk, primary_key=True, autoincrement=True),
        sa.Column("buyer_id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("statement", sa.String(255), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint(
            "buyer_id", "kind", "statement", name="uq_pref_buyer_kind_statement",
        ),
    )
    op.create_index("ix_buyer_preferences_buyer_id", "buyer_preferences", ["buyer_id"])


def downgrade() -> None:
    op.drop_table("buyer_preferences")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("agent_session_states")
    op.drop_table("conversation_events")
    op.drop_table("conversation_messages")
    op.drop_table("conversation_sessions")