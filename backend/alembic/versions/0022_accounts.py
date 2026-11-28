"""Accounts: users with linked Discord and Steam sign-ins, sessions, invites, and an owner on every profile.

`profiles.user_id` is NULL until the profile is claimed (`just claim`). Profile names become unique per owner
instead of globally (0023 drops names altogether). The revision id is the one the unreleased 0020-0022 chain ended
on, so a database already at that head needs nothing; one left at 0020 or 0021 is unsupported (restore its
`.bak-<revision>` backup and upgrade from there).
"""

import sqlalchemy as sa

from alembic import op

revision = "0022_admins_from_env"
down_revision = "0019_card_target"
branch_labels = None
depends_on = None

# Lets batch mode find the unnamed UNIQUE constraint SQLite kept from the original CREATE TABLE.
_NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("display_name", sa.String(100), nullable=False),
        sa.Column("avatar_url", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "sessions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_table(
        "discord_accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("discord_id", sa.String(32), nullable=False, unique=True),
        sa.Column("username", sa.String(100), nullable=False),
        sa.Column("avatar", sa.String(100)),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "steam_accounts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("steam_id", sa.String(20), nullable=False, unique=True),
        sa.Column("persona_name", sa.String(100), nullable=False),
        sa.Column("avatar_url", sa.String(500)),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "invites",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("used_at", sa.DateTime(timezone=True)),
    )
    with op.batch_alter_table("profiles", naming_convention=_NAMING) as batch:
        batch.add_column(sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", name="fk_profiles_user_id")))
        batch.drop_constraint("uq_profiles_name_key", type_="unique")
        batch.create_unique_constraint("uq_profile_user_name_key", ["user_id", "name_key"])
        batch.create_index("ix_profiles_user_id", ["user_id"])


def downgrade() -> None:
    with op.batch_alter_table("profiles", naming_convention=_NAMING) as batch:
        batch.drop_index("ix_profiles_user_id")
        batch.drop_constraint("uq_profile_user_name_key", type_="unique")
        batch.drop_column("user_id")
        batch.create_unique_constraint("uq_profiles_name_key", ["name_key"])
    for table in ("invites", "steam_accounts", "discord_accounts", "sessions", "users"):
        op.drop_table(table)
