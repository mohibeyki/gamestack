from __future__ import annotations

import hashlib
import math
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cached_property
from typing import Any, Literal, get_args

from sqlalchemy import JSON, case, column, func, literal_column, select, true
from sqlalchemy.orm import Session

from . import activity as activity_data
from . import completion as completion_data
from .igdb import EARLY_ACCESS_STATUSES, GENRES, THEMES
from .library import beat_seconds
from .models import BoardCard, BoardColumn, IGDBGame, aware, dismissed_igdb_ids, utcnow, visible_cards
from .progress import ENDLESS, FINISHED_STATUSES, WISHLIST_STATUS, status_meaning
from .stores import STORES, STORES_BY_NAME
from .util import https_url, ref_id, ref_ids

StoreName = Literal["steam", "psn", "gog", "nintendo", "xbox"]
assert get_args(StoreName) == tuple(store.name for store in STORES)

METHOD_LABELS = {
    "resume": "Pick it back up",
    "taste": "Your kind of game",
    "series": "Next in the series",
    "almost_done": "Almost done",
    "short": "Short one",
    "change": "Change of pace",
    "gem": "Highly rated",
    "wild": "Wild card",
}
FIXED_METHODS = ("resume", "taste", "series", "almost_done")
ROTATING_METHODS = ("short", "change", "gem")
START_METHODS = ("taste", "short", "change", "gem", "wild")
PICKS_BEFORE_WILD = 5
SMALLEST_ROUND = 3
LAST_ROUND = 50
BAND_WIDTH = 0.15
BAND_SIZE = 8
HOME_SIZE = 3
HOME_WINDOW_DAYS = 7
MOST_HOME_DAYS_PER_WINDOW = 3
HISTORY_BLOCK_DAYS = 28

SNOOZE_DAYS = 30
RECENT_PLAY_DAYS = 14
GAVE_UP = "gave up"
NOT_INTERESTED = "not gonna bother"
REFUSED_STATUSES = {GAVE_UP, NOT_INTERESTED}
BOOSTED_STATUSES = {"playlist"}
DISLIKED_RATING = 2
LIKED_RATING = 4
UNAVAILABLE_GAME_STATUSES = {5, 6, 7}
SINGLE_PLAYER_MODE = 1
STANDALONE_EXPANSION, REMAKE = 4, 8
BUNDLE, REMASTER, PORT = 3, 9, 11
REISSUE_TYPES = {BUNDLE, REMASTER, PORT}

STARTED_HOURS = 1.0
EXPERIENCED_PROGRESS = 0.6
START_QUALITY = 65.0
SHORTEST_GAME_HOURS = 1
PRIOR_RATING, PRIOR_VOTES = 70.0, 20
BOOST = 0.1

ANCHOR_LIMIT = 150
TRAIT_WEIGHTS = {"genres": 1.0, "themes": 0.7, "keywords": 0.6, "perspectives": 0.3}
COMMON_KEYWORD_SHARE = 0.25
SIMILAR_BONUS = 0.25
LIKED_SIMILARITY = 0.3
LIKED_SHARES = (0.5, 0.3, 0.2)
DISLIKE_WEIGHT = 0.4
FULL_TASTE = 0.6

RESUME_SCORE = 0.35
TASTE_SCORE = 0.35
STORY_PROGRESS = 0.7
STORY_HOURS_LEFT = 10.0
STORY_PLAYED_DAYS = 90
ACHIEVEMENTS_MINIMUM = 5
ACHIEVEMENTS_SHARE = 0.8
ACHIEVEMENTS_LEFT = 10
ACHIEVEMENT_RARITY = 2.0
SHORT_HOURS = 8.0
SHORT_QUALITY = 70.0
GEM_RATING, GEM_VOTES = 80.0, 20
SHOWN_RATING = 75.0
CHANGE_DAYS = 30
CHANGE_MINUTES = 180
MAIN_GENRE_SHARE = 0.5
AVOIDED_GENRE_SHARE = 0.25
VAGUE_GENRES = {31, 32}
VAGUE_THEMES = {1}

TRAIT_FIELDS = (
    "genres",
    "themes",
    "keywords",
    "player_perspectives",
    "similar_games",
    "collections",
    "collection",
    "game_modes",
    "game_status",
    "game_type",
    "remasters",
    "ports",
    "expanded_games",
    "version_parent",
    "bundles",
    "parent_game",
    "total_rating",
    "total_rating_count",
)
EDITION_FIELDS = ("remasters", "ports", "expanded_games", "version_parent", "bundles")


@dataclass(frozen=True)
class Achievements:
    earned: int
    total: int
    noun: str = "achievements"
    locked_rarity: float | None = None

    @property
    def share(self) -> float:
        return self.earned / self.total

    @property
    def left(self) -> int:
        return self.total - self.earned


