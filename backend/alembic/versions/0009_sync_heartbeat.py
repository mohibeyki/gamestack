"""Sync run heartbeat, so a run is only called stale when it stopped reporting progress."""

import sqlalchemy as sa

from alembic import op

revision = "0009_sync_heartbeat"
down_revision = "0008_gog_library"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sync_runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    with op.batch_alter_table("sync_runs") as batch:
        batch.drop_column("heartbeat_at")
