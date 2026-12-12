"""Initial schema for cashflow-to-paper-trading backend.

Revision ID: 0001_init
Revises:
Create Date: 2026-12-09 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_init"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDER_STATUS_VALUES = (
    "'QUEUED', 'WAITING_MARKET', 'SUBMITTING', 'SUBMITTED', "
    "'PARTIAL', 'FILLED', 'UNKNOWN', 'REVIEW', "
    "'CANCELED', 'EXPIRED', 'REJECTED', 'SKIPPED'"
)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )

    op.create_table(
        "refresh_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_refresh_sessions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["refresh_sessions.id"],
            name="fk_refresh_sessions_replaced_by_id_refresh_sessions",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_refresh_sessions"),
        sa.UniqueConstraint("token_hash", name="uq_refresh_sessions_token_hash"),
    )
    op.create_index(
        "ix_refresh_sessions_user_expires",
        "refresh_sessions",
        ["user_id", "expires_at"],
        unique=False,
    )

    op.create_table(
        "accounts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_accounts_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_accounts"),
        sa.UniqueConstraint("user_id", "name", name="uq_accounts_user_name"),
    )
    op.create_index("ix_accounts_user_id", "accounts", ["user_id"], unique=False)

    op.create_table(
        "transactions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("budget_month", sa.String(length=7), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("reverses_transaction_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("type IN ('income', 'expense')", name="ck_transactions_type"),
        sa.CheckConstraint(
            "(reverses_transaction_id IS NULL AND amount > 0) "
            "OR (reverses_transaction_id IS NOT NULL AND amount < 0)",
            name="ck_transactions_amount_sign",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_transactions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_transactions_account_id_accounts",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reverses_transaction_id"],
            ["transactions.id"],
            name="fk_transactions_reverses_transaction_id_transactions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_transactions"),
        sa.UniqueConstraint(
            "reverses_transaction_id",
            name="uq_transactions_reverses_transaction_id",
        ),
    )
    op.create_index(
        "ix_transactions_user_month_created",
        "transactions",
        ["user_id", "budget_month", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_transactions_user_occurred",
        "transactions",
        ["user_id", "occurred_at", "id"],
        unique=False,
    )

    op.create_table(
        "monthly_plans",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("month", sa.String(length=7), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column(
            "reserve_contribution",
            sa.Numeric(precision=14, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("reserve_contribution >= 0", name="ck_monthly_plans_reserve_nonneg"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_monthly_plans_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_monthly_plans"),
        sa.UniqueConstraint("user_id", "month", name="uq_monthly_plans_user_month"),
    )

    op.create_table(
        "category_limits",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("monthly_plan_id", sa.String(length=36), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("limit_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("limit_amount >= 0", name="ck_category_limits_amount_nonneg"),
        sa.ForeignKeyConstraint(
            ["monthly_plan_id"],
            ["monthly_plans.id"],
            name="fk_category_limits_monthly_plan_id_monthly_plans",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_category_limits"),
        sa.UniqueConstraint(
            "monthly_plan_id",
            "category",
            name="uq_category_limits_plan_category",
        ),
    )

    op.create_table(
        "investment_rules",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("cap", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("symbol", sa.String(length=16), server_default="SPY", nullable=False),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("local_time", sa.String(length=5), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_investment_rules_amount_pos"),
        sa.CheckConstraint("cap >= 0", name="ck_investment_rules_cap_nonneg"),
        sa.CheckConstraint(
            "weekday >= 0 AND weekday <= 6",
            name="ck_investment_rules_weekday_range",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_investment_rules_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_investment_rules"),
        sa.UniqueConstraint("user_id", name="uq_investment_rules_user_id"),
    )

    op.create_table(
        "execution_orders",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("rule_id", sa.String(length=36), nullable=True),
        sa.Column("occurrence_key", sa.String(length=128), nullable=False),
        sa.Column("client_order_id", sa.String(length=128), nullable=False),
        sa.Column("budget_month", sa.String(length=7), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="USD", nullable=False),
        sa.Column("rule_amount_snapshot", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("rule_cap_snapshot", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("rule_timezone_snapshot", sa.String(length=64), nullable=False),
        sa.Column("requested_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "reserved_amount",
            sa.Numeric(precision=14, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column(
            "filled_amount",
            sa.Numeric(precision=14, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column(
            "filled_qty",
            sa.Numeric(precision=18, scale=8),
            server_default="0.00000000",
            nullable=False,
        ),
        sa.Column("avg_fill_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("raw_broker_status", sa.String(length=64), nullable=True),
        sa.Column("broker_order_id", sa.String(length=128), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("reason_message", sa.String(length=500), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("requested_amount >= 0", name="ck_execution_orders_requested_nonneg"),
        sa.CheckConstraint("reserved_amount >= 0", name="ck_execution_orders_reserved_nonneg"),
        sa.CheckConstraint("filled_amount >= 0", name="ck_execution_orders_filled_nonneg"),
        sa.CheckConstraint("filled_qty >= 0", name="ck_execution_orders_qty_nonneg"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_execution_orders_attempts_nonneg"),
        sa.CheckConstraint(
            f"status IN ({ORDER_STATUS_VALUES})",
            name="ck_execution_orders_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_execution_orders_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["investment_rules.id"],
            name="fk_execution_orders_rule_id_investment_rules",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_execution_orders"),
        sa.UniqueConstraint("occurrence_key", name="uq_execution_orders_occurrence_key"),
        sa.UniqueConstraint("client_order_id", name="uq_execution_orders_client_order_id"),
    )
    op.create_index(
        "ix_execution_orders_user_month",
        "execution_orders",
        ["user_id", "budget_month"],
        unique=False,
    )
    op.create_index(
        "ix_execution_orders_user_status_created",
        "execution_orders",
        ["user_id", "status", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_execution_orders_status_claim",
        "execution_orders",
        ["status", "claim_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_execution_orders_broker_order_id",
        "execution_orders",
        ["broker_order_id"],
        unique=False,
    )

    op.create_table(
        "order_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("order_id", sa.String(length=36), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("reason_message", sa.String(length=500), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["execution_orders.id"],
            name="fk_order_events_order_id_execution_orders",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_events"),
    )
    op.create_index(
        "ix_order_events_order_created",
        "order_events",
        ["order_id", "created_at", "id"],
        unique=False,
    )

    op.create_table(
        "request_keys",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_body", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_request_keys_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_request_keys"),
        sa.UniqueConstraint("user_id", "operation", "key", name="uq_request_keys_user_op_key"),
    )

    op.create_table(
        "fake_broker_orders",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("client_order_id", sa.String(length=128), nullable=False),
        sa.Column("broker_order_id", sa.String(length=128), nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("notional_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "filled_amount",
            sa.Numeric(precision=14, scale=2),
            server_default="0.00",
            nullable=False,
        ),
        sa.Column(
            "filled_qty",
            sa.Numeric(precision=18, scale=8),
            server_default="0.00000000",
            nullable=False,
        ),
        sa.Column("avg_fill_price", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("notional_amount > 0", name="ck_fake_broker_orders_notional_pos"),
        sa.CheckConstraint("filled_amount >= 0", name="ck_fake_broker_orders_filled_nonneg"),
        sa.CheckConstraint("filled_qty >= 0", name="ck_fake_broker_orders_qty_nonneg"),
        sa.PrimaryKeyConstraint("id", name="pk_fake_broker_orders"),
        sa.UniqueConstraint("client_order_id", name="uq_fake_broker_orders_client_order_id"),
        sa.UniqueConstraint("broker_order_id", name="uq_fake_broker_orders_broker_order_id"),
    )


def downgrade() -> None:
    op.drop_table("fake_broker_orders")
    op.drop_table("request_keys")
    op.drop_index("ix_order_events_order_created", table_name="order_events")
    op.drop_table("order_events")
    op.drop_index("ix_execution_orders_broker_order_id", table_name="execution_orders")
    op.drop_index("ix_execution_orders_status_claim", table_name="execution_orders")
    op.drop_index("ix_execution_orders_user_status_created", table_name="execution_orders")
    op.drop_index("ix_execution_orders_user_month", table_name="execution_orders")
    op.drop_table("execution_orders")
    op.drop_table("investment_rules")
    op.drop_table("category_limits")
    op.drop_table("monthly_plans")
    op.drop_index("ix_transactions_user_occurred", table_name="transactions")
    op.drop_index("ix_transactions_user_month_created", table_name="transactions")
    op.drop_table("transactions")
    op.drop_index("ix_accounts_user_id", table_name="accounts")
    op.drop_table("accounts")
    op.drop_index("ix_refresh_sessions_user_expires", table_name="refresh_sessions")
    op.drop_table("refresh_sessions")
    op.drop_table("users")
