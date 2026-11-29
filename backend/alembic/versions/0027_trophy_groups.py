"""trophy_groups: the names and icons of PlayStation trophy groups (base game and DLC packs)."""

import sqlalchemy as sa

from alembic import op

revision = "0027_trophy_groups"
down_revision = "0026_psn_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trophy_groups",
        sa.Column("np_communication_id", sa.String(32), primary_key=True),
        sa.Column("group_id", sa.String(20), primary_key=True),
        sa.Column("name", sa.String(500)),
        sa.Column("icon_url", sa.String(1000)),
    )


def downgrade() -> None:
    op.drop_table("trophy_groups")
