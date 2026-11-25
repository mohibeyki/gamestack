"""IGDB time to beat (seconds) on the shared game catalog."""

import sqlalchemy as sa

from alembic import op

revision = "0012_time_to_beat"
down_revision = "0011_achievement_backfill"
branch_labels = None
depends_on = None

COLUMNS = ("ttb_hastily", "ttb_normally", "ttb_completely", "ttb_count")


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("igdb_games", sa.Column(name, sa.Integer))
    op.add_column("igdb_games", sa.Column("ttb_checked_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    with op.batch_alter_table("igdb_games") as batch:
        batch.drop_column("ttb_checked_at")
        for name in COLUMNS:
            batch.drop_column(name)
