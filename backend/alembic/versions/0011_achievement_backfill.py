"""Backfill Steam per-achievement rows on upgraded installs; remember apps whose definitions keep failing."""

import sqlalchemy as sa

from alembic import op

revision = "0011_achievement_backfill"
down_revision = "0010_achievements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "steam_schema_failures",
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("failures", sa.Integer, nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Installs that synced before per-achievement rows existed already have achievements_playtime equal to the
    # playtime, so no game would be looked at again. Clearing it queues every played game; the per-sync
    # call limits spread the backfill over the next syncs.
    op.execute("UPDATE steam_library_items SET achievements_playtime = NULL")


def downgrade() -> None:
    # The cleared markers cannot be restored (they only cause a re-check), so only the table goes.
    op.drop_table("steam_schema_failures")
