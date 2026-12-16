"""The resumable sync engine.

A sync is a list of phases. One request ("step") drives a run for a few seconds, saves where it stands in
`SyncRun.state`, and lets go. The next step picks the run up again, in the same or in another process. A step owns a run
only through a lease, so a step that died is replaced once its lease runs out.
"""

from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable, Iterable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import ARRAY, String, and_, any_, bindparam, exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from . import igdb
from .achievements import delete_item
from .models import Profile, SyncRun, utcnow
from .util import format_exception_scrubbed, scrub_secrets

logger = logging.getLogger(__name__)

TTB_BACKFILL_LIMIT = 500  # games per sync; IGDB answers 200 per request
PROGRESS_INTERVAL = 1.0  # seconds between two progress writes of the same stage
VERCEL_MAX_DURATION_SECONDS = 300  # the function limit; a step never outlives it
LEASE_SECONDS = VERCEL_MAX_DURATION_SECONDS + 30  # so a live step never loses its lease to a second driver
STALE_RUN_HOURS = 6  # an undriven run older than this is given up
SYNC_STEP_SECONDS = 20  # how long one step from the client keeps driving a run
MAX_ATTEMPTS = 3  # claims of a run without a clean hand-over before it is given up
GIVE_UP_MESSAGE = "Sync stopped after repeated interruptions"
UNEXPECTED_MESSAGE = "Sync failed unexpectedly; check server logs."
STALE_MESSAGE = "Sync stopped: nobody resumed it"
NO_PROGRESS = {"progress_stage": None, "progress_done": None, "progress_total": None}


class LeaseLost(BaseException):
    """The step no longer holds its run. A BaseException, so a phase's own `except Exception` cannot swallow it."""


def lease_deadline():
    return utcnow() + timedelta(seconds=LEASE_SECONDS)


