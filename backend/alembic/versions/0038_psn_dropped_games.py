import re

import sqlalchemy as sa

from alembic import op

revision = "0038_psn_dropped_games"
down_revision = "0037_app_access"
branch_labels = None
depends_on = None

OLD_WORDS = re.compile(r"\b(theme|avatars?|trial)\b", re.IGNORECASE)
NON_GAME_WORDS = re.compile(
    r"\b(demo|beta|trial version|free trial|trial edition|test server|stage server|public test|playtest|benchmark|"
    r"dynamic theme|(theme|avatar)s? (set|pack|bundle)|soundtrack|season pass)\b|\b(theme|avatars?|trial)\W*$",
    re.IGNORECASE,
)
SYMBOLS = re.compile(r"[™®©]")
PLATFORM_TAG = re.compile(r"\s*(?:[-–—:]\s*)?\(?\s*PS[45](?:\s*(?:&|and|/|,|\+)\s*PS[45])*\s*\)?\s*$", re.IGNORECASE)
NON_GAME_CATEGORIES = ("app", "nongame", "media")

items = sa.table(
    "psn_library_items",
    sa.column("profile_id", sa.Integer),
    sa.column("title_id", sa.String),
    sa.column("source_title", sa.String),
    sa.column("app_type", sa.String),
    sa.column("igdb_id", sa.Integer),
    sa.column("raw_data", sa.JSON),
)


def _clean(title: str) -> str:
    name = " ".join(SYMBOLS.sub("", title).split())
    while (stripped := PLATFORM_TAG.sub("", name).strip()) and stripped != name:
        name = stripped
    return name


def _dropped_by_name_only(title: str, raw_data: dict | None) -> bool:
    name = _clean(title)
    categories = [str(t.get("category") or "") for t in (raw_data or {}).get("titles") or []]
    return (
        bool(OLD_WORDS.search(name))
        and not NON_GAME_WORDS.search(name)
        and not any(word in category for category in categories for word in NON_GAME_CATEGORIES)
    )


def upgrade() -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(items.c.profile_id, items.c.title_id, items.c.source_title, items.c.raw_data).where(
            items.c.app_type == "other", items.c.igdb_id.is_(None)
        )
    ).all()
    for row in rows:
        if _dropped_by_name_only(row.source_title, row.raw_data):
            connection.execute(
                items.update()
                .where(items.c.profile_id == row.profile_id, items.c.title_id == row.title_id)
                .values(app_type="game")
            )


def downgrade() -> None:
    pass
