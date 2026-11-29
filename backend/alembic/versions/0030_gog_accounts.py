"""gog_accounts: the GOG account connected to a user (a connection, not a sign-in method)."""

import sqlalchemy as sa

from alembic import op

revision = "0030_gog_accounts"
down_revision = "0029_steam_no_achievements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gog_accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("gog_user_id", sa.String(32), nullable=False, unique=True),
        sa.Column("username", sa.String(100), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("gog_accounts")
