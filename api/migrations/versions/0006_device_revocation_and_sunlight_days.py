"""device revocation + frozen sunlight days

Revision ID: 0006_device_revocation_and_sunlight_days
Revises: 0005_force_rls_for_runtime_role
Create Date: 2026-12-05

* ``devices.revoked_at``: a revoked device's token stops authenticating.
* ``sunlight_days``: Sunlight earned per finished (user-local) day, written
  once so later goal edits can't rewrite past earnings.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0006_device_revocation_and_sunlight_days"
down_revision = "0005_force_rls_for_runtime_role"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )

    op.create_table(
        "sunlight_days",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("date", sa.Text, nullable=False),
        sa.Column("earned", sa.Integer, nullable=False),
        sa.Column(
            "finalized_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("user_id", "date", name="pk_sunlight_days"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_sunlight_days_user_id",
            ondelete="CASCADE",
        ),
    )
    op.execute("ALTER TABLE sunlight_days ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sunlight_days FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON sunlight_days
            USING (
                user_id = current_setting('app.current_user_id', true)::uuid
            )
            WITH CHECK (
                user_id = current_setting('app.current_user_id', true)::uuid
            )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sunlight_days")
    op.execute("ALTER TABLE sunlight_days NO FORCE ROW LEVEL SECURITY")
    op.drop_table("sunlight_days")
    op.drop_column("devices", "revoked_at")