@dataclass(frozen=True, kw_only=True)
class Game:
    igdb_id: int
    name: str
    card_id: int = 0
    cover_url: str | None = None
    status_name: str = "Owned"
    stores: tuple[str, ...] = ()
    minutes: int | None = None
    unreported_playtime: bool = False
    last_played: datetime | None = None
    main_hours: float | None = None
    achievements: Achievements | None = None
    any_earned: bool = False
    perfect: bool = False
    recent_minutes: int = 0
    genres: frozenset[int] = frozenset()
    themes: frozenset[int] = frozenset()
    keywords: frozenset[int] = frozenset()
    perspectives: frozenset[int] = frozenset()
    similar: frozenset[int] = frozenset()
    series: frozenset[int] = frozenset()
    editions: frozenset[int] = frozenset()
    modes: frozenset[int] = frozenset()
    game_status: int | None = None
    game_type: int | None = None
    total_rating: float | None = None
    rating_count: int = 0
    user_rating: int | None = None
    finish_date: date | None = None
    target: str | None = None
    up_next: bool = False
    snoozed_until: date | None = None
    release_date: date | None = None

    @cached_property
    def status(self) -> str:
        return self.status_name.strip().lower()

    @property
    def hours(self) -> float:
        return (self.minutes or 0) / 60

    @property
    def progress(self) -> float | None:
        return self.hours / self.main_hours if self.main_hours and self.hours else None

    @property
    def hours_left(self) -> float | None:
        return max(self.main_hours - self.hours, 0.0) if self.main_hours else None

    @property
    def finished(self) -> bool:
        return self.finish_date is not None or self.status in FINISHED_STATUSES

    @property
    def started(self) -> bool:
        return self.hours >= STARTED_HOURS or (not self.minutes and (self.any_earned or self.last_played is not None))

    @property
    def experienced(self) -> bool:
        return (
            self.finished
            or self.perfect
            or self.user_rating is not None
            or (self.progress or 0) >= EXPERIENCED_PROGRESS
        )

    @property
    def early_access(self) -> bool:
        return self.game_status in EARLY_ACCESS_STATUSES

    @property
    def quality(self) -> float:
        votes = self.rating_count if self.total_rating is not None else 0
        return ((self.total_rating or 0) * votes + PRIOR_RATING * PRIOR_VOTES) / (votes + PRIOR_VOTES)

    @property
    def q(self) -> float:
        return _clamp((self.quality - 60) / 35)

    @property
    def boost(self) -> float:
        return BOOST if self.status in BOOSTED_STATUSES or self.target else 0.0


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def love_of(game: Game, today: date) -> float:
    if game.status == WISHLIST_STATUS:
        return 0.0
    if game.user_rating is not None:
        return (game.user_rating - 3) / 2
    if game.status == GAVE_UP:
        return -0.6
    if game.status == NOT_INTERESTED:
        return -0.3
    if game.perfect:
        return 1.0
    if game.finished:
        return 0.8
    if game.target == ENDLESS:
        return min(game.hours / 50, 1.0)
    if game.hours < 0.5:
        return 0.0
    days, progress = _days_since_play(game, today), game.progress
    if days is not None and days > 180 and (progress < 0.15 if progress is not None else game.hours < 2):
        return -0.2
    if progress is not None:
        return min(progress, 0.8) if progress >= 0.25 and game.hours >= 1 else 0.0
    return min(game.hours / 25, 0.8) if game.hours >= 5 else 0.0


def _days_since_play(game: Game, today: date) -> int | None:
    return max((today - game.last_played.date()).days, 0) if game.last_played else None


def _set_aside(game: Game, day: date) -> bool:
    until = game.snoozed_until
    return until is not None and until - timedelta(days=SNOOZE_DAYS) <= day < until


def _home_first(picks: list[tuple[str, Game]], homes: Sequence[set[int]]) -> list[tuple[str, Game]]:
    def staleness(pick: tuple[str, Game]) -> tuple[bool, bool, bool]:
        method, game = pick
        days = sum(game.igdb_id in home for home in homes)
        yesterday = bool(homes) and game.igdb_id in homes[-1]
        return days >= MOST_HOME_DAYS_PER_WINDOW, yesterday, method == "wild"

    home = sorted(picks, key=staleness)[:HOME_SIZE]
    return [*home, *(pick for pick in picks if pick not in home)]


def _is_edition_of(game: Game, other: Game) -> bool:
    if REMAKE in (game.game_type, other.game_type):
        return False
    return game.igdb_id in other.editions or other.igdb_id in game.editions


def format_hours(hours: float) -> str:
    if hours > 0:
        hours = max(hours, 0.1)
    return f"{hours:.1f}".removesuffix(".0") if hours < 10 else f"{round(hours):,}"


