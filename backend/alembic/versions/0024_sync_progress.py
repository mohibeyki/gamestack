"""Sync progress: a stage label and done/total counts on each sync run."""

import sqlalchemy as sa

from alembic import op

revision = "0024_sync_progress"
down_revision = "0023_one_profile_per_account"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("sync_runs") as batch:
        batch.add_column(sa.Column("progress_stage", sa.String(80), nullable=True))
        batch.add_column(sa.Column("progress_done", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("progress_total", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("sync_runs") as batch:
        batch.drop_column("progress_total")
        batch.drop_column("progress_done")
        batch.drop_column("progress_stage")
