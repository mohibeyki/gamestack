"""Record how a Steam source row was matched to IGDB."""

import sqlalchemy as sa

from alembic import op

revision = "0002_match_method"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("steam_library_items")}
    if "match_method" not in columns:
        op.add_column("steam_library_items", sa.Column("match_method", sa.String(length=30), nullable=True))
    op.execute(
        "UPDATE steam_library_items SET match_method = 'legacy' WHERE igdb_id IS NOT NULL AND match_method IS NULL"
    )


def downgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("steam_library_items")}
    if "match_method" in columns:
        op.drop_column("steam_library_items", "match_method")
