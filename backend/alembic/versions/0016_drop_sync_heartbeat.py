"""Drop the sync run heartbeat: one process runs the syncs, so a leftover active run is failed at startup."""

import sqlalchemy as sa

from alembic import op

revision = "0016_drop_sync_heartbeat"
down_revision = "0015_dismissed_games"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sync_runs") as batch:
        batch.drop_column("heartbeat_at")


def downgrade() -> None:
    op.add_column("sync_runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True)))
