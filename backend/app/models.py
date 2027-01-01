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
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def iso_utc(value: datetime | None) -> str | None:
    value = aware(value)
    return value.astimezone(timezone.utc).isoformat() if value else None


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DiscordAccount(Base):
    __tablename__ = "discord_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    discord_id: Mapped[str] = mapped_column(String(32), unique=True)
    username: Mapped[str] = mapped_column(String(100))
    avatar: Mapped[str | None] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PsnAccount(Base):
    __tablename__ = "psn_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    psn_account_id: Mapped[str] = mapped_column(String(32), unique=True)
    online_id: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GogAccount(Base):
    __tablename__ = "gog_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    gog_user_id: Mapped[str] = mapped_column(String(32), unique=True)
    username: Mapped[str] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NintendoAccount(Base):
    __tablename__ = "nintendo_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    nintendo_account_id: Mapped[str] = mapped_column(String(64), unique=True)
    nickname: Mapped[str] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class XboxAccount(Base):
    __tablename__ = "xbox_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    xuid: Mapped[str] = mapped_column(String(20), unique=True)
    gamertag: Mapped[str] = mapped_column(String(100))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SteamAccount(Base):
    __tablename__ = "steam_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    steam_id: Mapped[str] = mapped_column(String(20), unique=True)
    persona_name: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invite(Base):
    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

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
    target: Mapped[str | None] = mapped_column(String(10))
    target_price_cents: Mapped[int | None] = mapped_column(Integer)

    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    up_next_position: Mapped[int | None] = mapped_column(Integer)
    added_by_sync: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    snoozed_until: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    game: Mapped[IGDBGame] = relationship()
    column: Mapped[BoardColumn] = relationship(back_populates="cards")


class DismissedGame(Base):
    __tablename__ = "dismissed_games"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    igdb_id: Mapped[int] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), primary_key=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    user_rating: Mapped[int | None] = mapped_column(Integer)
    finish_date: Mapped[date | None] = mapped_column(Date)
    target: Mapped[str | None] = mapped_column(String(10))
    target_price_cents: Mapped[int | None] = mapped_column(Integer)
    dismissed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    added_by_sync: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


def dismissed_igdb_ids(profile_id: int):
    return select(DismissedGame.igdb_id).where(DismissedGame.profile_id == profile_id)


def visible_cards(profile_id: int):
    return and_(BoardCard.profile_id == profile_id, BoardCard.hidden.is_(False))


def excluded_igdb_ids(profile_id: int):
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

    achievements_earned: Mapped[int | None] = mapped_column(Integer)
    achievements_total: Mapped[int | None] = mapped_column(Integer)
    last_achievement_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    achievements_playtime: Mapped[int | None] = mapped_column(Integer)

    no_achievements: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    raw_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SteamWishlistItem(Base):
    __tablename__ = "steam_wishlist_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    igdb_id: Mapped[int | None] = mapped_column(ForeignKey("igdb_games.igdb_id", ondelete="SET NULL"), index=True)
    priority: Mapped[int | None] = mapped_column(Integer)
    date_added: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SteamPrice(Base):
    __tablename__ = "steam_prices"

    igdb_id: Mapped[int] = mapped_column(
        ForeignKey("igdb_games.igdb_id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    app_id: Mapped[str | None] = mapped_column(String(32))
    country: Mapped[str] = mapped_column(String(2))
    final_cents: Mapped[int | None] = mapped_column(Integer)
    original_cents: Mapped[int | None] = mapped_column(Integer)
    discount_pct: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    formatted_final: Mapped[str | None] = mapped_column(String(40))
    formatted_original: Mapped[str | None] = mapped_column(String(40))
    discount_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lowest_cents: Mapped[int | None] = mapped_column(Integer)
    lowest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tracked_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PSNLibraryItem(Base):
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
    __tablename__ = "nintendo_library_items"

    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True)
    title_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_title: Mapped[str] = mapped_column(String(500), index=True)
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
    __tablename__ = "steam_app_schemas"

    app_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    achievements: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Achievement(Base):
    __tablename__ = "achievements"
    __table_args__ = (
        UniqueConstraint("profile_id", "store", "game_key", "achievement_id", name="uq_achievement"),
        Index("ix_achievements_item", "profile_id", "store", "item_key"),
        Index("ix_achievements_earned", "profile_id", "earned_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    store: Mapped[str] = mapped_column(String(10))
    item_key: Mapped[str] = mapped_column(String(64))
    game_key: Mapped[str] = mapped_column(String(64))
    achievement_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    icon_url: Mapped[str | None] = mapped_column(String(1000))
    icon_locked_url: Mapped[str | None] = mapped_column(String(1000))
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    earned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    earned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rarity: Mapped[float | None] = mapped_column(Float)
    trophy_type: Mapped[str | None] = mapped_column(String(10))
    group_id: Mapped[str | None] = mapped_column(String(20))


class TrophyGroup(Base):
    __tablename__ = "trophy_groups"

    np_communication_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    group_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(500))
    icon_url: Mapped[str | None] = mapped_column(String(1000))


class PlaytimeSnapshot(Base):
    __tablename__ = "playtime_snapshots"
    __table_args__ = (
        Index("ix_playtime_snapshots_item", "profile_id", "store", "item_key", "id"),
        Index("ix_playtime_snapshots_captured", "profile_id", "captured_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id", ondelete="CASCADE"))
    store: Mapped[str] = mapped_column(String(10))
    item_key: Mapped[str] = mapped_column(String(64))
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

    progress_stage: Mapped[str | None] = mapped_column(String(80))
    progress_done: Mapped[int | None] = mapped_column(Integer)
    progress_total: Mapped[int | None] = mapped_column(Integer)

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


class OAuthClient(Base):
    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    redirect_uris: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OAuthGrant(Base):
    __tablename__ = "oauth_grants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(String(64))
    client_name: Mapped[str] = mapped_column(String(100))
    redirect_host: Mapped[str | None] = mapped_column(String(500))
    scopes: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    grant_id: Mapped[int] = mapped_column(ForeignKey("oauth_grants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[str] = mapped_column(String(100))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppChange(Base):
    __tablename__ = "app_changes"
    __table_args__ = (Index("ix_app_changes_user", "user_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    app_name: Mapped[str] = mapped_column(String(100))
    tool: Mapped[str] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
