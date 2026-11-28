"""Provider-neutral users with linked Discord and Steam accounts, and invites.

`users` keeps only what the app shows (display_name, avatar_url) and an is_admin flag; the Discord id moves to
`discord_accounts` (the first existing user becomes the admin). Downgrading needs every user to have a Discord
account and no Steam account to exist, otherwise it would lose sign-in methods, so it refuses instead.
"""

import sqlalchemy as sa

from alembic import op

revision = "0021_linked_accounts"
down_revision = "0020_accounts"
branch_labels = None
depends_on = None

# Lets batch mode find the unnamed UNIQUE constraint SQLite kept from 0020's CREATE TABLE.
_NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def upgrade() -> None:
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
    op.execute(
        "INSERT INTO discord_accounts (user_id, discord_id, username, avatar, linked_at) "
        "SELECT id, discord_id, username, avatar, created_at FROM users"
    )
    with op.batch_alter_table("users", naming_convention=_NAMING) as batch:
        batch.add_column(sa.Column("display_name", sa.String(100)))
        batch.add_column(sa.Column("avatar_url", sa.String(500)))
        batch.add_column(sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()))
    op.execute(
        "UPDATE users SET display_name = username, avatar_url = CASE WHEN avatar IS NULL THEN NULL ELSE "
        "'https://cdn.discordapp.com/avatars/' || discord_id || '/' || avatar || '.png?size=64' END"
    )
    op.execute("UPDATE users SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM users)")
    with op.batch_alter_table("users", naming_convention=_NAMING) as batch:
        batch.alter_column("display_name", existing_type=sa.String(100), nullable=False)
        batch.drop_constraint("uq_users_discord_id", type_="unique")
        batch.drop_column("discord_id")
        batch.drop_column("username")
        batch.drop_column("avatar")


def downgrade() -> None:
    bind = op.get_bind()
    without_discord = bind.execute(
        sa.text("SELECT COUNT(*) FROM users WHERE id NOT IN (SELECT user_id FROM discord_accounts)")
    ).scalar()
    steam = bind.execute(sa.text("SELECT COUNT(*) FROM steam_accounts")).scalar()
    if without_discord or steam:
        raise RuntimeError(
            "Cannot downgrade past 0021_linked_accounts: it would lose sign-in methods "
            f"({without_discord} account(s) without a Discord account, {steam} linked Steam account(s)). "
            "Delete those accounts and unlink Steam first, or restore a backup taken before the upgrade."
        )
    with op.batch_alter_table("users", naming_convention=_NAMING) as batch:
        batch.add_column(sa.Column("discord_id", sa.String(32)))
        batch.add_column(sa.Column("username", sa.String(100)))
        batch.add_column(sa.Column("avatar", sa.String(100)))
    op.execute(
        "UPDATE users SET "
        "discord_id = (SELECT discord_id FROM discord_accounts WHERE user_id = users.id), "
        "username = (SELECT username FROM discord_accounts WHERE user_id = users.id), "
        "avatar = (SELECT avatar FROM discord_accounts WHERE user_id = users.id)"
    )
    with op.batch_alter_table("users", naming_convention=_NAMING) as batch:
        batch.alter_column("discord_id", existing_type=sa.String(32), nullable=False)
        batch.alter_column("username", existing_type=sa.String(100), nullable=False)
        batch.create_unique_constraint("uq_users_discord_id", ["discord_id"])
        batch.drop_column("display_name")
        batch.drop_column("avatar_url")
        batch.drop_column("is_admin")
    op.drop_table("invites")
    op.drop_table("steam_accounts")
    op.drop_table("discord_accounts")
