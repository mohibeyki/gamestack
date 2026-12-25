import sqlalchemy as sa

from alembic import op

revision = "0037_app_access"
down_revision = "0036_up_next"
branch_labels = None
depends_on = None


def _time(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _user(nullable: bool = False) -> sa.Column:
    return sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "oauth_clients",
        sa.Column("client_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("redirect_uris", sa.JSON, nullable=False),
        _time("created_at"),
        _time("last_used_at", nullable=True),
    )
    op.create_table(
        "oauth_grants",
        sa.Column("id", sa.Integer, primary_key=True),
        _user(),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("client_name", sa.String(100), nullable=False),
        sa.Column("redirect_host", sa.String(500), nullable=True),
        sa.Column("scopes", sa.String(100), nullable=False),
        _time("created_at"),
        _time("last_used_at", nullable=True),
    )
    op.create_index("ix_oauth_grants_user_id", "oauth_grants", ["user_id"])
    op.create_table(
        "oauth_tokens",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("grant_id", sa.Integer, sa.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scopes", sa.String(100), nullable=False),
        _time("expires_at"),
        _time("used_at", nullable=True),
    )
    op.create_index("ix_oauth_tokens_grant_id", "oauth_tokens", ["grant_id"])
    op.create_index("ix_oauth_tokens_expires_at", "oauth_tokens", ["expires_at"])
    op.create_table(
        "app_changes",
        sa.Column("id", sa.Integer, primary_key=True),
        _user(nullable=True),
        sa.Column("app_name", sa.String(100), nullable=False),
        sa.Column("tool", sa.String(40), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        _time("created_at"),
    )
    op.create_index("ix_app_changes_user", "app_changes", ["user_id", "id"])


def downgrade() -> None:
    for table in ("app_changes", "oauth_tokens", "oauth_grants", "oauth_clients"):
        op.drop_table(table)