def format_ago(days: int) -> str:
    if days < 60:
        count, unit = days // 7, "week"
    elif days < 730:
        count, unit = days // 30, "month"
    else:
        count, unit = days // 365, "year"
    return f"{count} {unit}{'' if count == 1 else 's'} ago"


def _theme_phrase(theme: int) -> str:
    name = THEMES[theme]
    return name[0].lower() + name[1:]


class Planner:
    def __init__(
        self,
        games: list[Game],
        today: date,
        seed: int,
        max_hours: int | None = None,
        store: str | None = None,
    ):
        self.games = games
        self.today = today
        self.seed = seed
        self.max_hours = max_hours
        self.store = store
        self.by_id = {game.igdb_id: game for game in games}
        self.love = {game.igdb_id: love for game in games if (love := love_of(game, today))}
        anchors = sorted(
            (self.by_id[igdb_id] for igdb_id in self.love),
            key=lambda g: (-abs(self.love[g.igdb_id]), -self._played_stamp(g), g.igdb_id),
        )[:ANCHOR_LIMIT]
        self._index_traits(anchors)
        self._taste: dict[int, tuple[float, list[Game]]] = {}
        self.experienced = [g for g in games if g.status != WISHLIST_STATUS and g.experienced]
        candidates = [g for g in games if self._can_suggest(g)]
        blocked, self.previous = self._series_order()
        self.startable = [g for g in candidates if self._can_start(g) and g.igdb_id not in blocked]
        self.story_ids: set[int] = set()
        self.top_genre: int | None = None
        self.pools = self._pools(candidates)

    @staticmethod
    def _played_stamp(game: Game) -> float:
        return game.last_played.timestamp() if game.last_played else 0.0

    def _days(self, game: Game) -> int | None:
        return _days_since_play(game, self.today)

    def _index_traits(self, anchors: list[Game]) -> None:
        traits = {
            g.igdb_id: [(kind, value) for kind in TRAIT_WEIGHTS for value in getattr(g, kind)] for g in self.games
        }
        counts: dict[tuple[str, int], int] = defaultdict(int)
        for own in traits.values():
            for trait in own:
                counts[trait] += 1
        total = len(self.games)
        weights = {}
        for trait, count in counts.items():
            if trait[0] == "keywords" and not 2 <= count <= total * COMMON_KEYWORD_SHARE:
                continue
            weights[trait] = TRAIT_WEIGHTS[trait[0]] * math.log(1 + total / count) / math.log(1 + total)
        self._vectors: dict[int, dict[tuple[str, int], float]] = {}
        for igdb_id, own in traits.items():
            vector = {trait: weights[trait] for trait in own if trait in weights}
            length = math.sqrt(sum(value * value for value in vector.values()))
            self._vectors[igdb_id] = {trait: value / length for trait, value in vector.items()} if length else {}
        self._anchor_traits: dict[tuple[str, int], list[tuple[int, float]]] = defaultdict(list)
        self._anchor_ids = {anchor.igdb_id for anchor in anchors}
        self._listed_by: dict[int, set[int]] = defaultdict(set)
        for anchor in anchors:
            for trait, value in self._vectors[anchor.igdb_id].items():
                self._anchor_traits[trait].append((anchor.igdb_id, value))
            for similar in anchor.similar:
                self._listed_by[similar].add(anchor.igdb_id)

    def _similarities(self, game: Game) -> dict[int, float]:
        found: dict[int, float] = defaultdict(float)
        for trait, value in self._vectors[game.igdb_id].items():
            for igdb_id, other in self._anchor_traits.get(trait, ()):
                found[igdb_id] += value * other
        for igdb_id in (game.similar & self._anchor_ids) | self._listed_by.get(game.igdb_id, set()):
            found[igdb_id] = min(1.0, found[igdb_id] + SIMILAR_BONUS)
        found.pop(game.igdb_id, None)
        return found

    def taste(self, game: Game) -> tuple[float, list[Game]]:
        if game.igdb_id not in self._taste:
            liked, worst = [], 0.0
            for igdb_id, similarity in self._similarities(game).items():
                love = self.love[igdb_id]
                if love < 0:
                    worst = max(worst, similarity * -love)
                elif similarity >= LIKED_SIMILARITY:
                    liked.append((similarity * love, igdb_id))
            liked.sort(key=lambda pair: (-pair[0], pair[1]))
            liked = liked[: len(LIKED_SHARES)]
            raw = sum(share * value for share, (value, _) in zip(LIKED_SHARES, liked)) - DISLIKE_WEIGHT * worst
            self._taste[game.igdb_id] = (_clamp(raw / FULL_TASTE), [self.by_id[i] for _, i in liked])
        return self._taste[game.igdb_id]

    def _can_suggest(self, game: Game) -> bool:
        days = self._days(game)
        left_out = (
            status_meaning(game.status) in ("wishlist", "playing")
            or game.status in REFUSED_STATUSES
            or game.up_next
            or (days is not None and days < RECENT_PLAY_DAYS)
            or game.target == ENDLESS
            or game.perfect
            or (game.user_rating is not None and game.user_rating <= DISLIKED_RATING)
            or (game.release_date is not None and game.release_date > self.today and not game.minutes)
            or game.game_status in UNAVAILABLE_GAME_STATUSES
            or _multiplayer_only(game)
            or (self.store is not None and self.store not in game.stores)
        )
        if left_out:
            return False
        return self.max_hours is None or (game.hours_left is not None and game.hours_left <= self.max_hours)

    def _played_lately(self, game: Game) -> bool:
        days = self._days(game)
        return days is not None and days <= STORY_PLAYED_DAYS

    def _never_offered(self, game: Game) -> bool:
        too_short = game.main_hours is not None and game.main_hours < SHORTEST_GAME_HOURS
        return _multiplayer_only(game) or game.target == ENDLESS or too_short or game.quality < START_QUALITY

    def _only_tried(self, game: Game) -> bool:
        return self._never_offered(game) and game.igdb_id not in self.love

    def _is_another_edition(self, game: Game) -> bool:
        return any(_is_edition_of(game, other) for other in self.experienced if other is not game)

    def _is_edition_of_a_started_game(self, game: Game) -> bool:
        return any(other.started and _is_edition_of(game, other) for other in self.games if other is not game)

    def _can_start(self, game: Game) -> bool:
        return not (
            game.experienced
            or game.started
            or self._never_offered(game)
            or game.early_access
            or self._is_another_edition(game)
            or self._is_edition_of_a_started_game(game)
        )

    def _series_order(self) -> tuple[set[int], dict[int, Game]]:
        members: dict[int, list[Game]] = defaultdict(list)
        for game in self.games:
            if game.status != WISHLIST_STATUS and game.release_date and game.game_type not in REISSUE_TYPES:
                for series in game.series:
                    members[series].append(game)
        blocked: set[int] = set()
        previous: dict[int, Game] = {}
        for games in members.values():
            if len(games) < 2:
                continue
            games.sort(key=lambda g: (g.release_date, g.igdb_id))
            last = next((g for g in reversed(games) if g.experienced and not self._only_tried(g)), None)
            waiting = [
                g
                for g in games
                if (last is None or g.release_date > last.release_date)
                and not g.experienced
                and g.status not in REFUSED_STATUSES
                and g.game_status not in UNAVAILABLE_GAME_STATUSES
                and not self._never_offered(g)
                and not self._is_another_edition(g)
            ]
            if not waiting:
                continue
            first = waiting[0].release_date
            for game in waiting:
                if game.release_date > first:
                    blocked.add(game.igdb_id)
                elif last and self.love.get(last.igdb_id, 0) > 0:
                    known = previous.get(game.igdb_id)
                    if known is None or last.release_date > known.release_date:
                        previous[game.igdb_id] = last
        return blocked, {igdb_id: game for igdb_id, game in previous.items() if igdb_id not in blocked}

    def _resume_score(self, game: Game) -> float | None:
        progress = game.progress
        if game.finished or not game.started or (progress is not None and progress >= 1):
            return None
        nearly_done = progress is not None and progress >= EXPERIENCED_PROGRESS
        if nearly_done and game.user_rating is None and not self._played_lately(game):
            return None
        days = self._days(game)
        recency = 0.3 if days is None else math.exp(-max(days - RECENT_PLAY_DAYS, 0) / 365)
        if progress is not None:
            depth = min(progress / 0.4, 1.0)
        else:
            depth = max(0.6 * min(game.hours / 10, 1.0), game.achievements.share if game.achievements else 0.0)
        liking = (game.user_rating - 3) / 2 if game.user_rating else self.taste(game)[0]
        score = 0.45 * recency + 0.35 * depth + 0.2 * liking
        return score if score >= RESUME_SCORE else None

    def _story_score(self, game: Game) -> float | None:
        progress = game.progress
        if game.finished or game.hours < STARTED_HOURS or progress is None:
            return None
        if not STORY_PROGRESS <= progress < 1 or game.hours_left > STORY_HOURS_LEFT:
            return None
        if not self._played_lately(game):
            return None
        recency = math.exp(-max(self._days(game) - RECENT_PLAY_DAYS, 0) / 365)
        return 0.5 * progress + 0.3 * recency + 0.2 * (1 - game.hours_left / STORY_HOURS_LEFT)

    def _achievement_score(self, game: Game) -> float | None:
        lists = game.achievements
        if lists is None or self.max_hours is not None or (game.status == "completed" and game.target != "complete"):
            return None
        if lists.total < ACHIEVEMENTS_MINIMUM or lists.share < ACHIEVEMENTS_SHARE:
            return None
        if not 0 < lists.left <= ACHIEVEMENTS_LEFT:
            return None
        if lists.locked_rarity is not None and lists.locked_rarity < ACHIEVEMENT_RARITY:
            return None
        days = self._days(game)
        recency = 0.3 if days is None else math.exp(-max(days - RECENT_PLAY_DAYS, 0) / 365)
        aimed = 0.1 if game.target == "complete" else 0.0
        return 0.5 * lists.share + 0.2 * recency + 0.3 * (1 - lists.left / ACHIEVEMENTS_LEFT) + aimed

    def _almost_done_score(self, game: Game) -> float | None:
        story, achievements = self._story_score(game), self._achievement_score(game)
        if story is not None and (achievements is None or story >= achievements):
            self.story_ids.add(game.igdb_id)
            return story
        return achievements

    def _recent_genre_shares(self) -> dict[int, float]:
        minutes: dict[int, int] = defaultdict(int)
        total = 0
        for game in self.games:
            days = self._days(game)
            if days is not None and days > CHANGE_DAYS:
                continue
            total += game.recent_minutes
            for genre in game.genres - VAGUE_GENRES:
                minutes[genre] += game.recent_minutes
        if total < CHANGE_MINUTES:
            return {}
        return {genre: played / total for genre, played in minutes.items() if played}

    def _change_scores(self) -> list[tuple[float, Game]]:
        shares = self._recent_genre_shares()
        top = max((g for g in shares if g in GENRES), key=lambda g: (shares[g], -g), default=None)
        if top is None or shares[top] < MAIN_GENRE_SHARE:
            return []
        self.top_genre = top
        scores = []
        for game in self.startable:
            own = game.genres - VAGUE_GENRES
            if not own & GENRES.keys() or any(shares.get(g, 0) >= AVOIDED_GENRE_SHARE for g in own):
                continue
            fresh = 1 - sum(shares.get(g, 0) for g in own)
            scores.append((0.4 * fresh + 0.3 * self.taste(game)[0] + 0.3 * game.q + game.boost, game))
        return scores

    def _pools(self, candidates: list[Game]) -> dict[str, list[tuple[float, Game]]]:
        def scored(score, games: Iterable[Game]) -> list[tuple[float, Game]]:
            return [(value, game) for game in games if (value := score(game)) is not None]

        pools = {
            "almost_done": scored(self._almost_done_score, candidates),
            "series": scored(
                lambda g: 0.6 * self.love[self.previous[g.igdb_id].igdb_id] + 0.4 * g.q + g.boost,
                [g for g in self.startable if g.igdb_id in self.previous],
            ),
            "taste": scored(
                lambda g: 0.7 * self.taste(g)[0] + 0.3 * g.q + g.boost,
                [g for g in self.startable if self.taste(g)[0] >= TASTE_SCORE],
            ),
            "short": scored(
                lambda g: 0.5 * g.q + 0.3 * self.taste(g)[0] + 0.2 * (1 - g.main_hours / SHORT_HOURS) + g.boost,
                [
                    g
                    for g in self.startable
                    if g.main_hours and g.main_hours <= SHORT_HOURS and g.quality >= SHORT_QUALITY
                ],
            ),
            "change": self._change_scores(),
            "gem": scored(
                lambda g: g.q + g.boost,
                [g for g in self.startable if (g.total_rating or 0) >= GEM_RATING and g.rating_count >= GEM_VOTES],
            ),
            "wild": [(1.0, g) for g in self.startable],
        }
        almost = {g.igdb_id for _, g in pools["almost_done"]}
        pools["resume"] = scored(self._resume_score, [g for g in candidates if g.igdb_id not in almost])
        next_in_series = {g.igdb_id for _, g in pools["series"]}
        for method in START_METHODS:
            pools[method] = [(s, g) for s, g in pools[method] if g.igdb_id not in next_in_series]
        return {method: sorted(pool, key=lambda p: (-p[0], p[1].igdb_id)) for method, pool in pools.items()}

    def _draw(self, *parts: object) -> str:
        text = ":".join(str(part) for part in (self.seed, *parts))
        return hashlib.sha256(text.encode()).hexdigest()

    def round_picks(self, wanted: int) -> tuple[list[tuple[str, Game]], bool]:
        picks, used = self._picks_of(self.today, wanted)
        if wanted == 0:
            picks = self._fresh_on_home()
        unseen = any(
            game.igdb_id not in used and not _set_aside(game, self.today)
            for pool in self.pools.values()
            for _, game in pool
        )
        return picks, unseen and wanted < LAST_ROUND

    def _fresh_on_home(self) -> list[tuple[str, Game]]:
        today = self.today.toordinal()
        first = today - today % HISTORY_BLOCK_DAYS - HOME_WINDOW_DAYS
        homes: deque[set[int]] = deque(maxlen=HOME_WINDOW_DAYS - 1)
        for ordinal in range(first, today + 1):
            picks = _home_first(self._picks_of(date.fromordinal(ordinal), 0)[0], homes)
            homes.append({game.igdb_id for _, game in picks[:HOME_SIZE]})
        return picks

    def _picks_of(self, day: date, wanted: int) -> tuple[list[tuple[str, Game]], set[int]]:
        order = [*FIXED_METHODS, *sorted(ROTATING_METHODS, key=lambda m: self._draw(day, "method", m))]
        used: set[int] = set()
        shown: dict[str, int] = defaultdict(int)

        def take(method: str) -> tuple[str, Game] | None:
            free = [
                (score, game)
                for score, game in self.pools[method]
                if game.igdb_id not in used and not _set_aside(game, day)
            ]
            if not free:
                return None
            band = [game for score, game in free if score >= free[0][0] - BAND_WIDTH]
            if method == "wild":
                game = min(band, key=lambda g: self._draw(day, method, g.igdb_id))
            else:
                turns = sorted(band[:BAND_SIZE], key=lambda g: self._draw(method, g.igdb_id))
                game = turns[day.toordinal() % len(turns)]
            used.add(game.igdb_id)
            shown[method] += 1
            return method, game

        picks: list[tuple[str, Game]] = []
        for _ in range(wanted + 1):
            picks = []
            for method in sorted(order, key=lambda m: shown[m]):
                if len(picks) < PICKS_BEFORE_WILD and (pick := take(method)):
                    picks.append(pick)
            picks.sort(key=lambda p: order.index(p[0]))
            if picks:
                turn = day.toordinal() % len(picks)
                picks = picks[turn:] + picks[:turn]
            size = max(len(picks) + 1, SMALLEST_ROUND)
            while len(picks) < size and (pick := take("wild")):
                picks.append(pick)
        return picks, used

    def _evidence(self, game: Game) -> str:
        if (game.user_rating or 0) >= LIKED_RATING:
            return f"rated {game.name} {game.user_rating} of 5"
        if game.perfect:
            return f"completed {game.name}"
        if game.finished:
            return f"finished {game.name}"
        return f"played {game.name} for {format_hours(game.hours)} h" if game.hours else f"played {game.name}"

    def _resume_reason(self, game: Game) -> str:
        days = self._days(game)
        last = f"Last played {format_ago(days)}." if days is not None else ""
        if game.hours:
            of_main = f" of about {format_hours(game.main_hours)} h" if game.main_hours else ""
            first = f"You played {format_hours(game.hours)} h{of_main}."
        elif game.achievements and game.achievements.earned:
            lists = game.achievements
            first = f"You earned {lists.earned} of {lists.total} {lists.noun}."
        else:
            first = "You started it."
        return f"{first} {last}".strip()

    def _taste_reason(self, game: Game) -> str:
        near = self.taste(game)[1][:2]
        genres = [GENRES[g] for g in sorted(game.genres - VAGUE_GENRES) if g in GENRES and _all_have(near, "genres", g)]
        themes = [
            _theme_phrase(t) for t in sorted(game.themes - VAGUE_THEMES) if t in THEMES and _all_have(near, "themes", t)
        ]
        shared = [*genres, *themes][:2]
        evidence, *rest = [self._evidence(anchor) for anchor in near]
        if rest:
            evidence += f" and {rest[0].removeprefix(evidence.split()[0] + ' ')}"
        similar = f"This is similar: {', '.join(shared)}." if shared else "This one is similar."
        return f"You {evidence}. {similar}"

    def reason_states_time(self, method: str, game: Game) -> bool:
        return method == "short" or (method == "almost_done" and game.igdb_id in self.story_ids)

    def reason(self, method: str, game: Game) -> str:
        rating = (
            f"IGDB players and critics rate it {round(game.total_rating)} of 100"
            if game.total_rating is not None and game.rating_count >= GEM_VOTES
            else None
        )
        match method:
            case "resume":
                return self._resume_reason(game)
            case "almost_done" if game.igdb_id in self.story_ids:
                return (
                    f"You played {format_hours(game.hours)} h of about {format_hours(game.main_hours)} h. "
                    f"About {format_hours(game.hours_left)} h left."
                )
            case "almost_done":
                lists = game.achievements
                return f"{lists.earned} of {lists.total} {lists.noun} earned. {lists.left} left."
            case "series":
                previous = self._evidence(self.previous[game.igdb_id])
                return f"You {previous}. This is the next one you own in the series."
            case "taste":
                return self._taste_reason(game)
            case "short":
                praise = f" {rating}." if rating and game.total_rating >= SHOWN_RATING else ""
                return f"About {format_hours(game.main_hours)} h to beat.{praise}"
            case "change":
                genres = [GENRES[g] for g in sorted(game.genres - VAGUE_GENRES) if g in GENRES][:2]
                return (
                    f"You played mostly {GENRES[self.top_genre]} games in the last {CHANGE_DAYS} days. "
                    f"This one is different: {', '.join(genres)}."
                )
            case "gem":
                unplayed = " You have not started it." if game.minutes == 0 and not game.unreported_playtime else ""
                return f"{rating} ({game.rating_count:,} ratings).{unplayed}"
            case _:
                count = sum(not _set_aside(g, self.today) for g in self.startable)
                return f"A random pick from {count:,} {'game' if count == 1 else 'games'} you could start."


