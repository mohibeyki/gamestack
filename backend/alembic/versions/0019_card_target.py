"""A per-game target on the card ("beat" or "complete"), kept on dismissed games like notes and rating."""

import sqlalchemy as sa

from alembic import op

revision = "0019_card_target"
down_revision = "0018_goals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("board_cards", sa.Column("target", sa.String(10)))
    op.add_column("dismissed_games", sa.Column("target", sa.String(10)))


def downgrade() -> None:
    with op.batch_alter_table("dismissed_games") as batch:
        batch.drop_column("target")
    with op.batch_alter_table("board_cards") as batch:
        batch.drop_column("target")