class Progress:
    """Reports what a running sync is doing on its SyncRun row, and keeps the run's lease alive.

    A new stage is written at once; counts within a stage are written at most once per `PROGRESS_INTERVAL`.
    Each write commits, so call it only where the sync has just committed its own work. A failed write is ignored:
    progress is a nicety and must never fail a sync. A write of a step that lost its lease raises `LeaseLost`.
    """

    def __init__(
        self, db: Session, run_id: int, token: str | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.db, self.run_id, self.token, self.clock = db, run_id, token, clock
        self._last = float("-inf")

    def stage(self, label: str, total: int | None = None, done: int = 0) -> None:
        self._write(progress_stage=label, progress_done=done if total is not None else None, progress_total=total)

    def step(self, done: int) -> None:
        if self.clock() - self._last >= PROGRESS_INTERVAL:
            self._write(progress_done=done)

    def _write(self, **values: Any) -> None:
        self._last = self.clock()
        try:
            result = self.db.execute(
                update(SyncRun)
                .where(SyncRun.id == self.run_id, *([SyncRun.lease_token == self.token] if self.token else []))
                .values(lease_until=lease_deadline(), **values)
            )
            self.db.commit()
            lost = result.rowcount == 0
        except Exception:
            logger.debug("Progress write for run %s skipped", self.run_id, exc_info=True)
            self.db.rollback()
            return
        if lost:
            raise LeaseLost


_progress: ContextVar[Progress | None] = ContextVar("sync_progress", default=None)


def progress_stage(label: str, total: int | None = None, done: int = 0) -> None:
    """Start a stage of the sync being driven by `advance` (nothing happens outside one)."""
    if reporter := _progress.get():
        reporter.stage(label, total, done)


def progress_step(done: int) -> None:
    """`done` items of the current stage are finished."""
    if reporter := _progress.get():
        reporter.step(done)


@dataclass
class StepContext:
    """What a phase gets for one step: the database, the run, and the figures it adds to.

    `data` and `cursor` are saved with the run, so they must stay JSON. `cursor` belongs to the current phase and
    starts empty in each phase; `data` lives through all phases of the run. `done` and `total` count the items of the
    current phase over all its steps, so progress only moves forward.
    """

    db: Session
    run: SyncRun
    profile_id: int
    counts: dict[str, Any]
    skipped: list[dict[str, str]]
    data: dict[str, Any]
    cursor: Any
    deadline: float
    clock: Callable[[], float] = time.monotonic
    out_of_time: bool = False
    done: int = 0
    total: int | None = None
    label: str = ""

    def count_items(self, total: int) -> None:
        """Say how many items the phase has in all; the first call fixes the number and later calls only show it."""
        if self.total is None:
            self.total = total
        progress_stage(self.label, self.total, self.done)

    def time_left(self) -> float:
        return self.deadline - self.clock()

    def each(self, items: Iterable[Any], key: Callable[[Any], Any]) -> Iterator[Any]:
        """The items after the cursor, which must be in the order of their keys. The cursor moves and progress is
        reported once the loop body has finished with an item. At the deadline it stops and sets `out_of_time`."""
        for item in items:
            item_key = key(item)
            if self.cursor is not None and item_key <= self.cursor:
                continue
            if self.time_left() <= 0:
                self.out_of_time = True
                return
            yield item
            self.cursor = item_key
            self.done += 1
            progress_step(self.done)


@dataclass(frozen=True)
class Phase:
    name: str
    label: str  # shown to people while the phase runs
    fn: Callable[[StepContext], bool]  # True when the phase is finished; False to be called again in the next step


@dataclass(frozen=True)
class SyncSpec:
    """What a store adds to the engine."""

    count_keys: tuple[str, ...]  # summary figures that start at 0
    user_errors: tuple[type[Exception], ...]  # errors whose message is shown on the failed run
    phases: tuple[Phase, ...]


def planned_phase(
    name: str,
    label: str,
    plan: Callable[[StepContext], list[Any]],
    work: Callable[[StepContext, Any], None],
    key: Callable[[Any], Any] = lambda item: item[0],
) -> Phase:
    """Plan once, then work through the plan item by item. The plan (JSON items sorted by `key`) is kept in
    `data["todo"]`, so a later step carries on with the plan it has and does not ask again."""

    def run(ctx: StepContext) -> bool:
        if "todo" not in ctx.data:
            ctx.data["todo"] = plan(ctx)
        ctx.count_items(len(ctx.data["todo"]))
        for item in ctx.each(ctx.data["todo"], key):
            work(ctx, item)
        if ctx.out_of_time:
            return False
        del ctx.data["todo"]
        return True

    return Phase(name, label, run)


def among(column: Any, values: Iterable[Any]) -> Any:
    """SQL filter: the column holds one of the values (one bound array, however many values there are)."""
    return column == any_(bindparam("values", list(values), type_=ARRAY(column.type), unique=True))


def keyset_order(column: Any) -> Any:
    """The column in byte order, so SQL and Python agree on which key comes first."""
    return column.collate("C") if isinstance(column.type, String) else column


KEYSET_BATCH = 50


def keyset_phase(
    name: str, label: str, model: Any, key: str, where: Callable[[StepContext], list[Any]], work: Callable
) -> Phase:
    """Call `work(ctx, row)` for the rows of the profile that match `where(ctx)`, in key order, `KEYSET_BATCH` rows per
    query. The cursor is the last key done, so rows that stop matching while the phase runs cost nothing."""

    def run(ctx: StepContext) -> bool:
        column = keyset_order(getattr(model, key))
        if ctx.total is None:
            ctx.count_items(count_rows(ctx.db, model, ctx.profile_id, *where(ctx)))
        else:
            ctx.count_items(ctx.total)
        while True:
            query = select(model).where(model.profile_id == ctx.profile_id, *where(ctx))
            if ctx.cursor is not None:
                query = query.where(column > ctx.cursor)
            rows = ctx.db.scalars(query.order_by(column).limit(KEYSET_BATCH)).all()
            if not rows:
                return True
            for row in ctx.each(rows, lambda row: getattr(row, key)):
                work(ctx, row)
            if ctx.out_of_time:
                return False

    return Phase(name, label, run)


def remove_absent_phase(model: Any, key: str, store: str, kept: Callable[[Any, set[str]], bool] | None = None) -> Phase:
    """Delete the profile's stored items (and their achievements) whose key is not in `data["present"]`, and count them
    in `removed`. `kept(row, failed_sources)` can save an item, for example one known only from a source that failed
    (`data["failed_sources"]`). A matched IGDB game and its card always survive."""

    def work(ctx: StepContext, row: Any) -> None:
        if kept and kept(row, set(ctx.data.get("failed_sources", []))):
            return
        delete_item(ctx.db, ctx.profile_id, store, getattr(row, key))
        ctx.db.delete(row)
        ctx.db.commit()
        ctx.counts["removed"] += 1

    return keyset_phase(
        "remove_absent",
        "Removing games you no longer have",
        model,
        key,
        lambda ctx: [~among(getattr(model, key), ctx.data["present"])],
        work,
    )


def count_rows_phase(model: Any, filters: dict[str, Any]) -> Phase:
    """Set each count to the number of the profile's rows that match its filter."""

    def run(ctx: StepContext) -> bool:
        for count_key, where in filters.items():
            ctx.counts[count_key] = count_rows(ctx.db, model, ctx.profile_id, where)
        return True

    return Phase("counts", "Counting", run)


def _backfill_time_to_beat(ctx: StepContext) -> bool:
    """After a successful sync, look up the time to beat of the stored games that are due (a service-wide job, not per
    profile). IGDB errors are only counted."""
    try:
        igdb.backfill_time_to_beat(ctx.db, TTB_BACKFILL_LIMIT)
    except Exception as exc:
        ctx.db.rollback()
        ctx.counts["time_to_beat_errors"] = ctx.counts.get("time_to_beat_errors", 0) + 1
        logger.warning("Time-to-beat backfill after a sync skipped: %s", exc)
    return True


TIME_TO_BEAT_PHASE = Phase("time_to_beat", "Looking up time to beat", _backfill_time_to_beat)


@dataclass(frozen=True)
class Claim:
    run_id: int
    token: str


def claim(db: Session, profile_id: int | None = None, run_id: int | None = None) -> Claim | None:
    """Take the next run that nobody is driving: a queued one, or a running one whose lease ended. One statement, so
    of two callers only one gets a run. A profile with a live running run gets no other one."""
    if profile_id is None and run_id is not None:
        profile_id = db.scalar(select(SyncRun.profile_id).where(SyncRun.id == run_id))
    if profile_id is not None:  # one claim at a time per profile, so two platforms never run together
        db.execute(select(Profile.id).where(Profile.id == profile_id).with_for_update())
    now = utcnow()
    other = aliased(SyncRun)
    busy = exists().where(
        other.profile_id == SyncRun.profile_id,
        other.status == "running",
        other.lease_until > now,
        other.id != SyncRun.id,
    )
    free = or_(
        SyncRun.status == "queued",
        and_(SyncRun.status == "running", _lease_ended(now)),
    )
    candidate = select(SyncRun.id).where(free, ~busy)
    if profile_id is not None:
        candidate = candidate.where(SyncRun.profile_id == profile_id)
    if run_id is not None:
        candidate = candidate.where(SyncRun.id == run_id)
    candidate = candidate.order_by(SyncRun.id).limit(1).with_for_update(skip_locked=True)
    token = secrets.token_hex(16)
    row = db.execute(
        update(SyncRun)
        .where(SyncRun.id == candidate.scalar_subquery())
        .values(status="running", lease_token=token, lease_until=lease_deadline(), attempts=SyncRun.attempts + 1)
        .returning(SyncRun.id)
        .execution_options(synchronize_session=False)
    ).first()
    db.commit()
    return Claim(row[0], token) if row else None


def fail_stale_runs(db: Session, profile_id: int | None = None) -> None:
    """Fail the runs that nobody drives (queued, or running without a live lease) and are older than
    `STALE_RUN_HOURS`, so they stop blocking new syncs."""
    now = utcnow()
    db.execute(
        update(SyncRun)
        .where(
            SyncRun.started_at < now - timedelta(hours=STALE_RUN_HOURS),
            or_(SyncRun.status == "queued", and_(SyncRun.status == "running", _lease_ended(now))),
            *([SyncRun.profile_id == profile_id] if profile_id is not None else []),
        )
        .values(status="failed", error_message=STALE_MESSAGE, finished_at=now, lease_until=None, **NO_PROGRESS)
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _lease_ended(now):
    return or_(SyncRun.lease_until.is_(None), SyncRun.lease_until < now)


def _guarded_update(db: Session, run_id: int, token: str, **values: Any) -> bool:
    """Change the run only while this token still holds its lease; False when the lease is lost."""
    result = db.execute(
        update(SyncRun)
        .where(SyncRun.id == run_id, SyncRun.lease_token == token, SyncRun.status == "running")
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.expire_all()
    return result.rowcount == 1


def _summary(counts: dict[str, Any], skipped: list[dict[str, str]]) -> dict[str, Any]:
    return {**counts, "skipped_sources": skipped}


def _fail(db: Session, run_id: int, token: str, message: str, summary: dict[str, Any]) -> None:
    _guarded_update(
        db,
        run_id,
        token,
        status="failed",
        error_message=message,
        summary=summary,
        finished_at=utcnow(),
        lease_until=None,
        **NO_PROGRESS,
    )


def advance(
    db: Session,
    run_id: int,
    token: str,
    budget_seconds: float | None,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Drive a claimed run: call its phases, save the state after each call, and hand the run back when the budget is
    spent (`budget_seconds` None means no limit). Errors end the run as failed, like a failed sync always did."""
    run = db.get(SyncRun, run_id, populate_existing=True)
    if run is None or run.lease_token != token:
        return
    from .stores import STORES_BY_NAME  # stores import this module

    platform = run.platform
    spec: SyncSpec | None = None
    counts: dict[str, Any] = {}
    skipped: list[dict[str, str]] = []
    reset = None
    try:
        spec = STORES_BY_NAME[platform].sync
        phases = [*spec.phases, TIME_TO_BEAT_PHASE]
        saved = run.state or {}
        counts.update({**dict.fromkeys(spec.count_keys, 0), **saved.get("counts", {})})
        skipped.extend(saved.get("skipped", []))
        if run.attempts > MAX_ATTEMPTS:
            _fail(db, run_id, token, GIVE_UP_MESSAGE, _summary(counts, skipped))
            return
        deadline = float("inf") if budget_seconds is None else clock() + budget_seconds
        ctx = StepContext(
            db,
            run,
            run.profile_id,
            counts,
            skipped,
            saved.get("data", {}),
            saved.get("cursor"),
            deadline,
            clock,
            done=saved.get("done", 0),
            total=saved.get("total"),
        )
        index = saved.get("phase", 0)
        reporter = Progress(db, run_id, token)
        reset = _progress.set(reporter)
        while index < len(phases):
            phase = phases[index]
            ctx.label = phase.label
            if ctx.cursor is None:
                reporter.stage(phase.label)
            finished = phase.fn(ctx)
            if finished:
                index, ctx.cursor, ctx.done, ctx.total, ctx.out_of_time = index + 1, None, 0, None, False
            state = {
                "phase": index,
                "cursor": ctx.cursor,
                "data": ctx.data,
                "counts": counts,
                "skipped": skipped,
                "done": ctx.done,
                "total": ctx.total,
            }
            last = index >= len(phases)
            out_of_budget = ctx.time_left() <= 0
            values: dict[str, Any] = {"state": state, "summary": _summary(counts, skipped)}
            if last:
                values.update(status="completed", finished_at=utcnow(), lease_until=None, **NO_PROGRESS)
            elif out_of_budget:
                values.update(lease_until=None, attempts=0)
            else:
                values.update(lease_until=lease_deadline())
            if not _guarded_update(db, run_id, token, **values):
                return
            if last or out_of_budget:
                return
    except LeaseLost:
        db.rollback()
    except Exception as exc:
        # An httpx error can carry the request URL, and the Steam key is in its query string.
        logger.error("%s sync run %s failed\n%s", platform, run_id, format_exception_scrubbed())
        db.rollback()
        message = (
            scrub_secrets(str(exc)) if spec is not None and isinstance(exc, spec.user_errors) else UNEXPECTED_MESSAGE
        )
        _fail(db, run_id, token, message, _summary(counts, skipped))
    finally:
        if reset is not None:
            _progress.reset(reset)


def run_sync(db: Session, run_id: int) -> None:
    """Claim one run and drive it to its end without a time limit (tests and scripts)."""
    if claimed := claim(db, run_id=run_id):
        advance(db, claimed.run_id, claimed.token, None)


def unmatched_games(model: Any) -> Any:
    """SQL filter for store items that are games or DLC without an IGDB match (the ones listed as unmatched)."""
    return and_(model.igdb_id.is_(None), model.app_type.in_(["game", "dlc"]))


def count_rows(db: Session, model: Any, profile_id: int, *where: Any) -> int:
    return db.scalar(select(func.count()).select_from(model).where(model.profile_id == profile_id, *where)) or 0
