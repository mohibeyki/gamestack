"""Steam achievement progress."""

import sqlalchemy as sa

from alembic import op

revision = "0007_steam_achievements"
down_revision = "0006_psn_sources_trophies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("steam_library_items", sa.Column("achievements_earned", sa.Integer))
    op.add_column("steam_library_items", sa.Column("achievements_total", sa.Integer))
    op.add_column("steam_library_items", sa.Column("last_achievement_at", sa.DateTime(timezone=True)))
    op.add_column("steam_library_items", sa.Column("achievements_playtime", sa.Integer))


def downgrade() -> None:
    with op.batch_alter_table("steam_library_items") as batch:
        for column in ("achievements_playtime", "last_achievement_at", "achievements_total", "achievements_earned"):
            batch.drop_column(column)
