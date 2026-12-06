"""per-minute usage buckets, incremental rollup, block schedules

Revision ID: 0007_usage_buckets_rollup_schedules
Revises: 0006_device_revocation_and_sunlight_days
Create Date: 2026-12-05

* ``app_usage.samples``: how many 2-second polls a row stands for. Older
  agents send one row per poll (``samples = 1``); current agents send one
  row per app per minute. Minutes are ``SUM(samples) * 2 / 60``.
* ``(user_id, date)`` indexes on the usage tables. Every per-day query
  filters on both; the single-column indexes made Postgres read a user's
  whole history.
* ``rewards_balances.rollup_through`` / ``streak_length``: where the
  Starshard rollup stopped, so each ingest only looks at new days.
* ``schedule_days`` / ``schedule_start`` / ``schedule_end`` on
  ``app_blocks`` and ``category_blocks``: a block that only applies on
  some days or hours. ``NULL`` days means always.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "0007_usage_buckets_rollup_schedules"
down_revision = "0006_device_revocation_and_sunlight_days"
branch_labels = None
depends_on = None

_SCHEDULED_TABLES = ("app_blocks", "category_blocks")
_DATED_TABLES = ("app_usage", "sessions", "pickups")


def upgrade() -> None:
    op.add_column(
        "app_usage",
        sa.Column("samples", sa.Integer, nullable=False, server_default="1"),
    )
    op.create_check_constraint("ck_app_usage_samples_positive", "app_usage", "samples > 0")

    for table in _DATED_TABLES:
        op.create_index(f"idx_{table}_user_date", table, ["user_id", "date"])

    op.add_column("rewards_balances", sa.Column("rollup_through", sa.Text, nullable=True))
    op.add_column(
        "rewards_balances",
        sa.Column("streak_length", sa.Integer, nullable=False, server_default="0"),
    )

    for table in _SCHEDULED_TABLES:
        op.add_column(table, sa.Column("schedule_days", sa.Text, nullable=True))
        op.add_column(table, sa.Column("schedule_start", sa.Integer, nullable=True))
        op.add_column(table, sa.Column("schedule_end", sa.Integer, nullable=True))
        op.create_check_constraint(
            f"ck_{table}_schedule_minutes",
            table,
            "(schedule_start IS NULL OR schedule_start BETWEEN 0 AND 1440) "
            "AND (schedule_end IS NULL OR schedule_end BETWEEN 0 AND 1440)",
        )


def downgrade() -> None:
    for table in _SCHEDULED_TABLES:
        op.drop_constraint(f"ck_{table}_schedule_minutes", table, type_="check")
        op.drop_column(table, "schedule_end")
        op.drop_column(table, "schedule_start")
        op.drop_column(table, "schedule_days")

    op.drop_column("rewards_balances", "streak_length")
    op.drop_column("rewards_balances", "rollup_through")

    for table in _DATED_TABLES:
        op.drop_index(f"idx_{table}_user_date", table_name=table)

    # Bucketed rows can't be split back into polls; dropping the column
    # would silently undercount them, so expand each into ``samples`` rows.
    # The table owner is subject to RLS (FORCE), so lift it for the rewrite.
    op.execute("ALTER TABLE app_usage NO FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        INSERT INTO app_usage (user_id, device_id, app_name, timestamp, date, samples)
        SELECT u.user_id, NULL, u.app_name, u.timestamp + g.n * 2, u.date, 1
        FROM app_usage u
        CROSS JOIN LATERAL generate_series(1, u.samples - 1) AS g(n)
        WHERE u.samples > 1
        """
    )
    op.execute("UPDATE app_usage SET samples = 1 WHERE samples > 1")
    op.execute("ALTER TABLE app_usage FORCE ROW LEVEL SECURITY")
    op.drop_constraint("ck_app_usage_samples_positive", "app_usage", type_="check")
    op.drop_column("app_usage", "samples")
