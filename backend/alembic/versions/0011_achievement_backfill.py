import sqlalchemy as sa

from alembic import op

revision = "0011_achievement_backfill"
down_revision = "0010_achievements"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "steam_schema_failures",
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("failures", sa.Integer, nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.execute("UPDATE steam_library_items SET achievements_playtime = NULL")


def downgrade() -> None:

    op.drop_table("steam_schema_failures")
