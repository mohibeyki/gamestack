"""board_cards.hidden: games the owner hid. They keep their status and leave every list except the Hidden tab."""

import sqlalchemy as sa

from alembic import op

revision = "0028_hidden_cards"
down_revision = "0027_trophy_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("board_cards", sa.Column("hidden", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("board_cards") as batch:
        batch.drop_column("hidden")
