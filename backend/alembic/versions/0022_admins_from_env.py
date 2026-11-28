"""Admins now come from GAMESTACK_ADMINS, so the stored is_admin flag goes.

Downgrading adds the column back with every user a non-admin.
"""

import sqlalchemy as sa

from alembic import op

revision = "0022_admins_from_env"
down_revision = "0021_linked_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("is_admin")


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()))
