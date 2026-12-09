"""ephemeral_state: short-lived shared state (sign-in flows, one-time codes, replay guards, cached tokens)."""

import sqlalchemy as sa

from alembic import op

revision = "0034_ephemeral_state"
down_revision = "0033_xbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ephemeral_state",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("value", sa.Text),
        sa.Column("hits", sa.Integer, nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ephemeral_state_expires_at", "ephemeral_state", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_ephemeral_state_expires_at", table_name="ephemeral_state")
    op.drop_table("ephemeral_state")
