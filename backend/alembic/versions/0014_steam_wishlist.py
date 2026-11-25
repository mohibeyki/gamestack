"""Steam wishlist: the games on a profile's Steam wishlist, separate from the owned library."""

import sqlalchemy as sa

from alembic import op

revision = "0014_steam_wishlist"
down_revision = "0013_playtime_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "steam_wishlist_items",
        sa.Column("profile_id", sa.Integer, sa.ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="SET NULL")),
        sa.Column("priority", sa.Integer),
        sa.Column("date_added", sa.DateTime(timezone=True)),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_steam_wishlist_items_igdb_id", "steam_wishlist_items", ["igdb_id"])


def downgrade() -> None:
    op.drop_table("steam_wishlist_items")
