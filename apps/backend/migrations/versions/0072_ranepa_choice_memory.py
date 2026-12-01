"""Store verified account-local choice memory on the existing membership.

Revision ID: 0072
Revises: 0071
"""

import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("memberships", sa.Column("ranepa_choice_memory", sa.Text(), nullable=True))
    op.add_column("user_profiles", sa.Column("sdu_account_epoch", sa.Uuid(), nullable=True))
    op.add_column("group_schedule_sources", sa.Column("scan_token", sa.Uuid(), nullable=True))
    op.add_column(
        "group_schedule_sources",
        sa.Column("scan_claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "group_schedule_snapshots",
        sa.Column("source_complete", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("group_schedule_snapshots", "source_complete")
    op.drop_column("group_schedule_sources", "scan_claimed_at")
    op.drop_column("group_schedule_sources", "scan_token")
    op.drop_column("user_profiles", "sdu_account_epoch")
    op.drop_column("memberships", "ranepa_choice_memory")
