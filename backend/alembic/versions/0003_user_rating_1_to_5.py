"""Convert personal ratings from IGDB's 0-100 scale to a 1-5 scale."""

from alembic import op

revision = "0003_user_rating_1_to_5"
down_revision = "0002_match_method"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE board_cards "
        "SET user_rating = CASE "
        "WHEN ROUND(1 + user_rating * 4.0 / 100.0) < 1 THEN 1 "
        "WHEN ROUND(1 + user_rating * 4.0 / 100.0) > 5 THEN 5 "
        "ELSE CAST(ROUND(1 + user_rating * 4.0 / 100.0) AS INTEGER) END "
        "WHERE user_rating IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("UPDATE board_cards SET user_rating = (user_rating - 1) * 25 WHERE user_rating IS NOT NULL")
