"""Yearly goals on the profile: games to finish and platinums to earn per year (NULL: no goal)."""

import sqlalchemy as sa

from alembic import op

revision = "0018_goals"
down_revision = "0017_drop_steam_schema_failures"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("profiles", sa.Column("goal_finished_per_year", sa.Integer))
    op.add_column("profiles", sa.Column("goal_platinums_per_year", sa.Integer))


def downgrade() -> None:
    with op.batch_alter_table("profiles") as batch:
        batch.drop_column("goal_platinums_per_year")
        batch.drop_column("goal_finished_per_year")
