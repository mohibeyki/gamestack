"""Drop the Steam schema failure table: a failed fetch is now an empty row in steam_app_schemas, retried after a day."""

import sqlalchemy as sa

from alembic import op

revision = "0017_drop_steam_schema_failures"
down_revision = "0016_drop_sync_heartbeat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("steam_schema_failures")


def downgrade() -> None:
    op.create_table(
        "steam_schema_failures",
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("failures", sa.Integer, nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
    )
