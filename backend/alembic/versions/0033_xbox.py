"""xbox_accounts (the Xbox identity linked to a user, a sign-in method) and xbox_library_items (played Xbox titles)."""

import sqlalchemy as sa

from alembic import op

revision = "0033_xbox"
down_revision = "0032_service_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "xbox_accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("xuid", sa.String(20), nullable=False, unique=True),
        sa.Column("gamertag", sa.String(100), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "xbox_library_items",
        sa.Column("profile_id", sa.Integer, sa.ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("title_id", sa.String(64), primary_key=True),
        sa.Column("source_title", sa.String(500), nullable=False),
        sa.Column("app_type", sa.String(30), nullable=False),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="SET NULL")),
        sa.Column("match_method", sa.String(30)),
        sa.Column("playtime_forever", sa.Integer),
        sa.Column("last_played_at", sa.DateTime(timezone=True)),
        sa.Column("image_url", sa.String(1000)),
        sa.Column("achievements_earned", sa.Integer),
        sa.Column("achievements_total", sa.Integer),
        sa.Column("last_achievement_at", sa.DateTime(timezone=True)),
        sa.Column("raw_data", sa.JSON, nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_xbox_library_items_source_title", "xbox_library_items", ["source_title"])
    op.create_index("ix_xbox_library_items_app_type", "xbox_library_items", ["app_type"])
    op.create_index("ix_xbox_library_items_igdb_id", "xbox_library_items", ["igdb_id"])


def downgrade() -> None:
    op.drop_table("xbox_library_items")
    op.drop_table("xbox_accounts")
