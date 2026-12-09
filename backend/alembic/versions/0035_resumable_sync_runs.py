"""sync_runs: resumable state, a lease for the one driver of a run, and one active run per profile and store."""

import sqlalchemy as sa

from alembic import op

revision = "0035_resumable_sync_runs"
down_revision = "0034_ephemeral_state"
branch_labels = None
depends_on = None

ACTIVE = "status IN ('queued', 'running')"


def upgrade() -> None:
    op.add_column("sync_runs", sa.Column("state", sa.JSON, nullable=False, server_default="{}"))
    op.add_column("sync_runs", sa.Column("lease_until", sa.DateTime(timezone=True)))
    op.add_column("sync_runs", sa.Column("lease_token", sa.String(32)))
    op.add_column("sync_runs", sa.Column("attempts", sa.Integer, nullable=False, server_default="0"))
    op.execute(
        sa.text(
            "UPDATE sync_runs SET status = 'failed', error_message = 'Interrupted by an update', "
            f"finished_at = CURRENT_TIMESTAMP WHERE {ACTIVE}"
        )
    )
    op.create_index(
        "uq_sync_runs_active",
        "sync_runs",
        ["profile_id", "platform"],
        unique=True,
        sqlite_where=sa.text(ACTIVE),
        postgresql_where=sa.text(ACTIVE),
    )


def downgrade() -> None:
    op.drop_index("uq_sync_runs_active", table_name="sync_runs")
    with op.batch_alter_table("sync_runs") as batch:
        batch.drop_column("attempts")
        batch.drop_column("lease_token")
        batch.drop_column("lease_until")
        batch.drop_column("state")
