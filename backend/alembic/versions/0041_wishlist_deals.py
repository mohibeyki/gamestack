import sqlalchemy as sa

from alembic import op

revision = "0041_wishlist_deals"
down_revision = "0040_play_next_snooze"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("board_cards", sa.Column("target_price_cents", sa.Integer(), nullable=True))
    op.add_column("dismissed_games", sa.Column("target_price_cents", sa.Integer(), nullable=True))
    op.create_table(
        "steam_prices",
        sa.Column(
            "igdb_id",
            sa.Integer(),
            sa.ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("app_id", sa.String(32), nullable=True),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("final_cents", sa.Integer(), nullable=True),
        sa.Column("original_cents", sa.Integer(), nullable=True),
        sa.Column("discount_pct", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("formatted_final", sa.String(40), nullable=True),
        sa.Column("formatted_original", sa.String(40), nullable=True),
        sa.Column("discount_ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lowest_cents", sa.Integer(), nullable=True),
        sa.Column("lowest_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tracked_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("steam_prices")
    for table in ("board_cards", "dismissed_games"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("target_price_cents")
