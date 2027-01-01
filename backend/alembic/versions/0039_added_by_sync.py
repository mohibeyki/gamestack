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
MAX_RUN_MINUTES = 15
RUN_IS_SHORT = {
    "postgresql": f"run.finished_at - run.started_at <= interval '{MAX_RUN_MINUTES} minutes'",
    "sqlite": f"julianday(run.finished_at) - julianday(run.started_at) <= {MAX_RUN_MINUTES} / 1440.0",
}
BACKFILL = """
UPDATE board_cards AS card SET added_by_sync = true
WHERE card.id NOT IN (
    SELECT id FROM (
        SELECT id, created_at, max(created_at) OVER (
            PARTITION BY profile_id ORDER BY id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS newest_before
        FROM board_cards
    ) AS ordered
    WHERE newest_before > created_at
) AND EXISTS (
    SELECT 1 FROM {table} AS item
    JOIN sync_runs AS run ON run.profile_id = item.profile_id AND run.platform = '{platform}'
    WHERE item.profile_id = card.profile_id
        AND item.igdb_id = card.igdb_id
        {matched_by_sync}
        AND item.first_seen_at <= card.created_at
        AND run.status = 'completed'
        AND {run_is_short}
        AND card.created_at BETWEEN run.started_at AND run.finished_at
)
"""


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("added_by_sync", sa.Boolean(), nullable=False, server_default=sa.false()))
    run_is_short = RUN_IS_SHORT[op.get_bind().dialect.name]
    for platform, table, matched_by_sync in SOURCES:
        backfill = BACKFILL.format(
            platform=platform, table=table, matched_by_sync=matched_by_sync, run_is_short=run_is_short
        )
        op.execute(backfill)


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "added_by_sync")
