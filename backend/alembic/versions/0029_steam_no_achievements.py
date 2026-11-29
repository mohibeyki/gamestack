"""steam_library_items.no_achievements: Steam said, at the last check, that the app has no achievements."""

import sqlalchemy as sa

from alembic import op

revision = "0029_steam_no_achievements"
down_revision = "0028_hidden_cards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "steam_library_items", sa.Column("no_achievements", sa.Boolean, nullable=False, server_default=sa.false())
    )
    # Games checked before the flag existed and found without achievements are asked once more, so Steam's answer
    # can be recorded; the sync's own call limit spreads this over the next syncs.
    op.execute(
        "UPDATE steam_library_items SET achievements_playtime = NULL "
        "WHERE achievements_total IS NULL AND achievements_playtime IS NOT NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table("steam_library_items") as batch:
        batch.drop_column("no_achievements")
