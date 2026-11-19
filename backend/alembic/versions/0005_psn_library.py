"""PlayStation library items, one row per game concept per profile."""

import sqlalchemy as sa

from alembic import op

revision = "0005_psn_library"
down_revision = "0004_profiles"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "psn_library_items",
        sa.Column("profile_id", sa.Integer, sa.ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("title_id", sa.String(64), primary_key=True),
        sa.Column("source_title", sa.String(500), nullable=False),
        sa.Column("platforms", sa.String(40), nullable=False),
        sa.Column("app_type", sa.String(30), nullable=False),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="SET NULL")),
        sa.Column("match_method", sa.String(30)),
        sa.Column("playtime_forever", sa.Integer),
        sa.Column("play_count", sa.Integer),
        sa.Column("first_played_at", TS),
        sa.Column("last_played_at", TS),
        sa.Column("image_url", sa.String(1000)),
        sa.Column("raw_data", sa.JSON, nullable=False),
        sa.Column("first_seen_at", TS, nullable=False),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index("ix_psn_library_items_source_title", "psn_library_items", ["source_title"])
    op.create_index("ix_psn_library_items_app_type", "psn_library_items", ["app_type"])
    op.create_index("ix_psn_library_items_igdb_id", "psn_library_items", ["igdb_id"])


def downgrade() -> None:
    op.drop_table("psn_library_items")
