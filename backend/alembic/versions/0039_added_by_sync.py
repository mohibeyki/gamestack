import sqlalchemy as sa

from alembic import op

revision = "0039_added_by_sync"
down_revision = "0038_psn_dropped_games"
branch_labels = None
depends_on = None

TABLES = ("board_cards", "dismissed_games")
SOURCES = (
    ("steam", "steam_library_items", "AND coalesce(item.match_method, '') <> 'manual'"),
    ("steam", "steam_wishlist_items", ""),
    ("psn", "psn_library_items", "AND coalesce(item.match_method, '') <> 'manual'"),
    ("gog", "gog_library_items", "AND coalesce(item.match_method, '') <> 'manual'"),
    ("nintendo", "nintendo_library_items", "AND coalesce(item.match_method, '') <> 'manual'"),
    ("xbox", "xbox_library_items", "AND coalesce(item.match_method, '') <> 'manual'"),
)
BACKFILL = """
UPDATE board_cards AS card SET added_by_sync = true
WHERE EXISTS (
    SELECT 1 FROM {table} AS item
    JOIN sync_runs AS run ON run.profile_id = item.profile_id AND run.platform = '{platform}'
    WHERE item.profile_id = card.profile_id
        AND item.igdb_id = card.igdb_id
        {matched_by_sync}
        AND item.first_seen_at <= card.created_at
        AND card.created_at BETWEEN run.started_at AND run.finished_at
)
"""


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("added_by_sync", sa.Boolean(), nullable=False, server_default=sa.false()))
    for platform, table, matched_by_sync in SOURCES:
        op.execute(BACKFILL.format(platform=platform, table=table, matched_by_sync=matched_by_sync))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "added_by_sync")
