"""A Playing status after Owned on every board that has none (matched by name, ignoring case)."""

import sqlalchemy as sa

from alembic import op

revision = "0025_playing_status"
down_revision = "0024_sync_progress"
branch_labels = None
depends_on = None

STEP = 1024


def upgrade() -> None:
    conn = op.get_bind()
    for (profile_id,) in conn.execute(sa.text("SELECT id FROM profiles")).fetchall():
        rows = conn.execute(
            sa.text("SELECT id, name, position FROM board_columns WHERE profile_id = :p ORDER BY position"),
            {"p": profile_id},
        ).fetchall()
        if any(name.strip().lower() == "playing" for _, name, _ in rows):
            continue
        owned = next((position for _, name, position in rows if name.strip().lower() == "owned"), None)
        if owned is None:  # no Owned to follow: append at the end
            new_position = (rows[-1][2] + STEP) if rows else STEP
        else:
            new_position = owned + STEP
            # Shift the later columns up by one step, last first, so the unique position never collides.
            for column_id, _, position in reversed(rows):
                if position > owned:
                    conn.execute(
                        sa.text("UPDATE board_columns SET position = :pos WHERE id = :id"),
                        {"pos": position + STEP, "id": column_id},
                    )
        conn.execute(
            sa.text(
                "INSERT INTO board_columns (profile_id, name, position, created_at)"
                " VALUES (:p, 'Playing', :pos, CURRENT_TIMESTAMP)"
            ),
            {"p": profile_id, "pos": new_position},
        )


def downgrade() -> None:
    """Remove each board's empty Playing status; one that holds games is kept (it is the owner's data)."""
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "DELETE FROM board_columns WHERE lower(trim(name)) = 'playing'"
            " AND NOT EXISTS (SELECT 1 FROM board_cards WHERE board_cards.column_id = board_columns.id)"
        )
    )
