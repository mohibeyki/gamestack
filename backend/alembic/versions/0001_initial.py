"""Initial Gamestack schema (frozen: the single-user MVP schema, written out explicitly)."""

import sqlalchemy as sa

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "igdb_games",
        sa.Column("igdb_id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("slug", sa.String(500)),
        sa.Column("cover_url", sa.Text),
        sa.Column("aggregated_rating", sa.Float),
        sa.Column("release_date", sa.Date),
        sa.Column("raw_data", sa.JSON, nullable=False),
        sa.Column("fetched_at", TS, nullable=False),
    )
    op.create_index("ix_igdb_games_name", "igdb_games", ["name"])
    op.create_index("ix_igdb_games_slug", "igdb_games", ["slug"])
    op.create_table(
        "game_relationships",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "parent_igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("child_igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.UniqueConstraint("parent_igdb_id", "child_igdb_id", "kind", name="uq_game_relationship"),
    )
    op.create_index("ix_game_relationships_parent_igdb_id", "game_relationships", ["parent_igdb_id"])
    op.create_index("ix_game_relationships_child_igdb_id", "game_relationships", ["child_igdb_id"])
    op.create_table(
        "board_columns",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("position", name="uq_board_column_position"),
    )
    op.create_index("ix_board_columns_position", "board_columns", ["position"])
    op.create_table(
        "board_cards",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), nullable=False, unique=True
        ),
        sa.Column("column_id", sa.Integer, sa.ForeignKey("board_columns.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("notes", sa.Text, nullable=False),
        sa.Column("user_rating", sa.Integer),
        sa.Column("finish_date", sa.Date),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("igdb_id", name="uq_board_card_game"),
    )
    op.create_index("ix_board_cards_column_id", "board_cards", ["column_id"])
    op.create_index("ix_board_cards_column_position", "board_cards", ["column_id", "position"])
    op.create_table(
        "steam_library_items",
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("source_title", sa.String(500), nullable=False),
        sa.Column("app_type", sa.String(30), nullable=False),
        sa.Column("parent_app_id", sa.String(32), sa.ForeignKey("steam_library_items.app_id", ondelete="SET NULL")),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="SET NULL")),
        sa.Column("playtime_forever", sa.Integer),
        sa.Column("playtime_2weeks", sa.Integer),
        sa.Column("last_played_at", TS),
        sa.Column("raw_data", sa.JSON, nullable=False),
        sa.Column("first_seen_at", TS, nullable=False),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index("ix_steam_library_items_source_title", "steam_library_items", ["source_title"])
    op.create_index("ix_steam_library_items_app_type", "steam_library_items", ["app_type"])
    op.create_index("ix_steam_library_items_igdb_id", "steam_library_items", ["igdb_id"])
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("platform", sa.String(40), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS),
        sa.Column("summary", sa.JSON, nullable=False),
        sa.Column("error_message", sa.Text),
    )
    op.create_index("ix_sync_runs_platform", "sync_runs", ["platform"])
    op.create_index("ix_sync_runs_status", "sync_runs", ["status"])
    op.create_table(
        "integration_credentials",
        sa.Column("platform", sa.String(40), primary_key=True),
        sa.Column("encrypted_payload", sa.Text, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_table(
        "igdb_query_cache",
        sa.Column("cache_key", sa.String(64), primary_key=True),
        sa.Column("query_text", sa.Text, nullable=False),
        sa.Column("raw_data", sa.JSON, nullable=False),
        sa.Column("fetched_at", TS, nullable=False),
    )


def downgrade() -> None:
    for table in (
        "igdb_query_cache",
        "integration_credentials",
        "sync_runs",
        "steam_library_items",
        "board_cards",
        "board_columns",
        "game_relationships",
        "igdb_games",
    ):
        op.drop_table(table)