def _multiplayer_only(game: Game) -> bool:
    return bool(game.modes) and SINGLE_PLAYER_MODE not in game.modes


def _all_have(games: list[Game], kind: str, value: int) -> bool:
    return all(value in getattr(game, kind) for game in games)


def details_of(game: Game, with_time: bool = True) -> str:
    parts = [game.status_name]
    if game.stores:
        parts.append(", ".join(STORES_BY_NAME[name].label for name in game.stores))
    if with_time and not game.started and game.main_hours:
        parts.append(f"About {format_hours(game.main_hours)} h to beat")
    elif with_time and game.started and game.hours and game.hours_left:
        parts.append(f"About {format_hours(game.hours_left)} h left")
    if game.early_access:
        parts.append("Early Access")
    return " · ".join(parts)


def _option(planner: Planner, method: str, game: Game) -> dict[str, Any]:
    unknown_hours = game.minutes is None or (game.minutes == 0 and (game.started or game.unreported_playtime))
    return {
        "method": method,
        "label": METHOD_LABELS[method],
        "reason": planner.reason(method, game),
        "details": details_of(game, with_time=not planner.reason_states_time(method, game)),
        "card_id": game.card_id,
        "igdb_id": game.igdb_id,
        "name": game.name,
        "cover_url": https_url(game.cover_url),
        "status": game.status_name,
        "stores": [STORES_BY_NAME[name].label for name in game.stores],
        "hours_played": None if unknown_hours else round(game.hours, 1),
        "hours_to_beat": round(game.main_hours, 1) if game.main_hours else None,
        "early_access": game.early_access,
    }


