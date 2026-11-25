"""Playtime snapshots: cumulative playtime per store item over time, the source of the activity history."""

import sqlalchemy as sa

from alembic import op

revision = "0013_playtime_snapshots"
down_revision = "0012_time_to_beat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "playtime_snapshots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("profile_id", sa.Integer, sa.ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("store", sa.String(10), nullable=False),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("igdb_id", sa.Integer),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("playtime_minutes", sa.Integer, nullable=False),
    )
    op.create_index("ix_playtime_snapshots_item", "playtime_snapshots", ["profile_id", "store", "item_key", "id"])
    op.create_index("ix_playtime_snapshots_captured", "playtime_snapshots", ["profile_id", "captured_at"])


def downgrade() -> None:
    op.drop_table("playtime_snapshots")
