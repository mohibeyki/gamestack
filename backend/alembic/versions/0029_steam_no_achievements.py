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

    op.execute(
        "UPDATE steam_library_items SET achievements_playtime = NULL "
        "WHERE achievements_total IS NULL AND achievements_playtime IS NOT NULL"
    )


def downgrade() -> None:
    with op.batch_alter_table("steam_library_items") as batch:
        batch.drop_column("no_achievements")