STORE_FIELDS = ("playtime_forever", "last_played_at", "last_trophy_at", "last_achievement_at")


def _store_facts(db: Session, profile_id: int) -> dict[int, dict[str, Any]]:
    found: dict[int, dict[str, Any]] = {}
    for store in STORES:
        model = store.model
        fields = [name for name in STORE_FIELDS if hasattr(model, name)]
        query = select(model.igdb_id, *(getattr(model, name) for name in fields)).where(
            model.profile_id == profile_id, model.igdb_id.is_not(None)
        )
        for row in db.execute(query):
            facts = found.setdefault(
                row.igdb_id, {"stores": {}, "minutes": None, "unreported": False, "last_played": None}
            )
            facts["stores"][store.name] = None
            facts["unreported"] = facts["unreported"] or getattr(row, "playtime_forever", None) is None
            for name in fields:
                value = getattr(row, name)
                if value is None:
                    continue
                if name == "playtime_forever":
                    facts["minutes"] = (facts["minutes"] or 0) + value
                else:
                    facts["last_played"] = max(filter(None, (facts["last_played"], aware(value))))
    return found


def _achievement_facts(db: Session, profile_id: int) -> dict[int, dict[str, Any]]:
    found: dict[int, dict[str, Any]] = {}
    for row in completion_data.list_summaries(db, profile_id):
        if row["no_achievements"]:
            continue
        facts = found.setdefault(row["igdb_id"], {"achievements": None, "any_earned": False, "perfect": False})
        facts["any_earned"] = facts["any_earned"] or row["earned"] > 0
        facts["perfect"] = facts["perfect"] or bool(row["kind"])
        if row["earned"] >= row["total"]:
            continue
        lists = Achievements(
            row["earned"],
            row["total"],
            "trophies" if row["store"] == "psn" else "achievements",
            row["locked_rarity"],
        )
        if facts["achievements"] is None or lists.share > facts["achievements"].share:
            facts["achievements"] = lists
    return found


