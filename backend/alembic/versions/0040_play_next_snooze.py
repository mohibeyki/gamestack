import sqlalchemy as sa

from alembic import op

revision = "0040_play_next_snooze"
down_revision = "0039_added_by_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("board_cards", sa.Column("snoozed_until", sa.Date(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("board_cards") as batch:
        batch.drop_column("snoozed_until")
