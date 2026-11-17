"""Multi-user: per-user boards, Steam libraries, sync history and credentials.

Existing single-user data is assigned to the user named by DEFAULT_USER (default "local"). The IGDB
catalog tables stay shared. Tables whose keys change are rebuilt (create new, copy, drop old, rename)
because that works the same on SQLite and PostgreSQL.
"""

from datetime import datetime, timezone

import sqlalchemy as sa

from alembic import op
from app.config import get_settings

revision = "0004_multi_user"
down_revision = "0003_user_rating_1_to_5"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
USER_FK = lambda: sa.ForeignKey("users.id", ondelete="CASCADE")  # noqa: E731


def _copy(table: str, columns: list[str], user_id: int) -> None:
    cols = ", ".join(columns)
    op.execute(
        sa.text(f"INSERT INTO {table}__new (user_id, {cols}) SELECT :uid, {cols} FROM {table}").bindparams(uid=user_id)
    )


def _reset_sequence(table: str) -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}__new', 'id'), COALESCE((SELECT MAX(id) FROM {table}__new), 0) + 1, false)"
        )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("external_id", sa.String(255), nullable=False, unique=True),
        sa.Column("created_at", TS, nullable=False),
    )
    owner = (get_settings().default_user.strip().casefold()) or "local"
    bind = op.get_bind()
    bind.execute(
        sa.text("INSERT INTO users (external_id, created_at) VALUES (:e, :t)").bindparams(
            e=owner, t=datetime.now(timezone.utc)
        )
    )
    uid = bind.execute(sa.text("SELECT id FROM users WHERE external_id = :e").bindparams(e=owner)).scalar_one()

    op.create_table(
        "board_columns__new",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, USER_FK(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("user_id", "position", name="uq_board_column_user_position"),
    )
    op.create_table(
        "board_cards__new",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, USER_FK(), nullable=False),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), nullable=False),
        sa.Column("column_id", sa.Integer, sa.ForeignKey("board_columns__new.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("notes", sa.Text, nullable=False),
        sa.Column("user_rating", sa.Integer),
        sa.Column("finish_date", sa.Date),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("user_id", "igdb_id", name="uq_board_card_user_game"),
    )
    op.create_table(
        "steam_library_items__new",
        sa.Column("user_id", sa.Integer, USER_FK(), primary_key=True),
        sa.Column("app_id", sa.String(32), primary_key=True),
        sa.Column("source_title", sa.String(500), nullable=False),
        sa.Column("app_type", sa.String(30), nullable=False),
        sa.Column("igdb_id", sa.Integer, sa.ForeignKey("igdb_games.igdb_id", ondelete="SET NULL")),
        sa.Column("match_method", sa.String(30)),
        sa.Column("playtime_forever", sa.Integer),
        sa.Column("playtime_2weeks", sa.Integer),
        sa.Column("last_played_at", TS),
        sa.Column("raw_data", sa.JSON, nullable=False),
        sa.Column("first_seen_at", TS, nullable=False),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_table(
        "sync_runs__new",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, USER_FK(), nullable=False),
        sa.Column("platform", sa.String(40), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS),
        sa.Column("summary", sa.JSON, nullable=False),
        sa.Column("error_message", sa.Text),
    )
    op.create_table(
        "integration_credentials__new",
        sa.Column("user_id", sa.Integer, USER_FK(), primary_key=True),
        sa.Column("platform", sa.String(40), primary_key=True),
        sa.Column("encrypted_payload", sa.Text, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )

    _copy("board_columns", ["id", "name", "position", "created_at"], uid)
    _copy(
        "board_cards",
        ["id", "igdb_id", "column_id", "position", "notes", "user_rating", "finish_date", "created_at", "updated_at"],
        uid,
    )
    _copy(
        "steam_library_items",
        [
            "app_id", "source_title", "app_type", "igdb_id", "match_method", "playtime_forever",
            "playtime_2weeks", "last_played_at", "raw_data", "first_seen_at", "last_seen_at", "updated_at",
        ],
        uid,
    )  # fmt: skip
    _copy("sync_runs", ["id", "platform", "status", "started_at", "finished_at", "summary", "error_message"], uid)
    _copy("integration_credentials", ["platform", "encrypted_payload", "updated_at"], uid)
    for table in ("board_columns", "board_cards", "sync_runs"):
        _reset_sequence(table)

    # Children before parents.
    for table in ("board_cards", "board_columns", "steam_library_items", "sync_runs", "integration_credentials"):
        op.drop_table(table)
    for table in ("board_columns", "board_cards", "steam_library_items", "sync_runs", "integration_credentials"):
        op.rename_table(f"{table}__new", table)

    op.create_index("ix_board_columns_user_id", "board_columns", ["user_id"])
    op.create_index("ix_board_columns_position", "board_columns", ["position"])
    op.create_index("ix_board_cards_user_id", "board_cards", ["user_id"])
    op.create_index("ix_board_cards_igdb_id", "board_cards", ["igdb_id"])
    op.create_index("ix_board_cards_column_id", "board_cards", ["column_id"])
    op.create_index("ix_board_cards_column_position", "board_cards", ["column_id", "position"])
    op.create_index("ix_steam_library_items_source_title", "steam_library_items", ["source_title"])
    op.create_index("ix_steam_library_items_app_type", "steam_library_items", ["app_type"])
    op.create_index("ix_steam_library_items_igdb_id", "steam_library_items", ["igdb_id"])
    op.create_index("ix_sync_runs_user_id", "sync_runs", ["user_id"])
    op.create_index("ix_sync_runs_platform", "sync_runs", ["platform"])
    op.create_index("ix_sync_runs_status", "sync_runs", ["status"])


def downgrade() -> None:
    raise NotImplementedError(
        "Downgrading from multi-user would merge every user's data into one board. "
        "Restore a backup taken before the upgrade instead."
    )
