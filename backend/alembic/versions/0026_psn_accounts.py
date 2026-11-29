"""psn_accounts: the PlayStation Network account connected to a user (a connection, not a sign-in method)."""

import sqlalchemy as sa

from alembic import op

revision = "0026_psn_accounts"
down_revision = "0025_playing_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "psn_accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("psn_account_id", sa.String(32), nullable=False, unique=True),
        sa.Column("online_id", sa.String(100), nullable=False),
        sa.Column("avatar_url", sa.String(500)),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("psn_accounts")