def _recent_minutes(db: Session, profile_id: int) -> dict[int, int]:
    now = utcnow()
    found: dict[int, int] = defaultdict(int)
    start = activity_data.window_start(CHANGE_DAYS, now)
    for _, gained, igdb_id in activity_data.gains(db, profile_id, start, now=now):
        if igdb_id is not None:
            found[igdb_id] += gained
    return found


def _card_rows(db: Session, profile_id: int):
    raw = case(
        (func.json_typeof(IGDBGame.raw_data) == "object", IGDBGame.raw_data),
        else_=literal_column("'{}'::json"),
    )
    traits = (
        func.json_to_record(raw)
        .table_valued(*(column(name, JSON) for name in TRAIT_FIELDS))
        .render_derived(name="traits", with_types=True)
    )
    return db.execute(
        select(
            BoardCard.id.label("card_id"),
            BoardCard.igdb_id,
            BoardCard.user_rating,
            BoardCard.finish_date,
            BoardCard.target,
            BoardCard.up_next_position,
            BoardCard.snoozed_until,
            BoardColumn.name.label("status_name"),
            IGDBGame.name,
            IGDBGame.cover_url,
            IGDBGame.release_date,
            IGDBGame.ttb_hastily,
            IGDBGame.ttb_normally,
            IGDBGame.ttb_completely,
            *traits.c,
        )
        .join(BoardColumn, BoardCard.column_id == BoardColumn.id)
        .join(IGDBGame, BoardCard.igdb_id == IGDBGame.igdb_id)
        .join(traits, true())
        .where(visible_cards(profile_id), BoardCard.igdb_id.not_in(dismissed_igdb_ids(profile_id)))
        .order_by(BoardCard.igdb_id)
    )


