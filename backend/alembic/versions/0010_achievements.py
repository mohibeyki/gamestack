"""Per-achievement data: a profile's achievements and trophies, and a shared cache of Steam schemas."""

import sqlalchemy as sa

from alembic import op

revision = "0010_achievements"
down_revision = "0009_sync_heartbeat"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "steam_app_schemas",
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("achievements", sa.JSON, nullable=False),
        sa.Column("fetched_at", TS, nullable=False),
    )
    op.create_table(
        "achievements",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("profile_id", sa.Integer, sa.ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("store", sa.String(10), nullable=False),
        sa.Column("item_key", sa.String(64), nullable=False),
        sa.Column("game_key", sa.String(64), nullable=False),
        sa.Column("achievement_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("icon_url", sa.String(1000)),
        sa.Column("icon_locked_url", sa.String(1000)),
        sa.Column("hidden", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("earned", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("earned_at", TS),
        sa.Column("rarity", sa.Float),
        sa.Column("trophy_type", sa.String(10)),
        sa.Column("group_id", sa.String(20)),
        sa.UniqueConstraint("profile_id", "store", "game_key", "achievement_id", name="uq_achievement"),
    )
    op.create_index("ix_achievements_item", "achievements", ["profile_id", "store", "item_key"])
    op.create_index("ix_achievements_earned", "achievements", ["profile_id", "earned_at"])


def downgrade() -> None:
    op.drop_table("achievements")
    op.drop_table("steam_app_schemas")
