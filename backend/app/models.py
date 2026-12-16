from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    false,
    select,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(value: datetime | None) -> datetime | None:
    """Naive datetimes are UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def iso_utc(value: datetime | None) -> str | None:
    """API timestamp: ISO 8601 in UTC with an explicit offset, e.g. 2026-11-25T02:51:07.037487+00:00."""
    value = aware(value)
    return value.astimezone(timezone.utc).isoformat() if value else None


class User(Base):
    """An account. Signs in with a linked Discord and/or Steam identity (see DiscordAccount, SteamAccount)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DiscordAccount(Base):
    """A Discord identity linked to a user (at most one per user, and each Discord id belongs to one user)."""

    __tablename__ = "discord_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    discord_id: Mapped[str] = mapped_column(String(32), unique=True)
    username: Mapped[str] = mapped_column(String(100))
    avatar: Mapped[str | None] = mapped_column(String(100))  # Discord's avatar hash
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PsnAccount(Base):
    """A PlayStation Network account (Sony's accountId) connected to a user. Not a sign-in method: it is only
    recorded so that one PSN account belongs to one Gamestack account. Removed when PlayStation is disconnected."""

    __tablename__ = "psn_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    psn_account_id: Mapped[str] = mapped_column(String(32), unique=True)
    online_id: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GogAccount(Base):
    """A GOG account (GOG's user id) connected to a user. Not a sign-in method: it is only recorded so that one GOG
    account belongs to one Gamestack account. Removed when GOG is disconnected."""

    __tablename__ = "gog_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    gog_user_id: Mapped[str] = mapped_column(String(32), unique=True)
    username: Mapped[str] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NintendoAccount(Base):
    """A Nintendo Account (its id) connected to a user. Not a sign-in method: it is only recorded so that one Nintendo
    account belongs to one Gamestack account. Removed when Nintendo is disconnected."""

    __tablename__ = "nintendo_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    nintendo_account_id: Mapped[str] = mapped_column(String(64), unique=True)
    nickname: Mapped[str] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class XboxAccount(Base):
    """An Xbox identity (xuid, proven by the Microsoft sign-in) linked to a user: a sign-in method like Discord and
    Steam. The tokens that read the Xbox library are stored per profile as credentials."""

    __tablename__ = "xbox_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    xuid: Mapped[str] = mapped_column(String(20), unique=True)
    gamertag: Mapped[str] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SteamAccount(Base):
    """A Steam identity (SteamID64, proven by Steam's OpenID sign-in) linked to a user."""

    __tablename__ = "steam_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    steam_id: Mapped[str] = mapped_column(String(20), unique=True)
    persona_name: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invite(Base):
    """A single-use link that lets one new person create an account. Only the SHA-256 of the token is stored."""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    """A browser sign-in. Only the SHA-256 of the cookie token is stored, never the token."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Profile(Base):
    """An account's library (board, store items, credentials). One per user; user_id is NULL until it is claimed
    (see app.claim). The table keeps its name, and every library table keeps its profile_id."""

    __tablename__ = "profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Yearly targets set on the Goals page; NULL means no goal.
    goal_finished_per_year: Mapped[int | None] = mapped_column(Integer)
    goal_platinums_per_year: Mapped[int | None] = mapped_column(Integer)


class IGDBGame(Base):
    __tablename__ = "igdb_games"

    igdb_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(500), index=True)
    slug: Mapped[str | None] = mapped_column(String(500), index=True)
    cover_url: Mapped[str | None] = mapped_column(Text)
    aggregated_rating: Mapped[float | None] = mapped_column(Float)
    release_date: Mapped[date | None] = mapped_column(Date)
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # IGDB time to beat in seconds (game_time_to_beats): rushing, the main story, everything. NULL when IGDB has
    # no figure. `ttb_checked_at` is when IGDB was last asked (NULL: never), so unknown games are not asked again
    # at every opportunity. Kept apart from raw_data, which a refresh of the game record replaces.
    ttb_hastily: Mapped[int | None] = mapped_column(Integer)
    ttb_normally: Mapped[int | None] = mapped_column(Integer)
    ttb_completely: Mapped[int | None] = mapped_column(Integer)
    ttb_count: Mapped[int | None] = mapped_column(Integer)
    ttb_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GameRelationship(Base):
    __tablename__ = "game_relationships"
    __table_args__ = (UniqueConstraint("parent_igdb_id", "child_igdb_id", "kind", name="uq_game_relationship"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_igdb_id: Mapped[int] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), index=True)
    child_igdb_id: Mapped[int] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), default="dlc")


class BoardColumn(Base):
    __tablename__ = "board_columns"
    __table_args__ = (UniqueConstraint("profile_id", "position", name="uq_board_column_profile_position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    cards: Mapped[list["BoardCard"]] = relationship(
        back_populates="column", cascade="all, delete-orphan", order_by="BoardCard.position"
    )


class BoardCard(Base):
    __tablename__ = "board_cards"
    __table_args__ = (
        UniqueConstraint("profile_id", "igdb_id", name="uq_board_card_profile_game"),
        Index("ix_board_cards_column_position", "column_id", "position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    igdb_id: Mapped[int] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), index=True)
    column_id: Mapped[int] = mapped_column(ForeignKey("board_columns.id", ondelete="RESTRICT"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    user_rating: Mapped[int | None] = mapped_column(Integer)
    finish_date: Mapped[date | None] = mapped_column(Date)
    target: Mapped[str | None] = mapped_column(String(10))  # "beat", "complete" or "endless"
    # A hidden game keeps its status but is left out of every list, count and statistic except the Library's
    # Hidden tab and the game's own page (see `visible_cards` and `excluded_igdb_ids`).
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    up_next_position: Mapped[int | None] = mapped_column(Integer)  # 1-based Up Next place
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    game: Mapped[IGDBGame] = relationship()
    column: Mapped[BoardColumn] = relationship(back_populates="cards")


class DismissedGame(Base):
    """A game the profile removed from its library. Store syncs and the Steam wishlist do not re-add it.

    Adding it again on purpose (search, IGDB id, CSV import, matching a store item by hand) deletes this row.
    The card's personal fields are kept so that re-adding restores them.
    """

    __tablename__ = "dismissed_games"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    igdb_id: Mapped[int] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), primary_key=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    user_rating: Mapped[int | None] = mapped_column(Integer)
    finish_date: Mapped[date | None] = mapped_column(Date)
    target: Mapped[str | None] = mapped_column(String(10))
    dismissed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # When the card was first added, so that adding the game again does not reset its "added" date.
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def dismissed_igdb_ids(profile_id: int):
    """A select of the igdb ids the profile removed from its library, for `not_in` filters."""
    return select(DismissedGame.igdb_id).where(DismissedGame.profile_id == profile_id)


def visible_cards(profile_id: int):
    """The where clause for the profile's cards that are not hidden: every list, count and statistic of cards uses
    it instead of a bare `BoardCard.profile_id == ...` (only the Library's Hidden tab and exports want them all)."""
    return and_(BoardCard.profile_id == profile_id, BoardCard.hidden.is_(False))


def excluded_igdb_ids(profile_id: int):
    """A select of the igdb ids that are out of the profile's lists: games it removed from its library and games
    it hid. Lists of games without a card of their own (achievements, activity, year in review) use it with
    `not_in`, so a removed or hidden game shows up nowhere."""
    hidden = select(BoardCard.igdb_id).where(BoardCard.profile_id == profile_id, BoardCard.hidden.is_(True))
    return dismissed_igdb_ids(profile_id).union(hidden)


class SteamLibraryItem(Base):
    __tablename__ = "steam_library_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_title: Mapped[str] = mapped_column(String(500), index=True)
    app_type: Mapped[str] = mapped_column(String(30), default="game", index=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    match_method: Mapped[str | None] = mapped_column(String(30))
    playtime_forever: Mapped[int | None] = mapped_column(Integer)
    playtime_2weeks: Mapped[int | None] = mapped_column(Integer)
    last_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Achievements are NULL for games without any (or not fetched yet). They are fetched again only when
    # the playtime differs from `achievements_playtime`, the playtime at the last successful check.
    achievements_earned: Mapped[int | None] = mapped_column(Integer)
    achievements_total: Mapped[int | None] = mapped_column(Integer)
    last_achievement_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    achievements_playtime: Mapped[int | None] = mapped_column(Integer)
    # True only when Steam answered, at the last check, that the app has no achievements (see completion.py for what
    # that means for a game); never set by a failed, private or unclear answer, cleared once achievements show up.
    no_achievements: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SteamWishlistItem(Base):
    """One game on the profile's Steam wishlist, as of the last complete wishlist fetch. Kept apart from
    `steam_library_items` so wishlisted games are never mistaken for owned ones (no stores, playtime or
    "Unmatched titles" entry). Rows for games that left the wishlist are removed by the next sync; the board
    cards the wishlist created are never touched."""

    __tablename__ = "steam_wishlist_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    priority: Mapped[int | None] = mapped_column(Integer)
    date_added: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PSNLibraryItem(Base):
    """One row per PlayStation game concept, so the PS4 and PS5 versions of a game are a single item."""

    __tablename__ = "psn_library_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    title_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_title: Mapped[str] = mapped_column(String(500), index=True)
    platforms: Mapped[str] = mapped_column(String(40), default="")
    app_type: Mapped[str] = mapped_column(String(30), default="game", index=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    match_method: Mapped[str | None] = mapped_column(String(30))
    playtime_forever: Mapped[int | None] = mapped_column(Integer)
    play_count: Mapped[int | None] = mapped_column(Integer)
    first_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    image_url: Mapped[str | None] = mapped_column(String(1000))
    # Which PlayStation lists the game was seen in: purchased, played, trophies (comma-separated).
    sources: Mapped[str] = mapped_column(String(60), default="", server_default="")
    ps_plus: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    trophy_progress: Mapped[int | None] = mapped_column(Integer)
    platinum: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    last_trophy_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class GOGLibraryItem(Base):
    """One row per owned GOG product. GOG sync stores ownership and titles only (no playtime)."""

    __tablename__ = "gog_library_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_title: Mapped[str] = mapped_column(String(500), index=True)
    app_type: Mapped[str] = mapped_column(String(30), default="game", index=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    match_method: Mapped[str | None] = mapped_column(String(30))
    image_url: Mapped[str | None] = mapped_column(String(1000))
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class NintendoLibraryItem(Base):
    """One row per Nintendo Switch title that has playtime. raw_data["days"] holds the minutes per day; the playtime
    is their sum, so it never shrinks when Nintendo's 12-month window moves on."""

    __tablename__ = "nintendo_library_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    title_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_title: Mapped[str] = mapped_column(String(500), index=True)  # the title id until a name is known
    app_type: Mapped[str] = mapped_column(String(30), default="game", index=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    match_method: Mapped[str | None] = mapped_column(String(30))
    playtime_forever: Mapped[int | None] = mapped_column(Integer)
    first_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    image_url: Mapped[str | None] = mapped_column(String(1000))
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class XboxLibraryItem(Base):
    """One row per Xbox title the account has played (the title history has no owned list). raw_data holds the
    service config id, the devices and `marker`, which says what the stored achievements and playtime were read at."""

    __tablename__ = "xbox_library_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    title_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_title: Mapped[str] = mapped_column(String(500), index=True)
    app_type: Mapped[str] = mapped_column(String(30), default="game", index=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    match_method: Mapped[str | None] = mapped_column(String(30))
    playtime_forever: Mapped[int | None] = mapped_column(Integer)
    last_played_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    image_url: Mapped[str | None] = mapped_column(String(1000))
    achievements_earned: Mapped[int | None] = mapped_column(Integer)
    achievements_total: Mapped[int | None] = mapped_column(Integer)
    last_achievement_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SteamAppSchema(Base):
    """Steam's achievement definitions for one app, shared by every profile (names, icons and global
    percentages are the same for everyone). `achievements` is a list of {api_name, name, description,
    icon_url, icon_locked_url, hidden, percent}; an app without achievements caches an empty list."""

    __tablename__ = "steam_app_schemas"

    app_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    achievements: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Achievement(Base):
    """One achievement (Steam) or trophy (PlayStation) of a profile's store item, with the profile's earned state.

    `item_key` is the store item (Steam app id, PlayStation title id); `game_key` identifies the list of
    achievements itself (the Steam app id, or a PlayStation trophy list id such as NPWR12345_00, of which a
    merged PS4/PS5 item can have several). There is no foreign key to the item tables because they differ per store;
    syncs and profile deletion remove the rows instead.
    """

    __tablename__ = "achievements"
    __table_args__ = (
        UniqueConstraint("profile_id", "store", "game_key", "achievement_id", name="uq_achievement"),
        Index("ix_achievements_item", "profile_id", "store", "item_key"),
        Index("ix_achievements_earned", "profile_id", "earned_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    store: Mapped[str] = mapped_column(String(10))  # "steam", "psn" or "xbox"
    item_key: Mapped[str] = mapped_column(String(64))
    game_key: Mapped[str] = mapped_column(String(64))
    achievement_id: Mapped[str] = mapped_column(String(128))  # Steam api name, or the PlayStation trophy id
    name: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    icon_url: Mapped[str | None] = mapped_column(String(1000))
    icon_locked_url: Mapped[str | None] = mapped_column(String(1000))
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    earned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    earned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rarity: Mapped[float | None] = mapped_column(Float)  # percent of players who earned it, 0-100
    trophy_type: Mapped[str | None] = mapped_column(String(10))  # PlayStation: bronze, silver, gold, platinum
    group_id: Mapped[str | None] = mapped_column(String(20))  # PlayStation trophy group ("default" or a DLC pack)


class TrophyGroup(Base):
    """The name and icon Sony gives one trophy group (the base game's "default" or a DLC pack) of a trophy list.

    Not per profile: a list's groups are the same for everyone. Rewritten whenever the list's trophies are read.
    """

    __tablename__ = "trophy_groups"

    np_communication_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    group_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(500))
    icon_url: Mapped[str | None] = mapped_column(String(1000))


class PlaytimeSnapshot(Base):
    """A store item's cumulative playtime as seen by a sync, written only when it differs from the item's previous
    snapshot (the first one per item is a baseline). Stores report totals only; activity is derived from the
    differences between consecutive snapshots (see activity.py). `igdb_id` is the match at capture time; reads use the
    item's current match when it has one. No foreign keys to the item tables, as with achievements."""

    __tablename__ = "playtime_snapshots"
    __table_args__ = (
        Index("ix_playtime_snapshots_item", "profile_id", "store", "item_key", "id"),
        Index("ix_playtime_snapshots_captured", "profile_id", "captured_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    store: Mapped[str] = mapped_column(String(10))  # "steam", "psn" or "xbox"
    item_key: Mapped[str] = mapped_column(String(64))  # Steam app id, PlayStation title key
    igdb_id: Mapped[int | None] = mapped_column(Integer)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    playtime_minutes: Mapped[int] = mapped_column(Integer)


ACTIVE_RUN_FILTER = "status IN ('queued', 'running')"


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text)
    # What a running sync is doing: a label, and how far along it is where the work can be counted.
    progress_stage: Mapped[str | None] = mapped_column(String(80))
    progress_done: Mapped[int | None] = mapped_column(Integer)
    progress_total: Mapped[int | None] = mapped_column(Integer)
    # Where a resumable sync stands, and who may drive it now (see runs.py).
    state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, server_default="{}")
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(32))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    __table_args__ = (
        Index(
            "uq_sync_runs_active",
            "profile_id",
            "platform",
            unique=True,
            sqlite_where=text(ACTIVE_RUN_FILTER),
            postgresql_where=text(ACTIVE_RUN_FILTER),
        ),
    )


class IntegrationCredential(Base):
    __tablename__ = "integration_credentials"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    platform: Mapped[str] = mapped_column(String(40), primary_key=True)
    encrypted_payload: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class IGDBQueryCache(Base):
    __tablename__ = "igdb_query_cache"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    query_text: Mapped[str] = mapped_column(Text)
    raw_data: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EphemeralState(Base):
    __tablename__ = "ephemeral_state"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    hits: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