def load_games(db: Session, profile_id: int) -> list[Game]:
    stores = _store_facts(db, profile_id)
    achievements = _achievement_facts(db, profile_id)
    recent = _recent_minutes(db, profile_id)
    games = []
    for row in _card_rows(db, profile_id):
        held = stores.get(row.igdb_id, {})
        seconds = beat_seconds(row)
        game_type = ref_id(row.game_type)
        edition_fields = EDITION_FIELDS if game_type == STANDALONE_EXPANSION else (*EDITION_FIELDS, "parent_game")
        rating, votes = row.total_rating, row.total_rating_count
        games.append(
            Game(
                igdb_id=row.igdb_id,
                name=row.name,
                card_id=row.card_id,
                cover_url=row.cover_url,
                status_name=row.status_name,
                stores=tuple(held.get("stores", ())),
                minutes=held.get("minutes"),
                unreported_playtime=held.get("unreported", False),
                last_played=held.get("last_played"),
                main_hours=seconds / 3600 if seconds else None,
                **achievements.get(row.igdb_id, {}),
                recent_minutes=recent.get(row.igdb_id, 0),
                genres=ref_ids(row.genres),
                themes=ref_ids(row.themes),
                keywords=ref_ids(row.keywords),
                perspectives=ref_ids(row.player_perspectives),
                similar=ref_ids(row.similar_games),
                series=ref_ids(row.collections) | ref_ids(row.collection),
                editions=frozenset().union(*(ref_ids(getattr(row, name)) for name in edition_fields)),
                modes=ref_ids(row.game_modes),
                game_status=ref_id(row.game_status),
                game_type=game_type,
                total_rating=rating if isinstance(rating, (int, float)) else None,
                rating_count=votes if isinstance(votes, int) else 0,
                user_rating=row.user_rating,
                finish_date=row.finish_date,
                target=row.target,
                up_next=row.up_next_position is not None,
                snoozed_until=row.snoozed_until,
                release_date=row.release_date,
            )
        )
    return games


def _status_ref(column_: BoardColumn | None) -> dict[str, Any] | None:
    return {"id": column_.id, "name": column_.name} if column_ else None


def play_next(
    db: Session,
    profile_id: int,
    today: date,
    max_hours: int | None = None,
    store: str | None = None,
    round_number: int = 0,
) -> dict[str, Any]:
    games = load_games(db, profile_id)
    planner = Planner(games, today, profile_id, max_hours, store)
    picks, has_more = planner.round_picks(round_number)
    owned = {name for game in games if game.status != WISHLIST_STATUS for name in game.stores}
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile_id).order_by(BoardColumn.position, BoardColumn.id)
    ).all()
    return {
        "round": round_number,
        "has_more": has_more,
        "stores": [{"key": s.name, "name": s.label} for s in STORES if s.name in owned],
        "playing_status": _status_ref(next((c for c in columns if status_meaning(c.name) == "playing"), None)),
        "skip_status": _status_ref(next((c for c in columns if c.name.strip().lower() == NOT_INTERESTED), None)),
        "options": [_option(planner, method, game) for method, game in picks],
    }


def snooze(card: BoardCard, today: date) -> date:
    card.snoozed_until = today + timedelta(days=SNOOZE_DAYS)
    return card.snoozed_until
