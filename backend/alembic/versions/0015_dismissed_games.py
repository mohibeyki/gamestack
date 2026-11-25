"""Dismissed games: games a profile removed from its library, which store syncs must not re-add."""

import sqlalchemy as sa

from alembic import op

revision = "0015_dismissed_games"
down_revision = "0014_steam_wishlist"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dismissed_games",
        sa.Column("profile_id", sa.Integer, sa.ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("notes", sa.Text, nullable=False, server_default=""),
        sa.Column("user_rating", sa.Integer),
        sa.Column("finish_date", sa.Date),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("dismissed_games")
