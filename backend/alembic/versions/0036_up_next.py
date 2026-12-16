"""board_cards.up_next_position: the Up Next queue."""

import sqlalchemy as sa

from alembic import op

revision = "0036_up_next"
down_revision = "0035_resumable_sync_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("board_cards", sa.Column("up_next_position", sa.Integer))


def downgrade() -> None:
    with op.batch_alter_table("board_cards") as batch:
        batch.drop_column("up_next_position")
