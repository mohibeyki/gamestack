"""PlayStation items: which lists they came from, PS Plus, and trophy progress."""

import sqlalchemy as sa

from alembic import op

revision = "0006_psn_sources_trophies"
down_revision = "0005_psn_library"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("psn_library_items", sa.Column("sources", sa.String(60), nullable=False, server_default=""))
    op.add_column("psn_library_items", sa.Column("ps_plus", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("psn_library_items", sa.Column("trophy_progress", sa.Integer))
    op.add_column("psn_library_items", sa.Column("platinum", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("psn_library_items", sa.Column("last_trophy_at", sa.DateTime(timezone=True)))
    # Everything synced before this came from the played-games list.
    op.execute("UPDATE psn_library_items SET sources = 'played' WHERE sources = ''")


def downgrade() -> None:
    with op.batch_alter_table("psn_library_items") as batch:
        for column in ("last_trophy_at", "platinum", "trophy_progress", "ps_plus", "sources"):
            batch.drop_column(column)
